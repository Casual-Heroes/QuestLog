"""Build QuestLog quest pages from the matching English game-data snapshot."""
import csv
import hashlib
import io
import json
import math
import re
import sqlite3
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from zipfile import ZipFile

import requests
from django.core.management.base import BaseCommand, CommandError

from app.ffxiv.item_catalog import catalog_source


REVISION = '52a72b38aa2f967cab36867f34cd9bee9debb88b'
ARCHIVE_SHA256 = '6565bb5868c0cedaa4470c01c3e0c47aac7df8d300da04acb999a0058cc0f4db'
SOURCE = f'https://raw.githubusercontent.com/xivapi/ffxiv-datamining/{REVISION}/csv/en'
SHEETS = ('Level', 'Map', 'PlaceName', 'ENpcResident', 'EObjName', 'ClassJobCategory',
          'JournalGenre', 'ParamGrow')
QUEST_FIELDS = {'Name', 'Id', 'IssuerLocation', 'IssuerStart', 'ClassJobLevel[0]', 'ExpFactor',
                'JournalGenre', 'ClassJobCategory0', 'GilReward', 'CurrencyReward', 'CurrencyRewardCount',
                'ItemRewardType'}
QUEST_ARRAYS = ('PreviousQuest[', 'TodoParams[', 'Reward[', 'ItemCountReward[',
                'OptionalItemReward[', 'OptionalItemCountReward[')
QUEST_FILE = re.compile(r'[A-Za-z0-9]+_([0-9]{5})\Z')
OBJECTIVE = re.compile(r'_(TODO|SEQ)_([0-9]+)\Z')
# These tutorials use an initial confirmation dialogue instead of a journal checklist.
TUTORIAL_STEPS = {
    'SubGsc102_00437': ['Speak with the Triple Triad Master and accept the offer to try Triple Triad.'],
    'SubGsc103_00488': ['Speak with the Mini Cactpot Broker and accept the offer to try the Mini Cactpot.'],
    'SubGsc104_00489': ['Speak with the Jumbo Cactpot Broker and accept the offer to try the Jumbo Cactpot.'],
}


def read_sheet(name):
    response = requests.get(f'{SOURCE}/{name}.csv', timeout=(6, 30),
                            headers={'User-Agent': 'QuestLog-QuestCatalog/1.0'})
    response.raise_for_status()
    return {row['#']: row for row in csv.DictReader(io.StringIO(response.content.decode('utf-8-sig')))}


def experience_reward(growth, level, factor):
    row = growth.get(str(level))
    return int(row['ScaledQuestXP']) * int(row['QuestExpModifier']) * int(factor) // 100 if row else 0


def read_journal(archive, script_id):
    match = QUEST_FILE.fullmatch(script_id)
    if not match:
        return '', []
    name = f'quest/{match[1][:3]}/{script_id}.csv'
    try:
        data = archive.read(name)
    except KeyError:
        return '', []
    summary = ''
    objectives = {}
    for row in csv.reader(io.StringIO(data.decode('utf-8-sig'))):
        if len(row) != 3 or not row[2].strip():
            continue
        match = OBJECTIVE.search(row[1])
        if not match:
            continue
        index = int(match[2])
        text = row[2].strip()
        if match[1] == 'TODO':
            objectives[index] = text
        elif index == 0:
            summary = text
    if not objectives and script_id in TUTORIAL_STEPS:
        return summary, list(enumerate(TUTORIAL_STEPS[script_id]))
    return summary, sorted(objectives.items())


def location(sheets, level_id):
    level = sheets['Level'].get(level_id, {})
    game_map = sheets['Map'].get(level.get('Map'), {})
    area = sheets['PlaceName'].get(game_map.get('PlaceName'), {}).get('Name')
    if not area or int(game_map.get('SizeFactor', '0')) <= 0:
        return None
    scale = int(game_map['SizeFactor']) / 100
    def coordinate(axis, offset):
        point = float(level[axis]) + int(game_map[offset])
        return math.floor((1 + 20.5 / scale + 41 * point / 2048) * 10) / 10
    return {'area': area, 'x': coordinate('X', 'OffsetX'), 'y': coordinate('Z', 'OffsetY')}


def objectives_with_locations(sheets, row, objectives):
    steps = []
    for index, text in objectives:
        locations = []
        for slot in range(8):
            loc = location(sheets, row.get(f'TodoParams[{index}].ToDoLocation[{slot}]'))
            if loc and loc not in locations:
                locations.append(loc)
        steps.append({'text': text, 'locations': locations})
    return steps


def links(row, prefix, length, names):
    return [{'id': int(value), 'name': names[value]} for index in range(length)
            if (value := row.get(f'{prefix}[{index}]')) in names]


