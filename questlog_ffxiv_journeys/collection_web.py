"""Browser-only enrichment of already authorized Journey collection pages."""
import json
import re
import sqlite3

from django.urls import reverse
from sqlalchemy import column, create_engine, select, table
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.pool import NullPool

from app.ffxiv import collection_catalog, item_catalog
from . import companion_tracking, expanded_collections, presentation

_entries = table('collectibles', column('category'), column('id'), column('name'), column('payload'))
_links = table('collection_items', column('category'), column('id'), column('relation'), column('item_id'))
_icon = re.compile(r'https://v2\.xivapi\.com/api/asset\?format=webp&path=ui%2Ficon%2F[0-9]{6}%2F[0-9]{6}(?:_hr1)?\.tex')


def _connect() -> sqlite3.Connection:
    return sqlite3.connect(collection_catalog.catalog_path().resolve().as_uri() + '?mode=ro', uri=True)


# One read-only connection per page. Never hold a catalog open across replacements.
_catalog = create_engine('sqlite://', creator=_connect, poolclass=NullPool)


def verified_tiles(category: str, rows: list[dict]) -> list[dict]:
    """Keep the private API rows unchanged, including when no artwork can be matched."""
    if category == 'beastmaster_bestiary':
        names = expanded_collections._catalog()[category][1]
        tiles = []
        for row in rows:
            key = row['id']
            tile = dict(row)
            # Mythic XBMPet sheet audit, December 16. This range only applies to these 50 IDs.
            if type(key) is int and 1 <= key <= 50 and names.get(key) == row['name']:
                tile['icon'] = f'https://v2.xivapi.com/api/asset?format=webp&path=ui%2Ficon%2F242000%2F{242000 + key}_hr1.tex'
            tiles.append(tile)
        return tiles
    if not rows or category not in collection_catalog.CATEGORIES:
        return rows
    c = _entries.c
    query = select(c.id, c.name, c.payload).where(c.category == category, c.id.in_([r['id'] for r in rows]))
    try:
        with _catalog.connect() as db:
            matches = {(key, name): json.loads(payload).get('icon') for key, name, payload in db.execute(query)}
    except (SQLAlchemyError, ValueError, AttributeError, TypeError):
        return rows
    tiles = []
    for row in rows:
        key = row['id'], row['name']
        tile = dict(row)
        if key in matches:
            tile['url'] = reverse('ffxiv_collection_entry', args=(category, row['id']))
            icon = matches[key]
            if isinstance(icon, str) and _icon.fullmatch(icon):
                tile['icon'] = icon
        tiles.append(tile)
    return tiles


def roll_icons(rows: list[dict]) -> None:
    """Reject the broken shared image and require one distinct unlock item."""
    for row in rows:
        row['icon'] = None
    if not rows:
        return
    c = _links.c
    query = select(c.id, c.item_id).distinct().where(
        c.category == 'orchestrions', c.relation == 'unlock', c.id.in_([row['id'] for row in rows]))
    try:
        with _catalog.connect() as db:
            unlocks = {}
            for key, item in db.execute(query):
                unlocks[key] = item if key not in unlocks else None
        with item_catalog.open_catalog() as items:
            for row in rows:
                identity = unlocks.get(row['id'])
                if type(identity) is int and 0 < identity < 2**31:
                    row['icon'] = presentation.asset_href('item', identity, items)
    except (SQLAlchemyError, item_catalog.CatalogUnavailable):
        return


def mark_registered(db, source: dict, domain: str, catalog: dict, names: dict | None = None) -> None:
    """Intersect positive observations with this catalog page, independently of the saved-list page."""
    if not catalog or not catalog.get('rows'):
        return
    ids = {key for _, key, _ in companion_tracking.registration_observations(db, source, domain)}
    if names is None:
        ids.intersection_update(companion_tracking.approved_ids(domain)[0])
    for row in catalog['rows']:
        if row['id'] in ids and (names is None or names.get(row['id']) == row['name']):
            row['status'] = 'Complete · Tracker verified' if row['status'] else 'Tracker verified'
    catalog['note'] = ('Tracker labels show saved registrations for this Journey. '
                       'An unmarked entry has no confirmed status here.')
    if domain == 'achievements':
        catalog['note'] += ' Complete indicates a saved Lodestone completion.'
