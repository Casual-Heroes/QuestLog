"""Read-only FFXIV item catalog shared by the website and JSON endpoints."""

import json
import sqlite3
import unicodedata
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode

from django.conf import settings

ICON_BASE = 'https://v2.xivapi.com/api/asset'
PAGE_SIZE = 30
DUTY_SOURCE_TYPES = {
    'dungeon': 'Dungeons',
    'raid': 'Raids',
    'trial': 'Trials',
    'ultimate': 'Ultimate raids',
    'deep_dungeon': 'Deep dungeons',
    'variant_criterion': 'Variant & criterion dungeons',
    'chaotic_raid': 'Chaotic alliance raids',
    'masked_carnivale': 'The Masked Carnivale',
}
OTHER_SOURCE_TYPES = {
    'crafted': 'Crafted',
    'exchange': 'Exchange shop',
    'gathered': 'Gathered',
    'vendor': 'Gil vendor',
    'quest': 'Quest reward',
}
SOURCE_TYPES = {**DUTY_SOURCE_TYPES, **OTHER_SOURCE_TYPES}
SORT_OPTIONS = {
    'name': ('Name (A–Z)', 'search_name, id'),
    'name_desc': ('Name (Z–A)', 'search_name DESC, id'),
    'item_level_desc': ('Item level (high to low)', 'item_level DESC, search_name, id'),
    'item_level': ('Item level (low to high)', 'item_level ASC, search_name, id'),
    'equip_level_desc': ('Required level (high to low)', 'required_level DESC NULLS LAST, search_name, id'),
    'equip_level': ('Required level (low to high)', 'required_level ASC NULLS LAST, search_name, id'),
    'category': ('Category (A–Z)', 'category COLLATE NOCASE, search_name, id'),
    'source': ('Acquisition (A–Z)', 'first_source COLLATE NOCASE ASC NULLS LAST, search_name, id'),
}


class CatalogUnavailable(Exception):
    pass


def normalize_name(value):
    return unicodedata.normalize('NFKC', value).casefold()


def catalog_path() -> Path:
    return Path(getattr(settings, 'FFXIV_ITEM_CATALOG_PATH',
                        Path(settings.BASE_DIR) / 'runtime_data/ffxiv/item-catalog.sqlite3'))


@contextmanager
def open_catalog():
    try:
        connection = sqlite3.connect(catalog_path().resolve().as_uri() + '?mode=ro', uri=True)
        connection.row_factory = sqlite3.Row
        try:
            yield connection
        finally:
            connection.close()
    except sqlite3.Error as exc:
        raise CatalogUnavailable from exc


def catalog_source(db):
    return validate_catalog_source(dict(db.execute('SELECT key, value FROM metadata')))


def validate_catalog_source(source: dict[str, str]) -> dict[str, str]:
    if source.get('format') != '1' or not all(source.get(key) for key in ('version', 'patch', 'items')):
        raise CatalogUnavailable
    return source


def icon_url(path, version):
    if not path:
        return ''
    return ICON_BASE + '?' + urlencode({'path': path, 'format': 'png', 'version': version})


def acquisition_tables(db):
    return tuple(row[0] for row in db.execute(
        "SELECT name FROM sqlite_master WHERE type = 'table'"
        " AND name IN ('item_acquisition', 'item_duty_acquisition') ORDER BY name"
    ))


def available_source_types(db):
    kinds = {
        row[0] for table in acquisition_tables(db)
        for row in db.execute(f'SELECT DISTINCT kind FROM {table}')
    }
    return {
        'Duty rewards': {key: label for key, label in DUTY_SOURCE_TYPES.items() if key in kinds},
        'Other sources': {key: label for key, label in OTHER_SOURCE_TYPES.items() if key in kinds},
    }


def available_duties(db):
    if 'item_duty_acquisition' not in acquisition_tables(db):
        return {}
    groups = {}
    for row in db.execute(
        'SELECT kind, duty_id AS id, MIN(name) AS name FROM item_duty_acquisition'
        ' GROUP BY kind, duty_id ORDER BY name COLLATE NOCASE, duty_id'
    ):
        groups.setdefault(row['kind'], []).append(dict(row))
    return {
        kind: {'label': label, 'entries': groups[kind]}
        for kind, label in DUTY_SOURCE_TYPES.items() if kind in groups
    }


