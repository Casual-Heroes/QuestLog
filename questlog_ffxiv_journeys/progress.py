"""Opt-in enrichment for the browser Journey using existing QuestLog records."""

import hashlib
import json
import re
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

from django.http import HttpResponseNotModified
from django.shortcuts import render
from django.urls import reverse
from sqlalchemy import BigInteger, Boolean, Column, MetaData, String, Table, inspect, select
from sqlalchemy.exc import SQLAlchemyError

from app.ffxiv import collection_catalog, item_catalog, lodestone_profile
from app.ffxiv.fc_clear_catalog import canonical_clear_key, clear_names
from app.ffxiv.models import (
    WebFfxivCharacter, WebFfxivClear, WebFfxivDeepDungeonPB, WebFfxivDeepDungeonRun,
    WebFfxivFieldOps, WebFfxivTriadCard,
)
from app.journeys.state import normalize_plain_text
from . import collection_web, triad
from .schema import OPTIONS

metadata = MetaData()
SHARE_FIELDS = ('share_character', 'share_collections', 'share_activity', 'share_estate')
ESTATE_FIELDS = ('estate_world', 'estate_district', 'estate_ward', 'estate_plot')
preferences = Table(
    'web_ffxiv_journey_progress', metadata,
    Column('source_id', BigInteger, primary_key=True, autoincrement=False),
    Column('owner_id', BigInteger, nullable=False),
    Column('source_digest', String(64), nullable=False),
    Column('character_id', BigInteger),
    Column('revision', BigInteger, nullable=False),
    *(Column(field, Boolean, nullable=False) for field in SHARE_FIELDS),
    *(Column(field, String(80)) for field in ESTATE_FIELDS),
    **OPTIONS,
)
collection_shares = Table(
    'web_ffxiv_journey_collection_shares', metadata,
    Column('source_id', BigInteger, primary_key=True, autoincrement=False),
    Column('owner_id', BigInteger, nullable=False),
    Column('source_digest', String(64), nullable=False),
    **OPTIONS,
)
EXTRA_CATEGORIES = {
    'achievements': 'Achievements', 'relics': 'Relics by series',
    **{key: label for key, label in collection_catalog.CATEGORIES.items()
       if key not in ('mounts', 'minions', 'achievements', 'cards')},
}
COLLECTION_CATEGORIES = {
    'mounts': 'Mounts',
    'minions': 'Minions',
    'relics': 'Relics',
    'cards': 'Triple Triad',
    **{key: label for key, label in EXTRA_CATEGORIES.items() if key != 'relics'},
}
COLLECTION_PAGE_SIZE = 20


def _collection_href(category, **values):
    return '?' + urlencode({'collection': category, **values}) + '#xiv-journey-collections'


def available(db):
    return inspect(db.connection()).has_table(preferences.name)


def _identity(row):
    return {
        'source_id': row['id'], 'owner_id': row['user_id'],
        'source_digest': hashlib.sha256(row['session_token'].encode()).hexdigest(),
    }


def _saved(db, row):
    return db.execute(select(preferences).filter_by(**_identity(row))).mappings().first()


def _characters(db, owner):
    return db.query(WebFfxivCharacter).filter_by(user_id=owner)


class StaleProgress(ValueError):
    pass


def save(db, row, values):
    """Save against the canonical owner and the exact rendered preference revision."""
    if not available(db):
        raise ValueError('Journey progress settings are temporarily unavailable.')
    saved = _saved(db, row)
    revision = saved['revision'] if saved else 0
    if values.get('progress_revision') != str(revision):
        raise StaleProgress('Journey progress settings changed. Reload before saving.')
    raw_character = values.get('progress_character', '')
    character = None
    if raw_character:
        if not raw_character.isascii() or not raw_character.isdecimal() or len(raw_character) > 10:
            raise ValueError('Choose one of your linked characters.')
        character = _characters(db, row['user_id']).filter_by(id=int(raw_character)).first()
        if character is None:
            raise ValueError('Choose one of your linked characters.')
    character_id = character.id if character else None
    changed = bool(saved and saved['character_id'] != character_id)
    can_share_expanded = inspect(db.connection()).has_table(collection_shares.name)
    if values.get('share_expanded_collections') == 'yes' and not can_share_expanded:
        raise ValueError('Expanded collection sharing is temporarily unavailable.')
    updates = {'character_id': character_id, 'revision': revision + 1}
    for field in SHARE_FIELDS:
        updates[field] = values.get(field) == 'yes' and (
            field == 'share_activity' or (character is not None and not changed)
        )

    if character and not changed:
        estate = {field: normalize_plain_text(values.get(field), 80) for field in ESTATE_FIELDS}
        if any(estate.values()):
            if not all(estate.values()):
                raise ValueError('Enter the estate world, district, ward, and plot.')
            for field, maximum in (('estate_ward', 30), ('estate_plot', 60)):
                value = estate[field]
                if not value.isascii() or not value.isdecimal() or len(value) > 2 or not 1 <= int(value) <= maximum:
                    raise ValueError('Enter a valid housing ward and plot.')
    else:
        estate = dict.fromkeys(ESTATE_FIELDS)
    updates.update(estate)
    if saved:
        db.execute(preferences.update().filter_by(**_identity(row)).values(**updates))
    else:
        db.execute(preferences.insert().values(**_identity(row), **updates))
    if can_share_expanded:
        identity = _identity(row)
        db.execute(collection_shares.delete().filter_by(**identity))
        if character and not changed and values.get('share_expanded_collections') == 'yes':
            db.execute(collection_shares.insert().values(**identity))