def quest_rewards(row, items):
    result = []
    for prefix, count_key, length, optional in (
        ('Reward', 'ItemCountReward', 7, False),
        ('OptionalItemReward', 'OptionalItemCountReward', 5, True),
    ):
        if not optional and row['ItemRewardType'] not in {'1', '3', '5'}:
            continue
        for index in range(length):
            item_id = row[f'{prefix}[{index}]']
            amount = int(row[f'{count_key}[{index}]'])
            if item_id in items and amount > 0:
                result.append({'id': int(item_id), 'name': items[item_id], 'amount': amount, 'optional': optional})
    currency = row['CurrencyReward']
    amount = int(row['CurrencyRewardCount'])
    if currency in items and amount > 0:
        result.append({'id': int(currency), 'name': items[currency], 'amount': amount})
    return result


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument('journal_archive', type=Path)
        parser.add_argument('item_catalog', type=Path)
        parser.add_argument('output', type=Path)

    def handle(self, *args, **options):
        archive_path, item_path, output = (options[key] for key in ('journal_archive', 'item_catalog', 'output'))
        with archive_path.open('rb') as stream:
            if hashlib.file_digest(stream, 'sha256').hexdigest() != ARCHIVE_SHA256:
                raise CommandError('Unexpected quest journal archive.')
        if output.exists():
            raise CommandError('Output already exists.')
        with closing(sqlite3.connect(item_path.resolve().as_uri() + '?mode=ro', uri=True)) as db:
            if catalog_source(db)['patch'] != '7.58':
                raise CommandError('The quest and item catalogs must use the same patch.')
            items = {str(item_id): name for item_id, name in db.execute('SELECT id, name FROM items')}
        with ThreadPoolExecutor(max_workers=4) as pool:
            sheets = dict(zip(SHEETS, pool.map(read_sheet, SHEETS), strict=True))
        temporary = output.with_suffix('.building')
        with temporary.open('xb'):
            pass
        try:
            with ZipFile(archive_path) as archive, closing(sqlite3.connect(temporary)) as db, db:
                reader = csv.DictReader(io.TextIOWrapper(archive.open('Quest.csv'), encoding='utf-8-sig'))
                keys = [key for key in reader.fieldnames if key in QUEST_FIELDS or key.startswith(QUEST_ARRAYS)]
                quests = {row['#']: {key: row[key] for key in keys} for row in reader
                          if row['Name'].strip() and row['Id'].strip()}
                names = {key: row['Name'] for key, row in quests.items()}
                next_quests = defaultdict(list)
                for key, row in quests.items():
                    for previous in links(row, 'PreviousQuest', 3, names):
                        next_quests[previous['id']].append({'id': int(key), 'name': row['Name']})
                db.executescript('CREATE TABLE quests(id INTEGER PRIMARY KEY, payload TEXT NOT NULL);'
                                 'CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);')
                with_steps = 0
                for key, row in quests.items():
                    summary, objectives = read_journal(archive, row['Id'])
                    steps = objectives_with_locations(sheets, row, objectives)
                    with_steps += bool(steps)
                    loc = location(sheets, row['IssuerLocation'])
                    issuer = (sheets['ENpcResident'].get(row['IssuerStart'])
                              or sheets['EObjName'].get(row['IssuerStart']) or {}).get('Singular')
                    level = int(row['ClassJobLevel[0]'])
                    experience = experience_reward(sheets['ParamGrow'], level, row['ExpFactor'])
                    entry = {
                        'id': int(key), 'name': row['Name'], 'level': level,
                        'genre': sheets['JournalGenre'].get(row['JournalGenre'], {}).get('Name'),
                        'class_requirement': sheets['ClassJobCategory'].get(row['ClassJobCategory0'], {}).get('Name'),
                        'issuer': issuer, 'location': loc, 'summary': summary, 'steps': steps,
                        'gil': int(row['GilReward']), 'experience': experience,
                        'rewards': quest_rewards(row, items),
                        'prerequisites': links(row, 'PreviousQuest', 3, names),
                        'next_quests': next_quests[int(key)],
                    }
                    db.execute('INSERT INTO quests VALUES (?, ?)', (int(key), json.dumps(entry, ensure_ascii=False)))
                db.executemany('INSERT INTO metadata VALUES (?, ?)', (
                    ('source_revision', REVISION), ('journal_sha256', ARCHIVE_SHA256), ('patch', '7.58'),
                ))
                if not with_steps or db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                    raise CommandError('Quest catalog integrity check failed.')
            output.hardlink_to(temporary)
            self.stdout.write(f'Indexed {len(quests)} quests, {with_steps} with in-game objectives.')
        finally:
            temporary.unlink(missing_ok=True)
