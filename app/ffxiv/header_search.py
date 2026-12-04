"""Public FFXIV records for the QuestLog header search."""

import logging
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from urllib.parse import urlsplit

from django.urls import reverse
from sqlalchemy import String, bindparam, case, cast, column, create_engine, func, or_, select, table
from sqlalchemy.engine import Connection
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool

from app.db import get_db_session
from app.ffxiv import collection_catalog, item_catalog, quest_directory
from app.ffxiv.character_directory import search_directory
from app.ffxiv.community_preview import blocked_player_ids
from app.ffxiv.job_icons import is_job_icon_url, job_icon_url
from app.lfg.lfg_schema import FFXIV_GAME_NAMES
from app.lfg.lfg_service import list_forming_groups


logger = logging.getLogger(__name__)
_ITEMS = table('items', column('id'), column('name'), column('category'), column('search_name'), column('icon'))
_COLLECTIBLES = table('collectibles', column('category'), column('id'), column('name'), column('search_name'),
                      column('payload'))
_METADATA = table('metadata', column('key'), column('value'))


def is_catalog_icon_url(value: str | None) -> bool:
    """Only permit browser image loads from known FFXIV asset paths."""
    if not value or '\\' in value or any(char.isspace() for char in value):
        return False
    try:
        url = urlsplit(value)
    except ValueError:
        return False
    if url.scheme != 'https' or url.fragment:
        return False
    return (
        is_job_icon_url(value)
        or (url.netloc == 'v2.xivapi.com' and url.path == '/api/asset')
        or (url.netloc == 'ffxivcollect.com' and not url.query
            and url.path.startswith('/images/') and url.path.endswith('.webp')
            and '%' not in url.path and not {'.', '..'}.intersection(url.path.split('/')))
    )


