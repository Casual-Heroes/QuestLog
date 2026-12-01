"""Build the public FFXIV collection and item-unlock snapshot."""
import csv
import hashlib
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlsplit

import requests
from django.core.management.base import BaseCommand, CommandError

from app.ffxiv.collection_catalog import CATEGORIES
from app.ffxiv.item_catalog import catalog_source, normalize_name
from app.ffxiv.management.commands.build_ffxiv_item_catalog import pages


CONTAINER_REVISION = 'a0acea07fcf054799d295001d873b345a1821133'
CONTAINER_SOURCE = (
    'https://raw.githubusercontent.com/Critical-Impact/LuminaSupplemental/'
    f'{CONTAINER_REVISION}/src/LuminaSupplemental.Excel/Generated/ItemSupplement.csv'
)
USER_AGENT = {'User-Agent': 'QuestLog-CollectionCatalog/1.0 (+https://questlog.casual-heroes.com)'}
TEXT_FIELDS = ('description', 'enhanced_description', 'tooltip', 'patch', 'command', 'movement',
               'number', 'location', 'owned')
NUMBER_FIELDS = ('seats', 'rank', 'rarity', 'stars', 'points', 'linked_record_id')
IMAGE_HOSTS = {'v2.xivapi.com', 'xivapi.com', 'ffxivcollect.com', 'img.finalfantasyxiv.com'}
COLLECTION_ACTIONS = {3357: 'cards', 19743: 'records'}


def read_feed(category):
    endpoint = 'triad/cards' if category == 'cards' else category
    response = requests.get(f'https://ffxivcollect.com/api/{endpoint}', headers=USER_AGENT, timeout=30)
    response.raise_for_status()
    feed = response.json()
    rows = feed['results']
    if not rows or feed['count'] != len(rows) or len({row['id'] for row in rows}) != len(rows):
        raise CommandError(f'Invalid collection feed for {category}.')
    return rows, hashlib.sha256(response.content).hexdigest()


def pinned_rows(metadata, sheet, fields):
    with requests.Session() as session:
        session.headers.update(USER_AGENT)
        return [
            row for batch in pages(session, metadata['version'], metadata['schema'], sheet=sheet, fields=fields)
            for row in batch
        ]


def image_url(value):
    if not isinstance(value, str):
        return ''
    parts = urlsplit(value)
    return value if parts.scheme == 'https' and parts.netloc in IMAGE_HOSTS else ''


def shape_record(row):
    result = {'id': row['id'], 'name': row['name']}
    for key in TEXT_FIELDS:
        if isinstance(row.get(key), str) and row[key]:
            result[key] = row[key]
    for key in NUMBER_FIELDS:
        if type(row.get(key)) is int:
            result[key] = row[key]
    for key in ('tradeable', 'custom_music'):
        if type(row.get(key)) is bool:
            result[key] = row[key]
    for key in ('category', 'type', 'behavior', 'race', 'aspect'):
        if isinstance(row.get(key), dict) and row[key].get('name'):
            result[key] = row[key]['name']
    for key in ('image', 'icon'):
        if url := image_url(row.get(key)):
            result[key] = url
    result['sources'] = [
        {'type': src.get('type'), 'text': src.get('text'),
         'related_type': src.get('related_type'), 'related_id': src.get('related_id')}
        for src in row.get('sources', []) if isinstance(src.get('text'), str) and src['text']
    ]
    if isinstance(row.get('verminion'), dict):
        result['verminion'] = row['verminion']
    if isinstance(row.get('stats'), dict):
        result['stats'] = row['stats'].get('formatted', {})
    if row.get('reward'):
        result['reward'] = row['reward']
    return result


