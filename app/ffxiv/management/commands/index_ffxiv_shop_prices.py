"""Index pinned XIVAPI NPC purchase offers without rebuilding other item sources."""

import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import requests
from django.core.management.base import BaseCommand, CommandError

from app.ffxiv.item_catalog import catalog_source
from app.ffxiv.management.commands.build_ffxiv_item_catalog import pages

SHEETS = {
    'GilShop': ('Name', 1000),
    'GilShopItem': ('Item.PriceMid,IsHQ', 1000),
    'SpecialShop': (
        'Name,UseCurrencyType,Item[].Item[].PriceMid,Item[].ReceiveCount,Item[].ReceiveHq,'
        'Item[].ItemCost@as(raw),Item[].CurrencyCost,Item[].CostType,Item[].CollectabilityCost', 75,
    ),
    'GCScripShopCategory': ('GrandCompany@as(raw)', 1000),
    'GCScripShopItem': ('Item@as(raw),CostGCSeals', 1000),
    'TomestonesItem': ('Item@as(raw),Tomestones@as(raw)', 1000),
}

# Compact SpecialShop currency slots, as decoded in Teamcraft's shop extractor.
# The version-dependent tomestone slots are resolved from TomestonesItem.
SCRIP_IDS = dict(enumerate((
    10309, 33913, 10311, 33914, 10307, 41784, 41785, 21072, 21073, 21074,
    21075, 21076, 21077, 21078, 21079, 21080, 21081, 21172, 21173, 21935,
    22525, 26533, 26807, 28063, 28186, 28187, 28188, 30341,
), 1))
COMPANIES = {1: (20, 'Maelstrom'), 2: (21, 'Order of the Twin Adder'), 3: (22, 'Immortal Flames')}
ASTRONOMY_WEAPON_SHOP = 1770446


def read_sheet(sheet, metadata):
    fields, limit = SHEETS[sheet]
    with requests.Session() as session:
        session.headers['User-Agent'] = 'QuestLog-ItemCatalog/1.0 (+https://questlog.casual-heroes.com)'
        return [
            row for page in pages(session, metadata['version'], metadata['schema'],
                                  sheet=sheet, fields=fields, limit=limit) for row in page
        ]


def special_currency(shop_id, mode, raw_id, tomestones):
    # Patch 7.0 retired Astronomy. This legacy shop's slot 2 retains that meaning.
    if shop_id == ASTRONOMY_WEAPON_SHOP:
        return 43 if raw_id == 2 else raw_id
    if shop_id == 1770637:
        return SCRIP_IDS.get(raw_id)
    if (shop_id == 1770699 or mode == 4) and raw_id < 10:
        return tomestones.get(raw_id, SCRIP_IDS.get(raw_id))
    if mode == 2 and raw_id < 10:
        return tomestones.get(raw_id)
    if mode == 16 and raw_id != 25:
        return SCRIP_IDS.get(raw_id, raw_id)
    return raw_id


def special_costs(offer, shop_id, mode, tomestones, names):
    costs = []
    slots = zip(offer['ItemCost@as(raw)'], offer['CurrencyCost'], offer['CostType'],
                offer['CollectabilityCost'], strict=True)
    for index, (raw_id, amount, cost_type, collectability) in enumerate(slots):
        if raw_id and not amount and mode == 8 and index < len(offer['Item']):
            amount = offer['Item'][index].get('fields', {}).get('PriceMid', 0)
        if not raw_id and not amount:
            continue
        currency = special_currency(shop_id, mode, raw_id, tomestones)
        if cost_type == 3 and not (
            (mode == 16 and raw_id in SCRIP_IDS)
            or shop_id in {1770637, ASTRONOMY_WEAPON_SHOP, 1770699}
            or (mode in {2, 4} and raw_id < 10 and currency in {*tomestones.values(), *SCRIP_IDS.values()})
        ):
            return []
        if not raw_id or amount <= 0 or currency not in names:
            return []
        cost = {'item_id': currency, 'name': names[currency], 'amount': amount}
        if collectability:
            cost['minimum_collectability'] = collectability
        costs.append(cost)
    return costs