@contextmanager
def _open_catalog(path: Path) -> Iterator[Connection]:
    uri = path.resolve().as_uri() + '?mode=ro'
    engine = create_engine('sqlite://', creator=lambda: sqlite3.connect(uri, uri=True), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            yield connection
    except DBAPIError as exc:
        raise item_catalog.CatalogUnavailable from exc
    finally:
        engine.dispose()


def _item_results(query, limit):
    needle = item_catalog.normalize_name(query)
    items = _ITEMS.c
    term = bindparam('term')
    position = func.instr(items.search_name, term)
    id_matches = cast(items.id, String) == term
    rank = case((or_(items.search_name == term, id_matches), 0), (position == 1, 1), else_=2)
    statement = (select(items.id, items.name, items.category, items.icon)
                 .where(or_(position > 0, id_matches))
                 .order_by(rank, items.search_name, items.id)
                 .limit(limit))
    with _open_catalog(item_catalog.catalog_path()) as db:
        source = dict(db.execute(select(_METADATA.c.key, _METADATA.c.value)).tuples().all())
        item_catalog.validate_catalog_source(source)
        rows = db.execute(statement, {'term': needle}).mappings().all()
    return [
        dict(label=row['name'], kind='Item', summary=row['category'],
             icon_url=item_catalog.icon_url(row['icon'], source['version']),
             url=reverse('ffxiv_item', args=[row['id']]))
        for row in rows
    ]


def _quest_results(query, limit):
    catalog = quest_directory.browse(q=query)
    results = []
    for row in catalog["results"][:limit]:
        job = row.get("verified_job_unlock", {}).get("job")
        results.append(dict(label=row["name"], kind="Quest", summary=row["genre"],
                            icon_url=job_icon_url(job.lower()) if job else None,
                            url=reverse("ffxiv_quest", args=[row["id"]])))
    needle = quest_directory.key(query)
    _, records, _, _, jobs, _ = quest_directory.catalog()
    unlock_terms = {
        code: name for code, name in jobs.items()
        if needle in {quest_directory.key(name), f'unlock {quest_directory.key(name)}',
                      f'{quest_directory.key(name)} unlock'}
    }
    if unlock_terms:
        for _, row, _ in records.values():
            code = row.get('verified_job_unlock', {}).get('job')
            if code in unlock_terms:
                results.append(dict(label=unlock_terms[code], kind='Job unlock', summary=row['name'],
                                    icon_url=job_icon_url(code.lower()),
                                    url=reverse('ffxiv_quest', args=[row['id']])))
    return results


def _duty_and_zone_results(query, limit):
    needle = quest_directory.key(query)
    _, _, zones, _, _, duties = quest_directory.catalog()
    matches = [(name, duty_id) for duty_id, name in duties.items() if needle in quest_directory.key(name)]
    matches.sort(key=lambda row: (not quest_directory.key(row[0]).startswith(needle), row[0].casefold(), row[1]))
    results = [
        dict(label=name, kind='Duty', summary='Quests associated with this duty',
             url=reverse('ffxiv_quests', query={'duty_id': duty_id}))
        for name, duty_id in matches[:limit]
    ]
    matched_zones = [zone for zone in zones if needle in quest_directory.key(zone)]
    matched_zones.sort(key=lambda zone: (not quest_directory.key(zone).startswith(needle), zone.casefold()))
    results.extend(
        dict(label=zone, kind='Zone', summary='Quests in this zone',
             url=reverse('ffxiv_quests', query={'zone': zone}))
        for zone in matched_zones[:limit]
    )
    return results


def _collection_results(query, limit):
    needle = item_catalog.normalize_name(query)
    entries = _COLLECTIBLES.c
    term = bindparam('term')
    position = func.instr(entries.search_name, term)
    rank = case((entries.search_name == term, 0), (position == 1, 1), else_=2)
    icon = case((func.json_valid(entries.payload), func.json_extract(entries.payload, '$.icon'))).label('icon')
    statement = (select(entries.category, entries.id, entries.name, icon)
                 .where(position > 0)
                 .order_by(rank, entries.search_name, entries.category, entries.id)
                 .limit(limit))
    with _open_catalog(collection_catalog.catalog_path()) as db:
        rows = db.execute(statement, {'term': needle}).mappings().all()
    return [
        dict(label=row['name'], kind=collection_catalog.CATEGORIES[row['category']], icon_url=row['icon'],
             url=reverse('ffxiv_collection_entry', args=[row['category'], row['id']]))
        for row in rows if row['category'] in collection_catalog.CATEGORIES
    ]


def catalog_results(query, limit):
    rows = []
    failures = 0
    sources = (_item_results, _quest_results, _duty_and_zone_results, _collection_results)
    for source in sources:
        try:
            rows.extend(source(query, limit))
        except item_catalog.CatalogUnavailable:
            failures += 1
            logger.warning('FFXIV header catalog unavailable: %s', source.__name__)
    if failures == len(sources):
        raise item_catalog.CatalogUnavailable
    return rows


def community_results(query, viewer, *, limit):
    """Read viewer-filtered records live so search does not retain visibility decisions."""
    with get_db_session() as db:
        people, companies = search_directory(db, viewer, query, limit=limit)
        groups = list_forming_groups(
            db, game_names=FFXIV_GAME_NAMES, blocked_ids=blocked_player_ids(db, viewer),
            now=int(time.time()), limit=limit, title_query=query,
        )
        rows = [
            dict(label=name, kind='Character', summary=world, url=reverse('ffxiv_public_character', args=[character_id]))
            for character_id, name, world in people
            if character_id and character_id.isascii() and character_id.isdecimal()
        ]
        rows.extend(
            dict(label=name, kind='Free Company', summary=world, url=reverse(
                'ffxiv_characters', query={'company': name, 'directory_world': world}, fragment='browse',
            ))
            for name, world in companies if name
        )
        rows.extend(
            dict(label=group.title, kind='Party Finder', url=(
                reverse('questlog_web_lfg_detail_token', args=[group.share_token]) if group.share_token
                else reverse('questlog_web_lfg_detail', args=[group.id])
            ))
            for group in groups
        )
    return rows