def read_containers(items):
    response = requests.get(CONTAINER_SOURCE, headers=USER_AGENT, timeout=60)
    response.raise_for_status()
    rows = set()
    for row in csv.DictReader(response.text.splitlines()):
        # Loot, card pack and coffer are outcomes of opening the source item.
        if row['ItemSupplementSource'] not in {'3', '6', '7'}:
            continue
        container, reward = int(row['SourceItemId']), int(row['ItemId'])
        if container != reward and container in items and reward in items:
            rows.add((container, reward, items[reward]['name'], items[reward]['jobs']))
    if not any(container == 35957 and reward == 23586 for container, reward, *_ in rows):
        raise CommandError('The pinned data did not resolve Omega Foot Gear Coffer.')
    return sorted(rows), hashlib.sha256(response.content).hexdigest()


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument('items', type=Path)
        parser.add_argument('output', type=Path)

    def handle(self, *args, **options):
        output = options['output']
        if output.exists():
            raise CommandError('Output already exists. Use a new path.')
        with sqlite3.connect(options['items'].resolve().as_uri() + '?mode=ro', uri=True) as source:
            metadata = catalog_source(source)
            items = {item_id: json.loads(payload) for item_id, payload in source.execute('SELECT id, payload FROM items')}

        with ThreadPoolExecutor(max_workers=5) as executor:
            by_category = {category: executor.submit(read_feed, category) for category in CATEGORIES}
            achievements = executor.submit(pinned_rows, metadata, 'Achievement', 'Item@as(raw)')
            action_items = executor.submit(pinned_rows, metadata, 'Item', 'ItemAction.Action@as(raw),ItemAction.Data')
            containers = executor.submit(read_containers, items)
            feeds = {category: future.result() for category, future in by_category.items()}
            achievement_rewards = {row['row_id']: row['fields']['Item@as(raw)'] for row in achievements.result()}
            action_unlocks = {}
            for row in action_items.result():
                action = row['fields']['ItemAction'].get('fields', {})
                category = COLLECTION_ACTIONS.get(action.get('Action@as(raw)'))
                if category and row['row_id'] in items:
                    action_unlocks.setdefault((category, action['Data'][0]), []).append(row['row_id'])
            coffer_rows, coffer_hash = containers.result()

        working = output.with_suffix('.building')
        with working.open('xb'):
            pass
        try:
            with sqlite3.connect(working) as db:
                db.executescript("""
                    CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
                    CREATE TABLE collectibles (
                        category TEXT, id INTEGER, name TEXT, search_name TEXT, payload TEXT,
                        PRIMARY KEY(category, id)
                    ) WITHOUT ROWID;
                    CREATE INDEX collection_name ON collectibles(category, search_name, id);
                    CREATE TABLE collection_items (
                        category TEXT, id INTEGER, item_id INTEGER, name TEXT, relation TEXT,
                        PRIMARY KEY(category, id, item_id, relation)
                    ) WITHOUT ROWID;
                    CREATE INDEX collectible_item ON collection_items(item_id, relation);
                    CREATE TABLE contained_items (
                        container_id INTEGER, item_id INTEGER, name TEXT, jobs TEXT,
                        PRIMARY KEY(container_id, item_id)
                    ) WITHOUT ROWID;
                """)
                db.executemany('INSERT INTO contained_items VALUES (?, ?, ?, ?)', coffer_rows)
                for category, (feed, digest) in feeds.items():
                    for row in feed:
                        record = shape_record(row)
                        entry_id, name = record['id'], record['name']
                        if type(entry_id) is not int or entry_id <= 0 or not isinstance(name, str) or not name.strip():
                            raise CommandError(f'Invalid {category} entry.')
                        db.execute('INSERT INTO collectibles VALUES (?, ?, ?, ?, ?)',
                                   (category, entry_id, name, normalize_name(name), json.dumps(record, ensure_ascii=False)))
                        if category == 'achievements':
                            links = [(achievement_rewards.get(entry_id), 'reward')]
                        elif category in COLLECTION_ACTIONS.values():
                            links = [(item_id, 'unlock') for item_id in action_unlocks.get((category, entry_id), [])]
                        else:
                            links = [(row.get('item_id'), 'unlock')]
                        for item_id, relation in links:
                            if item_id in items:
                                db.execute('INSERT INTO collection_items VALUES (?, ?, ?, ?, ?)',
                                           (category, entry_id, item_id, items[item_id]['name'], relation))
                    self.stdout.write(f'{category}: {len(feed)}')
                    db.execute('INSERT INTO metadata VALUES (?, ?)', (f'{category}_sha256', digest))
                db.executemany('INSERT INTO metadata VALUES (?, ?)', (
                    ('item_version', metadata['version']), ('patch', metadata['patch']),
                    ('container_revision', CONTAINER_REVISION), ('container_sha256', coffer_hash),
                ))
                if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                    raise CommandError('The collection catalog failed verification.')
            output.hardlink_to(working)
            self.stdout.write(f'{len(coffer_rows)} verified container outcomes indexed.')
        finally:
            working.unlink(missing_ok=True)