def _list(raw):
    try:
        value = json.loads(raw or 'null')
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, list) else None


def _public_image(value):
    return lodestone_profile._image_url({'src': value}) if value else ''


def _character(character, profile):
    roles = {}
    for job in _list(character.jobs_json) or []:
        if not isinstance(job, dict) or not job.get('name'):
            continue
        roles.setdefault(job.get('role') or 'Other', []).append({
            'name': job['name'], 'level': job.get('level'),
            'icon': _public_image(job.get('icon_url')),
        })
    lodestone_id = character.lodestone_id
    company_url = profile.get('free_company_url') or ''
    if not re.fullmatch(r'https://na\.finalfantasyxiv\.com/lodestone/freecompany/[0-9]{1,20}/', company_url):
        company_url = ''
    summary = {
        'name': character.character_name, 'world': character.world, 'datacenter': character.datacenter,
        'portrait': _public_image(character.portrait_url), 'company': character.free_company,
        'company_url': company_url,
        'jobs': roles, 'synced_at': _date(character.last_synced_at),
        'stale': character.sync_status != 'ok' or profile.get('stale', False),
        'url': reverse('ffxiv_public_character', args=[lodestone_id])
        if lodestone_id and lodestone_id.isascii() and lodestone_id.isdecimal() else '',
    }
    return summary


def _date(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).date() if epoch else None


def _collectibles(character, category):
    raw = _list(getattr(character, f'{category}_json'))
    count = getattr(character, f'{category[:-1]}_count')
    names = [
        name for name in (raw or []) if isinstance(name, str) and name
        and not re.fullmatch(r'[0-9a-fA-F]{16,64}', name)
    ]
    owned = [{'name': name} for name in names]
    missing = None
    try:
        with collection_catalog.open_catalog() as catalog:
            index = {}
            for row in catalog.execute(
                'SELECT id, name, search_name, payload FROM collectibles WHERE category=? ORDER BY search_name, id',
                (category,),
            ):
                index.setdefault(row['search_name'], []).append({
                    **collection_catalog.list_entry(row),
                    'url': reverse('ffxiv_collection_entry', args=[category, row['id']]),
                })
        common = [item_catalog.normalize_name(name) for name in names]
        for entry, key in zip(owned, common):
            if len(index.get(key, ())) == 1:
                entry.update(url=index[key][0]['url'], icon=index[key][0]['icon'])
        if (character.sync_status == 'ok' and raw and len(raw) == len(names) == count
                and index and all(len(index.get(key, ())) == 1 for key in common)):
            owned_names = set(common)
            missing = [entry for key, entries in index.items() if key not in owned_names for entry in entries]
    except item_catalog.CatalogUnavailable:
        pass
    return {'owned': owned if raw is not None and names else None, 'missing': missing}


def _safe_rows(db, model, owner):
    if not inspect(db.connection()).has_table(model.__tablename__):
        return None
    return db.query(model).filter_by(user_id=owner)


