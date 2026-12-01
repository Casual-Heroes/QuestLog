"""Index named FFXIV duty rewards in a copy of an existing item catalog."""

import hashlib
import re
import sqlite3
from collections import defaultdict
from contextlib import closing
from pathlib import Path

import requests
from django.core.management.base import BaseCommand, CommandError

from app.ffxiv.item_catalog import catalog_source, normalize_name
from app.ffxiv.management.commands.build_ffxiv_item_catalog import pages

TEAMCRAFT_URL = 'https://raw.githubusercontent.com/ffxiv-teamcraft/ffxiv-teamcraft'
TYPES = {
    'Dungeons': 'dungeon',
    'Raids': 'raid',
    'Trials': 'trial',
    'Ultimate Raids': 'ultimate',
    'Deep Dungeons': 'deep_dungeon',
    'V&C Dungeon Finder': 'variant_criterion',
    'Chaotic Alliance Raid': 'chaotic_raid',
    'The Masked Carnivale': 'masked_carnivale',
}


def normalized_title(title):
    return re.sub(r'[^\w]+', '', normalize_name(title))


def duty_rewards(sources, instances, duties, items):
    # Teamcraft's instance IDs and the game client's Duty Finder IDs use
    # different namespaces. Join only unique, exact normalized title/type pairs.
    official = defaultdict(list)
    for row in duties:
        fields = row['fields']
        official_name = fields['Name']
        content_type = fields['ContentType']
        kind = TYPES.get(content_type.get('fields', {}).get('Name'))
        if kind and official_name:
            key = (content_type['row_id'], normalized_title(official_name))
            official[key].append((row['row_id'], kind, official_name[0].upper() + official_name[1:]))
    verified = {}
    for key, upstream in instances.items():
        instance_id = upstream['id']
        if instance_id <= 0 or str(instance_id) != key:
            continue
        matches = official.get((upstream['contentType'], normalized_title(upstream.get('en', ''))), [])
        if len(matches) == 1:
            verified[instance_id] = matches[0]
    for key, ids in sources.items():
        item_id = int(key)
        if item_id in items:
            for instance_id in set(ids) & verified.keys():
                duty_id, kind, name = verified[instance_id]
                yield item_id, kind, name, duty_id


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument('catalog', type=Path)
        parser.add_argument('output', type=Path)
        parser.add_argument('--teamcraft-commit', required=True)

    def handle(self, *args, **options):
        catalog, output = options['catalog'], options['output']
        commit = options['teamcraft_commit']
        if not re.fullmatch(r'[0-9a-f]{40}', commit):
            raise CommandError('Use an exact Teamcraft commit.')
        if output.exists():
            raise CommandError('Output already exists. Use a new path.')
        with closing(sqlite3.connect(catalog.resolve().as_uri() + '?mode=ro', uri=True)) as original:
            source = catalog_source(original)
            with requests.Session() as session:
                session.headers['User-Agent'] = 'QuestLog-ItemCatalog/1.0 (+https://questlog.casual-heroes.com)'
                root = f'{TEAMCRAFT_URL}/{commit}/libs/data/src/lib/json'
                data = {}
                metadata = {'duty_rewards_provider': 'FFXIV Teamcraft', 'duty_rewards_revision': commit}
                for key, filename in [('sources', 'instance-sources.json'), ('instances', 'instances.json')]:
                    response = session.get(f'{root}/{filename}', timeout=(5, 30))
                    response.raise_for_status()
                    data[key] = response.json()
                    metadata[f'duty_rewards_{key}_sha256'] = hashlib.sha256(response.content).hexdigest()
                duties = [row for batch in pages(
                    session, source['version'], source['schema'], sheet='ContentFinderCondition',
                    fields='Name,ContentType.Name',
                ) for row in batch]
            items = {row[0] for row in original.execute('SELECT id FROM items')}
            rows = list(duty_rewards(data['sources'], data['instances'], duties, items))
            if not {'dungeon', 'raid', 'trial'} <= {row[1] for row in rows}:
                raise CommandError('Missing verified dungeon, raid or trial records.')
            temporary = output.with_suffix(output.suffix + '.building')
            with temporary.open('xb'):
                pass
            try:
                with closing(sqlite3.connect(temporary)) as db:
                    original.backup(db)
                    with db:
                        db.executescript("""
                            DROP TABLE IF EXISTS item_duty_acquisition;
                            CREATE TABLE item_duty_acquisition (
                                item_id INTEGER NOT NULL,
                                kind TEXT NOT NULL,
                                name TEXT NOT NULL,
                                duty_id INTEGER NOT NULL,
                                PRIMARY KEY (item_id, kind, name, duty_id)
                            ) WITHOUT ROWID;
                            CREATE INDEX duty_acquisition_kind ON item_duty_acquisition(kind, item_id);
                        """)
                        db.executemany('INSERT OR IGNORE INTO item_duty_acquisition VALUES (?, ?, ?, ?)', rows)
                        count = db.execute('SELECT COUNT(DISTINCT item_id) FROM item_duty_acquisition').fetchone()[0]
                        metadata['items_with_duty_sources'] = str(count)
                        metadata['items_with_sources'] = str(db.execute("""
                            SELECT COUNT(*) FROM (
                                SELECT item_id FROM item_acquisition
                                UNION SELECT item_id FROM item_duty_acquisition
                            )
                        """).fetchone()[0])
                        db.executemany('INSERT OR REPLACE INTO metadata VALUES (?, ?)', metadata.items())
                        if db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                            raise CommandError('Duty catalog failed SQLite verification.')
                output.hardlink_to(temporary)
                self.stdout.write(f'Indexed {len(rows)} verified duty sources for {count} items.')
            finally:
                temporary.unlink(missing_ok=True)
