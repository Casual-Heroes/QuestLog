"""Public FFXIV records for the QuestLog header search."""

import logging
import time

from django.urls import reverse

from app.db import get_db_session
from app.ffxiv import collection_catalog, item_catalog, quest_directory
from app.ffxiv.character_directory import search_directory
from app.ffxiv.community_preview import blocked_player_ids
from app.lfg.lfg_schema import FFXIV_GAME_NAMES
from app.lfg.lfg_service import list_forming_groups


logger = logging.getLogger(__name__)


def _item_results(query, limit):
    needle = item_catalog.normalize_name(query)
    with item_catalog.open_catalog() as db:
        item_catalog.catalog_source(db)
        rows = db.execute(
            'SELECT id, name, category FROM items '
            'WHERE instr(search_name, ?) > 0 OR CAST(id AS TEXT) = ? '
            'ORDER BY CASE WHEN search_name = ? OR CAST(id AS TEXT) = ? THEN 0 '
            'WHEN instr(search_name, ?) = 1 THEN 1 ELSE 2 END, search_name, id LIMIT ?',
            (needle, needle, needle, needle, needle, limit),
        ).fetchall()
    return [
        dict(label=row['name'], kind='Item', summary=row['category'],
             url=reverse('ffxiv_item', args=[row['id']]))
        for row in rows
    ]


def _quest_results(query, limit):
    catalog = quest_directory.browse(q=query)
    results = [
        dict(label=row['name'], kind='Quest', summary=row['genre'],
             url=reverse('ffxiv_quest', args=[row['id']]))
        for row in catalog['results'][:limit]
    ]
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
    with collection_catalog.open_catalog() as db:
        rows = db.execute(
            'SELECT category, id, name FROM collectibles WHERE instr(search_name, ?) > 0 '
            'ORDER BY CASE WHEN search_name = ? THEN 0 WHEN instr(search_name, ?) = 1 THEN 1 ELSE 2 END, '
            'search_name, category, id LIMIT ?', (needle, needle, needle, limit),
        ).fetchall()
    return [
        dict(label=row['name'], kind=collection_catalog.CATEGORIES[row['category']],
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