def _account(db, owner):
    from app.ffxiv.views_ffxiv_deepdungeon import DUNGEONS
    from app.ffxiv.views_ffxiv_fieldops import ZONES

    result = {'runs': None, 'bests': None, 'field': None, 'clears': None}
    for key, model in (('runs', WebFfxivDeepDungeonRun), ('bests', WebFfxivDeepDungeonPB)):
        query = _safe_rows(db, model, owner)
        if query is not None:
            result[key] = [
                {'name': DUNGEONS[run.dungeon]['name'], 'icon': DUNGEONS[run.dungeon]['icon'], 'floor': run.floor_end,
                 'cleared': bool(run.is_clear), 'job': run.job, 'kos': run.kos,
                 'party_size': run.party_size, 'date': _date(run.run_at)}
                for run in query.order_by(model.run_at.desc(), model.id.desc()).limit(50)
                if run.dungeon in DUNGEONS
            ]
    field = _safe_rows(db, WebFfxivFieldOps, owner)
    if field is not None:
        labels = (('elemental_level', 'Elemental level'), ('logos_actions', 'Logos actions'),
                  ('resistance_rank', 'Resistance rank'), ('mettle', 'Mettle'),
                  ('ces_completed', 'Critical engagements'), ('knowledge_level', 'Knowledge level'),
                  ('phantom_unlocked', 'Phantom jobs unlocked'), ('phantom_mastered', 'Phantom jobs mastered'),
                  ('forked_clears', 'Forked Tower clears'), ('relic_stage', 'Relic stage'), ('armor_stage', 'Armor stage'))
        result['field'] = [
            {'name': ZONES[zone.zone]['name'], 'icon': ZONES[zone.zone]['icon'],
             'values': [(label, getattr(zone, field)) for field, label in labels
                                                         if getattr(zone, field) is not None]}
            for zone in field.order_by(WebFfxivFieldOps.zone) if zone.zone in ZONES
        ]
    clears = _safe_rows(db, WebFfxivClear, owner)
    if clears is not None:
        names = clear_names()
        clear_keys = dict.fromkeys(
            canonical_clear_key(clear.content_key)
            for clear in clears.order_by(WebFfxivClear.cleared_at.desc()).limit(200)
        )
        result['clears'] = [
            names.get(key, key.upper()) for key in clear_keys
        ]
    return result


def _triad(db, owner, source=None, search=''):
    cards = _safe_rows(db, WebFfxivTriadCard, owner)
    if cards is None:
        return None
    manual = {row.card_id for row in cards}
    registered = triad.registered_ids(db, source) if source is not None else set()
    claimed = manual | registered
    owned = [{'name': f'Card #{card_id}'} for card_id in sorted(claimed)]
    missing = None
    try:
        with collection_catalog.open_catalog() as catalog:
            entries = {
                row['id']: {
                    **collection_catalog.list_entry(row),
                    'url': reverse('ffxiv_collection_entry', args=['cards', row['id']]),
                }
                for row in catalog.execute(
                    "SELECT id, name, payload FROM collectibles WHERE category='cards' ORDER BY id"
                )
            }
        if entries:
            if source is None:
                owned = [entries.get(card_id, {'name': f'Card #{card_id}'}) for card_id in sorted(claimed)]
            else:
                owned = [
                    {**entry, 'icon': (
                        reverse('ffxiv_companion_presentation_asset', args=['card', card_id])
                        if card_id in registered and entry['icon'] else entry['icon']
                    ), 'status': (
                        'Registered in game · Marked manually' if card_id in registered and card_id in manual
                        else 'Registered in game' if card_id in registered else 'Marked manually'
                    )}
                    for card_id, entry in entries.items() if card_id in claimed
                ]
            missing = [entry for card_id, entry in entries.items() if card_id not in claimed]
    except item_catalog.CatalogUnavailable:
        pass
    result = {'owned': owned, 'missing': missing}
    if source is not None:
        needle = search.casefold()
        result.update(owned_count=len(owned), missing_count=len(missing) if missing is not None else None,
                      search=search)
        if needle:
            for group, rows in (('owned', owned), ('missing', missing)):
                if rows is not None:
                    result[group] = [entry for entry in rows if needle in entry['name'].casefold()]
    return result


def _relics(db, character, *, hide_empty_zodiac=False):
    from app.ffxiv.models import WebFfxivRelicProgress
    from app.ffxiv.views_relics import _tracked_relics, read_relic_progress

    if not inspect(db.connection()).has_table(WebFfxivRelicProgress.__tablename__):
        return None
    saved = read_relic_progress(db, character.id)
    if hide_empty_zodiac:
        saved = {key: count for key, count in saved.items() if key[0] != 'zodiac' or count > 0}
    return _tracked_relics(saved)