def shop_offers(data, names):
    gil_shops = {row['row_id']: row['fields']['Name'].strip() for row in data['GilShop']}
    for row in data['GilShopItem']:
        fields = row['fields']
        item = fields['Item']
        price = item.get('fields', {}).get('PriceMid', 0)
        if item['row_id'] in names and price > 0 and row['row_id'] in gil_shops:
            yield item['row_id'], {
                'shop': gil_shops[row['row_id']] or 'Gil shop', 'type': 'vendor',
                'quantity': 1, 'high_quality': fields['IsHQ'],
                'costs': [{'item_id': 1, 'name': names[1], 'amount': price}],
            }

    tomestones = {row['fields']['Tomestones@as(raw)']: row['fields']['Item@as(raw)']
                  for row in data['TomestonesItem'] if row['fields']['Tomestones@as(raw)']}
    if not {1, 2, 3}.issubset(tomestones) or tomestones[1] != 28:
        raise CommandError('The pinned game build has an unexpected tomestone slot mapping.')
    for row in data['SpecialShop']:
        fields = row['fields']
        shop = fields['Name'].strip() or 'Item exchange'
        for offer in fields['Item']:
            rewards = [(item['row_id'], quantity, hq)
                       for item, quantity, hq in zip(offer['Item'], offer['ReceiveCount'], offer['ReceiveHq'], strict=True)
                       if item['row_id'] in names and quantity > 0]
            if not rewards:
                continue
            costs = special_costs(offer, row['row_id'], fields['UseCurrencyType'], tomestones, names)
            if costs:
                for item_id, quantity, hq in rewards:
                    result = {'shop': shop, 'type': 'exchange', 'quantity': quantity,
                              'high_quality': hq, 'costs': costs}
                    if row['row_id'] == ASTRONOMY_WEAPON_SHOP:
                        result['historical'] = True
                    yield item_id, result

    categories = {row['row_id']: row['fields']['GrandCompany@as(raw)'] for row in data['GCScripShopCategory']}
    for row in data['GCScripShopItem']:
        fields = row['fields']
        item_id = fields['Item@as(raw)']
        company = COMPANIES.get(categories.get(row['row_id']))
        if item_id in names and company and fields['CostGCSeals'] > 0:
            currency, name = company
            yield item_id, {'shop': name, 'type': 'company_seals', 'quantity': 1, 'high_quality': False,
                            'costs': [{'item_id': currency, 'name': names[currency], 'amount': fields['CostGCSeals']}]}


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
                sheets = executor.map(lambda sheet: read_sheet(sheet, metadata), SHEETS)
                data = dict(zip(SHEETS, sheets, strict=True))
            if not all(data.values()):
                raise CommandError('XIVAPI returned an empty shop sheet.')
            names = dict(original.execute('SELECT id, name FROM items'))
            temporary = output.with_suffix(output.suffix + '.building')
            with temporary.open('xb'):
                pass
            try:
                with sqlite3.connect(temporary) as db:
                    original.backup(db)
                    db.executescript("""
                        DROP TABLE IF EXISTS item_shop_offer;
                        CREATE TABLE item_shop_offer (
                            item_id INTEGER NOT NULL,
                            offer TEXT NOT NULL,
                            PRIMARY KEY (item_id, offer)
                        ) WITHOUT ROWID;
                    """)
                    db.executemany('INSERT OR IGNORE INTO item_shop_offer VALUES (?, ?)', (
                        (item_id, json.dumps(offer, ensure_ascii=False, sort_keys=True))
                        for item_id, offer in shop_offers(data, names)
                    ))
                    count, items = db.execute(
                        'SELECT COUNT(*), COUNT(DISTINCT item_id) FROM item_shop_offer'
                    ).fetchone()
                    if not count or db.execute('PRAGMA quick_check').fetchone()[0] != 'ok':
                        raise CommandError('The shop price catalog failed verification.')
                    db.execute('INSERT OR REPLACE INTO metadata VALUES (?, ?)', ('shop_price_provider', 'XIVAPI'))
                output.hardlink_to(temporary)
                self.stdout.write(f'Indexed {count} shop offers for {items} items.')
            finally:
                temporary.unlink(missing_ok=True)