def acquisitions(db, item_ids):
    if not item_ids:
        return {}
    placeholders = ', '.join('?' for _ in item_ids)
    grouped = {}
    for table in acquisition_tables(db):
        duty = table == 'item_duty_acquisition'
        quest_key = not duty and any(
            column[1] == 'source_id' for column in db.execute('PRAGMA table_info(item_acquisition)')
        )
        detail_column = ''
        if duty:
            detail_column = ', duty_id'
        elif quest_key:
            detail_column = ", CASE WHEN kind = 'quest' THEN source_id END AS quest_id"
        rows = db.execute(
            f'SELECT DISTINCT item_id, kind, name{detail_column} FROM {table}'
            f' WHERE item_id IN ({placeholders})',
            item_ids,
        )
        for row in rows:
            source = {'type': row['kind'], 'label': SOURCE_TYPES[row['kind']], 'name': row['name']}
            if duty:
                source.update(duty_id=row['duty_id'], provider='FFXIV Teamcraft')
            elif quest_key and row['quest_id']:
                source['quest_id'] = row['quest_id']
            grouped.setdefault(row['item_id'], []).append(source)
    for entries in grouped.values():
        entries.sort(key=lambda entry: (entry['label'].casefold(), entry['name'].casefold()))
    return grouped


def shop_offers(db, item_id):
    if not db.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'item_shop_offer'"
    ).fetchone():
        return []
    return [
        json.loads(row['offer'])
        for row in db.execute(
            "SELECT offer FROM item_shop_offer WHERE item_id = ? "
            "ORDER BY COALESCE(json_extract(offer, '$.historical'), 0), offer",
            (item_id,),
        )
    ]


def browse(db, query, category, page, *, sort='name', source_type='', duty_id=None):
    where = []
    values = []
    if query:
        values.append(normalize_name(query))
        if query.isascii() and query.isdigit() and len(query) <= 9:
            where.append('(instr(search_name, ?) > 0 OR id = ?)')
            values.append(int(query))
        else:
            where.append('instr(search_name, ?) > 0')
    if category is not None:
        where.append('category_id = ?')
        values.append(category)
    indexed = acquisition_tables(db)
    if duty_id is not None:
        if 'item_duty_acquisition' in indexed:
            duty_clause = 'a.item_id = items.id AND a.duty_id = ?'
            values.append(duty_id)
            if source_type:
                duty_clause += ' AND a.kind = ?'
                values.append(source_type)
            where.append(f'EXISTS (SELECT 1 FROM item_duty_acquisition a WHERE {duty_clause})')
        else:
            where.append('0')
    elif source_type:
        table = 'item_duty_acquisition' if source_type in DUTY_SOURCE_TYPES else 'item_acquisition'
        if table in indexed:
            where.append(f'EXISTS (SELECT 1 FROM {table} a WHERE a.item_id = items.id AND a.kind = ?)')
            values.append(source_type)
        else:
            where.append('0')
    clause = ' WHERE ' + ' AND '.join(where) if where else ''
    count = db.execute('SELECT count(*) FROM items' + clause, values).fetchone()[0]
    pages = max(1, (count + PAGE_SIZE - 1) // PAGE_SIZE)
    page = min(max(page, 1), pages)
    first_source = 'NULL'
    if indexed and sort == 'source':
        cases = ' '.join(f"WHEN '{key}' THEN '{label}'" for key, label in SOURCE_TYPES.items())
        kind_queries = ' UNION ALL '.join(f'SELECT kind FROM {table} WHERE item_id = items.id' for table in indexed)
        first_source = f'(SELECT MIN(CASE kind {cases} END COLLATE NOCASE) FROM ({kind_queries}))'
    order = SORT_OPTIONS.get(sort, SORT_OPTIONS['name'])[1]
    rows = db.execute(
        'SELECT id, name, category, icon, item_level, '
        "NULLIF(json_extract(payload, '$.equip_level'), 0) AS required_level, "
        f'{first_source} AS first_source FROM items{clause} ORDER BY {order} LIMIT ? OFFSET ?',
        [*values, PAGE_SIZE, (page - 1) * PAGE_SIZE],
    )
    items = [dict(row) for row in rows]
    sources = acquisitions(db, [item['id'] for item in items])
    for item in items:
        item.pop('first_source')
        item['sources'] = sources.get(item['id'], [])
        item['source_labels'] = list(dict.fromkeys(source['label'] for source in item['sources']))
    return items, count, page, pages


def get_item(db, item_id):
    row = db.execute('SELECT payload FROM items WHERE id = ?', (item_id,)).fetchone()
    return json.loads(row['payload']) if row else None


def link_equipped_items(gear):
    """Add catalog IDs where a Lodestone item's exact name and level identify one record."""
    names = {normalize_name(item['name']) for item in gear if item.get('name')}
    if not names:
        return gear
    placeholders = ', '.join('?' for _ in names)
    candidates = {}
    try:
        with open_catalog() as db:
            catalog_source(db)
            for row in db.execute(
                f'SELECT id, search_name, item_level FROM items WHERE search_name IN ({placeholders})',
                tuple(names),
            ):
                candidates.setdefault(row['search_name'], []).append(row)
    except CatalogUnavailable:
        return gear

    linked = []
    for item in gear:
        matches = candidates.get(normalize_name(item.get('name') or ''), ())
        if item.get('item_level') is not None:
            matches = [row for row in matches if row['item_level'] == item['item_level']]
        linked.append({**item, 'catalog_id': matches[0]['id']} if len(matches) == 1 else item)
    return linked