def _page_params(params: dict, key: str) -> dict:
    value = (params or {}).get(key, '')
    return {key: value} if re.fullmatch(r'[1-9][0-9]{0,3}', value) else {}


def _bestiary_page(names: dict, params: dict) -> dict:
    category = 'beastmaster_bestiary'
    page = int(_page_params(params, 'collection_page').get('collection_page', 1))
    start = (page - 1) * COLLECTION_PAGE_SIZE
    keys = sorted(names)[start:start + COLLECTION_PAGE_SIZE]
    rows = [{'id': key, 'name': names[key], 'status': ''} for key in keys]
    position = _page_params(params, 'verified_page')
    return {
        'title': "Master’s Bestiary", 'available': True, 'total': len(names),
        'rows': collection_web.verified_tiles(category, rows),
        'previous': _collection_href(category, collection_page=page-1, **position) if page > 1 else None,
        'next': _collection_href(category, collection_page=page+1, **position)
        if start + COLLECTION_PAGE_SIZE < len(names) else None,
    }


def _catalog_page(db, character, params):
    params = params or {}
    category = params.get('collection', 'achievements')
    if category not in EXTRA_CATEGORIES:
        category = 'achievements'
    raw_page = params.get('collection_page', '1')
    page = max(1, int(raw_page)) if re.fullmatch(r'[0-9]{1,4}', raw_page) else 1

    result = {
        'title': EXTRA_CATEGORIES[category],
        'rows': [], 'available': False,
    }
    if category == 'relics':
        from app.ffxiv.models import WebFfxivRelicProgress
        from app.ffxiv.views_relics import RELIC_SERIES, _expansion_name, build_relic_collection, read_relic_progress

        series = params.get('relic_series')
        if series not in RELIC_SERIES:
            series = next(iter(RELIC_SERIES))
        saved = (read_relic_progress(db, character.id)
                 if inspect(db.connection()).has_table(WebFfxivRelicProgress.__tablename__) else None)
        result['series'] = [
            {'label': f"{group['name']} · {_expansion_name(group['expansion'])}",
             'href': _collection_href('relics', relic_series=key), 'selected': key == series}
            for key, group in RELIC_SERIES.items()
        ]
        relics = build_relic_collection(saved, series=series)
        result.update(available=relics['items_available'], total=relics['groups'][0]['total'],
                      title=next(entry['label'] for entry in result['series'] if entry['selected']))
        rows = [
            {'name': item['name'], 'icon': item.get('icon_url'), 'url': reverse('ffxiv_item', args=[item['id']]),
             'status': 'Collected' if item['collected'] else 'Not tracked' if saved is not None else ''}
            for item in relics['groups'][0]['items']
        ]
        result['note'] = 'Ownership comes from saved Relic Tracker progress.'
        result['rows'] = rows[(page - 1) * COLLECTION_PAGE_SIZE:page * COLLECTION_PAGE_SIZE]
        row_total = len(rows)
        page_values = {'relic_series': series}
    else:
        achieved = set()
        if category == 'achievements':
            try:
                saved = json.loads(character.achievements_json or '{}')
            except (TypeError, ValueError):
                saved = {}
            if isinstance(saved, dict):
                achieved = {
                    entry.get('id') for entries in saved.values() if isinstance(entries, list)
                    for entry in entries if isinstance(entry, dict) and entry.get('completed') is True
                    and type(entry.get('id')) is int
                }
        result['note'] = (
            'Verified completions come from your saved Lodestone snapshot.'
            if achieved else 'Catalog items · ownership has not been verified here.'
        )
        try:
            with collection_catalog.open_catalog() as catalog:
                row_total = catalog.execute('SELECT COUNT(*) FROM collectibles WHERE category=?', (category,)).fetchone()[0]
                records = catalog.execute(
                    'SELECT id, name, payload FROM collectibles WHERE category=? ORDER BY search_name, id LIMIT ? OFFSET ?',
                    (category, COLLECTION_PAGE_SIZE, (page - 1) * COLLECTION_PAGE_SIZE),
                )
                result['rows'] = [
                    {**collection_catalog.list_entry(entry),
                     'status': 'Complete' if entry['id'] in achieved else '',
                     'url': reverse('ffxiv_collection_entry', args=(category, entry['id']))}
                    for entry in records
                ]
                result.update(available=bool(row_total), total=row_total)
        except item_catalog.CatalogUnavailable:
            return result
        if category == 'orchestrions':
            collection_web.roll_icons(result['rows'])
        page_values = {}
        if category != 'records':
            page_values = _page_params(params, 'verified_page')
            if category == 'orchestrions' and params.get('collection_search'):
                page_values['collection_search'] = params['collection_search'][:80]
    if page > 1:
        result['previous'] = _collection_href(category, collection_page=page - 1, **page_values)
    if page * COLLECTION_PAGE_SIZE < row_total:
        result['next'] = _collection_href(category, collection_page=page + 1, **page_values)
    return result


