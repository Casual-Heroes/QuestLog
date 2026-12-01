"""Build a standalone QuestLog catalog from one pinned XIVAPI Item sheet."""

import json
import re
import sqlite3
import time
from pathlib import Path

import requests
from django.core.management.base import BaseCommand, CommandError

from app.ffxiv.item_catalog import normalize_name

API = 'https://v2.xivapi.com/api/sheet'
BATCH_SIZE = 1000
FIELDS = (
    'Name,Description,LevelItem@as(raw),LevelEquip,Icon,ItemUICategory.Name,'
    'ClassJobCategory.Name,DamagePhys,DamageMag,DefensePhys,DefenseMag,'
    'BaseParam[].Name,BaseParamValue,IsUntradable,CanBeHq'
)


def shape_item(row):
    item_id = row['row_id']
    fields = row['fields']
    name = fields['Name'].strip()
    if not name or item_id == 0:
        return None
    category = fields['ItemUICategory']
    icon = fields['Icon']['path']
    if not re.fullmatch(r'ui/icon/[0-9]{6}/[0-9]{6}\.tex', icon) or fields['Icon']['id'] == 0:
        icon = ''
    stats = {
        label: fields[key]
        for key, label in (
            ('DamagePhys', 'Physical damage'), ('DamageMag', 'Magic damage'),
            ('DefensePhys', 'Defense'), ('DefenseMag', 'Magic defense'),
        )
        if fields[key]
    }
    for stat, value in zip(fields['BaseParam'], fields['BaseParamValue'], strict=True):
        label = stat['fields']['Name']
        if label and value:
            stats[label] = value
    return {
        'id': item_id,
        'name': name,
        'description': fields['Description'],
        'category_id': category['row_id'],
        'category': category['fields']['Name'] or 'Uncategorized',
        'icon': icon,
        'item_level': fields['LevelItem@as(raw)'],
        'equip_level': fields['LevelEquip'],
        'jobs': fields['ClassJobCategory']['fields']['Name'] if fields['LevelEquip'] else '',
        'tradable': not fields['IsUntradable'],
        'can_be_hq': fields['CanBeHq'],
        'stats': stats,
    }


def pages(session, version, schema, *, sheet="Item", fields=FIELDS, limit=BATCH_SIZE):
    previous = None
    while True:
        params = {'version': version, 'schema': schema, 'fields': fields, 'language': 'en', 'limit': limit}
        if previous:
            params['after'] = ':'.join(map(str, previous))
        for delay in (0, 2, 5):
            if delay:
                time.sleep(delay)
            try:
                response = session.get(f'{API}/{sheet}', params=params, timeout=(5, 30))
                response.raise_for_status()
                page = response.json()
                break
            except (requests.ConnectionError, requests.Timeout, requests.HTTPError) as exc:
                status = exc.response.status_code if getattr(exc, 'response', None) is not None else None
                if delay == 5 or (status is not None and status < 500):
                    raise
        if page['version'] != version or page['schema'] != schema:
            raise CommandError('XIVAPI returned a different version or schema.')
        rows = page['rows']
        if not rows:
            return
        ids = [(row['row_id'], row['subrow_id']) if 'subrow_id' in row else (row['row_id'],) for row in rows]
        if ids != sorted(set(ids)) or (previous and ids[0] <= previous):
            raise CommandError(f'XIVAPI {sheet} cursor did not advance monotonically.')
        yield rows
        previous = ids[-1]
        time.sleep(.15)


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument('output', type=Path)
        parser.add_argument('--game-version', required=True)
        parser.add_argument('--schema', required=True)
        parser.add_argument('--patch', required=True)

    def handle(self, *args, **options):
        output = options['output']
        version, schema = options['game_version'], options['schema']
        if not re.fullmatch(r'[0-9a-f]{16}', version) or not re.fullmatch(r'exdschema@2:rev:[0-9a-f]{40}', schema):
            raise CommandError('Use exact XIVAPI game and schema revisions.')
        if output.exists():
            raise CommandError('Output already exists. Build to a new path.')
        temporary = output.with_suffix(output.suffix + '.building')
        try:
            with temporary.open('xb'):
                pass
        except FileExistsError as exc:
            raise CommandError(f'Build already exists at {temporary}.') from exc
        try:
            with requests.Session() as session, sqlite3.connect(temporary) as db:
                session.headers['User-Agent'] = 'QuestLog-ItemCatalog/1.0 (+https://questlog.casual-heroes.com)'
                db.executescript("""
                    CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE items(id INTEGER PRIMARY KEY, name TEXT NOT NULL,
                        search_name TEXT NOT NULL, category_id INTEGER NOT NULL, category TEXT NOT NULL,
                        icon TEXT NOT NULL, item_level INTEGER NOT NULL, payload TEXT NOT NULL);
                    CREATE INDEX item_name ON items(search_name, id);
                    CREATE INDEX item_category ON items(category_id, search_name, id);
                """)
                total = 0
                for rows in pages(session, version, schema):
                    total += len(rows)
                    items = (shape_item(row) for row in rows)
                    db.executemany('INSERT INTO items VALUES (?, ?, ?, ?, ?, ?, ?, ?)', (
                        (i['id'], i['name'], normalize_name(i['name']), i['category_id'],
                         i['category'], i['icon'], i['item_level'], json.dumps(i, ensure_ascii=False, separators=(',', ':')))
                        for i in items if i is not None
                    ))
                    self.stdout.write(f'Read {total} rows', ending='\n')
                count = db.execute('SELECT count(*) FROM items').fetchone()[0]
                if not count:
                    raise CommandError('No named items imported.')
                db.executemany('INSERT INTO metadata VALUES (?, ?)', {
                    'format': '1', 'version': version, 'schema': schema, 'patch': options['patch'],
                    'provider': 'XIVAPI', 'items': str(count), 'source_rows': str(total),
                }.items())
            output.hardlink_to(temporary)
            self.stdout.write(f'Published {count} named items from {total} source rows to {output}')
        finally:
            temporary.unlink(missing_ok=True)
