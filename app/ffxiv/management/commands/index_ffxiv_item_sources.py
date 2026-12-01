"""Add version-matched acquisition evidence to a copy of an FFXIV catalog."""

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from django.core.management.base import BaseCommand, CommandError

from app.ffxiv.item_catalog import catalog_source
from app.ffxiv.management.commands.build_ffxiv_item_catalog import pages

SHEETS = {
    'Recipe': ('ItemResult@as(raw),CraftType.Name,RecipeLevelTable.ClassJobLevel', 1000),
    'GilShop': ('Name', 1000),
    'GilShopItem': ('Item@as(raw)', 1000),
    'SpecialShop': ('Name,Item[].Item[].Name,Item[].ReceiveCount[]', 75),
    'GatheringPointBase': ('Item[].Item.Name,GatheringType.Name', 350),
    'Quest': ('Name,Reward[].Name,OptionalItemReward[].Name,CurrencyReward.Name', 250),
}


def read_sheet(sheet, version, schema):
    fields, limit = SHEETS[sheet]
    with requests.Session() as session:
        session.headers['User-Agent'] = 'QuestLog-ItemCatalog/1.0 (+https://questlog.casual-heroes.com)'
        return [row for page in pages(session, version, schema, sheet=sheet, fields=fields, limit=limit) for row in page]


def field(link, key):
    return link.get('fields', {}).get(key)


def acquisition_rows(data):
    for row in data['Recipe']:
        fields = row['fields']
        craft = field(fields['CraftType'], 'Name')
        level = field(fields['RecipeLevelTable'], 'ClassJobLevel')
        if craft and level:
            yield fields['ItemResult@as(raw)'], 'crafted', f'{craft} (level {level})', 'Recipe', row['row_id']

    shops = {row['row_id']: row['fields']['Name'].strip() for row in data['GilShop']}
    for row in data['GilShopItem']:
        shop_id = row['row_id']
        if shop_id in shops:
            yield row['fields']['Item@as(raw)'], 'vendor', shops[shop_id] or 'Gil shop', 'GilShopItem', shop_id

    for row in data['SpecialShop']:
        fields = row['fields']
        name = fields['Name'].strip() or 'Item exchange'
        for offer in fields['Item']:
            for item, quantity in zip(offer['Item'], offer['ReceiveCount'], strict=True):
                if quantity and item.get('sheet') == 'Item':
                    yield item['row_id'], 'exchange', name, 'SpecialShop', row['row_id']

    for row in data['GatheringPointBase']:
        fields = row['fields']
        method = field(fields['GatheringType'], 'Name')
        if not method or row['row_id'] == 0:
            continue
        for slot in fields['Item']:
            item = field(slot, 'Item') or {}
            if slot.get('row_id') and item.get('sheet') == 'Item':
                yield item['row_id'], 'gathered', method, 'GatheringPointBase', row['row_id']

    for row in data['Quest']:
        fields = row['fields']
        name = fields['Name'].strip()
        if not name:
            continue
        for item in [*fields['Reward'], *fields['OptionalItemReward'], fields['CurrencyReward']]:
            if item.get('sheet') == 'Item':
                yield item['row_id'], 'quest', name, 'Quest', row['row_id']


class Command(BaseCommand):
    help = __doc__

    def add_arguments(self, parser):
        parser.add_argument('catalog', type=Path)
        parser.add_argument('output', type=Path)

    def handle(self, *args, **options):
        source, output = options['catalog'], options['output']
        if output.exists():
            raise CommandError('Output already exists. Use a new path.')
        with sqlite3.connect(source.resolve().as_uri() + '?mode=ro', uri=True) as original:
            metadata = catalog_source(original)
            with ThreadPoolExecutor(max_workers=3) as executor:
                pending = {
                    sheet: executor.submit(read_sheet, sheet, metadata['version'], metadata['schema'])
                    for sheet in SHEETS
                }
                data = {}
                for sheet, future in pending.items():
                    data[sheet] = future.result()
                    if not data[sheet]:
                        raise CommandError(f'No rows returned for {sheet}.')
                    self.stdout.write(f'{sheet}: {len(data[sheet])} rows', ending='\n')

            temporary = output.with_suffix(output.suffix + '.building')
            with temporary.open('xb'):
                pass
            try:
                with sqlite3.connect(temporary) as db:
                    original.backup(db)
                    db.executescript("""
                        DROP TABLE IF EXISTS item_acquisition;
                        CREATE TABLE item_acquisition (
                            item_id INTEGER NOT NULL,
                            kind TEXT NOT NULL,
                            name TEXT NOT NULL,
                            sheet TEXT NOT NULL,
                            source_id INTEGER NOT NULL,
                            PRIMARY KEY (item_id, kind, name, sheet, source_id)
                        ) WITHOUT ROWID;
                        CREATE INDEX acquisition_kind ON item_acquisition(kind, item_id);
                    """)
                    item_ids = {row[0] for row in db.execute('SELECT id FROM items')}
                    db.executemany('INSERT OR IGNORE INTO item_acquisition VALUES (?, ?, ?, ?, ?)', (
                        row for row in acquisition_rows(data) if row[0] in item_ids
                    ))
                    count = db.execute('SELECT COUNT(DISTINCT item_id) FROM item_acquisition').fetchone()[0]
                    if not count or db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                        raise CommandError('The acquisition catalog failed verification.')
                    db.execute('INSERT OR REPLACE INTO metadata VALUES (?, ?)', ('items_with_sources', str(count)))
                    db.execute('INSERT OR REPLACE INTO metadata VALUES (?, ?)', ('acquisition_provider', 'XIVAPI'))
                output.hardlink_to(temporary)
                self.stdout.write(f'Indexed acquisition data for {count} items.')
            finally:
                temporary.unlink(missing_ok=True)