def context(db, row, *, owner=False, params=None, collection_only=False):
    """Return only opted-in fields to visitors, including private-invite viewers."""
    if not available(db):
        return {}
    saved = dict(_saved(db, row) or {})
    can_share_expanded = inspect(db.connection()).has_table(collection_shares.name)
    expanded = bool(can_share_expanded and db.execute(
        select(collection_shares.c.source_id).filter_by(**_identity(row))
    ).scalar_one_or_none() is not None)
    if not owner and not expanded and not any(saved.get(field) for field in SHARE_FIELDS):
        return {}

    owner_id = row['user_id']
    has_characters = inspect(db.connection()).has_table(WebFfxivCharacter.__tablename__)
    characters = _characters(db, owner_id) if has_characters else None
    character = None
    if saved.get('character_id') and characters is not None:
        character = characters.filter_by(id=saved['character_id']).first()

    result = {}
    if owner:
        from .collections_views import owner_panel
        result['native_collection_pilot'] = owner_panel(db, row)
        from .milestones import owner_panel as milestone_panel
        panel = milestone_panel(db, row)
        if panel:
            from .relic_milestones import group
            panel["relic_families"] = group(panel["relic_milestones"])
        result["native_collection_milestones"] = panel
    if owner and not collection_only:
        result.update(choices=characters.order_by(WebFfxivCharacter.character_name, WebFfxivCharacter.id).all()
                      if characters is not None else [], settings=saved,
                      can_share_expanded=can_share_expanded, share_expanded_collections=expanded)
    profile = lodestone_profile.read_snapshot(character) if character is not None else {}
    if character is not None and (owner or (character.sync_status != 'private' and not profile.get('private'))):
        if not collection_only and (owner or saved.get('share_character')):
            result['character'] = _character(character, profile)
        if owner or saved.get('share_collections'):
            result['mounts'] = _collectibles(character, 'mounts')
            result['relics'] = _relics(db, character, hide_empty_zodiac=owner)
            result['show_relics'] = True
        if owner or expanded:
            result['show_expanded_collections'] = True
            result['minions'] = _collectibles(character, 'minions')
            result['collection_synced_at'] = _date(character.last_synced_at)
    if not collection_only and character is not None and (owner or saved.get('share_estate')) and all(saved.get(key) for key in ESTATE_FIELDS):
        result['estate'] = {key.removeprefix('estate_'): saved[key] for key in ESTATE_FIELDS}
    if owner or saved.get('share_activity'):
        result['show_triad'] = True
        if not collection_only:
            result['activity'] = _account(db, owner_id)
    visible = set()
    if owner or result.get('show_relics'):
        visible.update(('mounts', 'relics'))
    if owner or result.get('show_expanded_collections'):
        visible.add('minions')
    if result.get('show_expanded_collections'):
        visible.update(EXTRA_CATEGORIES)
    if result.get('show_triad'):
        visible.add('cards')
    if owner and result.get('native_collection_pilot'):
        visible.add('orchestrions')
    titles = COLLECTION_CATEGORIES
    native_source = None
    native_tabs = {}
    if owner:
        from . import companion_tracking, expanded_collections, service, workspace
        source = workspace.extension(db, row)
        if (source and companion_tracking.available(db) and service.source_authorized(
                db, source, int(time.time()), also_required=(service.PLAY_PROGRESS_SCOPE,))):
            native_source = source
            pins = companion_tracking.pins.c
            domains = db.execute(select(pins.domain).where(
                pins.journey_id == source['id'], pins.domain.in_(expanded_collections.DOMAINS)
            ).order_by(pins.domain)).scalars()
            aliases = {'blue_magic': 'spells', 'chocobo_bardings': 'bardings', 'fashion_accessories': 'fashions'}
            native_tabs = {aliases.get(domain, domain): domain for domain in domains}
            titles = dict(COLLECTION_CATEGORIES, beastmaster_bestiary="Master's Bestiary")
            visible.update(native_tabs)
    ordered = [key for key in titles if key in visible]
    if ordered:
        selected = (params or {}).get('collection')
        selected = selected if selected in visible else ordered[0]
        result['collection_selected'] = selected
        result['collection_title'] = titles[selected]
        result['collection_tabs'] = [
            {'label': titles[key], 'href': _collection_href(key), 'selected': key == selected}
            for key in ordered
        ]
        catalog_position = _page_params(params, 'collection_page')
        if selected in native_tabs:
            from app.alfador_tracker.protocol import TrackerError
            raw_page = (params or {}).get('verified_page', '1')
            page = max(1, min(1000, int(raw_page))) if re.fullmatch(r'[0-9]{1,4}', raw_page) else 1
            try:
                native = expanded_collections.project(db, native_source, native_tabs[selected], page)
            except TrackerError:
                result['native_collection_unavailable'] = True
            else:
                native['tiles'] = collection_web.verified_tiles(selected, native['rows'])
                native['previous'] = _collection_href(selected, verified_page=page-1, **catalog_position) if page > 1 else None
                native['next'] = _collection_href(selected, verified_page=page+1, **catalog_position) if native['has_next'] else None
                result['native_collection'] = native
        if selected == 'cards':
            source = next(iter(triad.linked_sources(db, owner_id, row['id'])), None) if owner else None
            search = (params or {}).get('collection_search', '')[:80].strip()
            result['triad'] = _triad(db, owner_id, source, search)
            if source is not None:
                result['triad_journey'] = source['source_id']
        if character is not None and result.get('show_expanded_collections') and selected in EXTRA_CATEGORIES:
            result['expanded_collections'] = _catalog_page(db, character, params)
        if result.get('native_collection'):
            domain = native_tabs[selected]
            names = expanded_collections._catalog()[domain][1]
            if selected == 'beastmaster_bestiary':
                result['expanded_collections'] = _bestiary_page(names, params)
            if result.get('expanded_collections'):
                collection_web.mark_registered(db, native_source, domain, result['expanded_collections'], names)
        if owner and selected in ('orchestrions', 'relics') and result.get('native_collection_pilot'):
            from . import companion_tracking, milestones, presentation, schema, service
            now = int(time.time())
            source = db.execute(select(schema.journeys).where(schema.journeys.c.source_id == row['id'],
                schema.journeys.c.owner_id == row['user_id'])).mappings().first()
            if source and companion_tracking.available(db) and milestones.available(db) and service.source_authorized(
                    db, source, now, also_required=(service.PLAY_PROGRESS_SCOPE,)):
                params = params or {}
                search = params.get('collection_search', '')[:80]
                raw_page = params.get('verified_page', '1')
                page = min(1000, max(1, int(raw_page))) if re.fullmatch(r'[0-9]{1,4}', raw_page) else 1
                view = 'orchestrion' if selected == 'orchestrions' else selected
                model = presentation.collections(db, source, now, view, page, search)
                model['search'] = search
                position = {**catalog_position, 'collection_search': search}
                model['previous'] = _collection_href(selected, verified_page=page-1, **position) if page > 1 else None
                model['next'] = _collection_href(selected, verified_page=page+1, **position) if model['has_next'] else None
                result['verified_collections'] = model
                if selected == 'orchestrions' and companion_tracking.approved(db, source, 'orchestrion_rolls'):
                    collection_web.mark_registered(db, source, 'orchestrion_rolls', result.get('expanded_collections'))
        catalog = result.get('expanded_collections')
        if owner and catalog and catalog.get('available') and selected != 'relics':
            catalog['has_verified_list'] = bool(
                (result.get('native_collection') or {}).get('verified_count')
                or (result.get('verified_collections') or {}).get('total_verified')
            )
    return result


def render_collection_fragment(request, db, row, *, owner=False):
    response = render(request, 'questlog_web/partials/ffxiv_journey_collections.html', {
        'journey_progress': context(db, row, owner=owner, params=request.GET, collection_only=True),
        'progress_owner': owner,
    })
    etag = '"' + hashlib.sha256(response.content).hexdigest() + '"'
    if request.headers.get('If-None-Match', '').removeprefix('W/') == etag:
        response = HttpResponseNotModified()
    response['ETag'] = etag
    response['Cache-Control'] = 'private, no-store'
    response['X-Robots-Tag'] = 'noindex'
    response['Referrer-Policy'] = 'no-referrer'
    return response
