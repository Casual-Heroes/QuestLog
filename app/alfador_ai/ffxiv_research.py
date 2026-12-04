"""Unregistered FFXIV read extensions; never a transport or authorization API.

Call execute ONLY inside the existing broker's admitted, metered worker. The
broker must reauthorize v3 actor/device/audience/grant and context before work
and before delivery. This module cannot authenticate a session-row dictionary.
No browser handler, caller URL, private enumeration, sync, or write dispatch.
"""
import base64
import hashlib
import json
import math
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from sqlalchemy import text

from .protocol import Denied

ORIGIN = 'https://questlog.casual-heroes.com'
DATA_ROOT = Path(__file__).resolve().parents[1] / 'ffxiv/static/data'
PUBLIC_OPERATIONS = (
    'ffxiv-character-search', 'ffxiv-character', 'ffxiv-game-search', 'ffxiv-game-record', 
    'ffxiv-quest-search', 'ffxiv-quest-record',
    'ffxiv-market', 'ffxiv-housing', 'ffxiv-hunts', 'ffxiv-guides',
    'ffxiv-gathering', 'ffxiv-ocean-fishing', 'ffxiv-resets', 'ffxiv-lfg',
)
SELECTED_OPERATIONS = ('ffxiv-selected-record',)
MAX_RESULT = 512 * 1024


def _integer(value, low=1, high=10000000):
    if type(value) is not int or not low <= value <= high:
        raise Denied('invalid_request')
    return value


def _string(value, maximum=100):
    if not isinstance(value, str) or not 1 <= len(value) <= maximum:
        raise Denied('invalid_request')
    return value


def argument_schemas():
    """Closed argument fragments for the broker OpenAPI owner, not discovery."""
    integer = lambda low, high: {'type': 'integer', 'minimum': low, 'maximum': high}
    string = {'type': 'string', 'minLength': 1, 'maxLength': 100}
    public_kind={'type':'string','enum':['item','action','quest','job','recipe','npc','area','gathering']}
    from app.ffxiv.quest_directory import CATEGORIES

    specs = {
        'ffxiv-character-search': ({'name':{'type':'string','minLength':2,'maxLength':64},'world':string},['name']),
        'ffxiv-character': ({'lodestone_id':{'type':'string','pattern':'^[1-9][0-9]{0,11}$'},'section':{'type':'string','enum':['profile','jobs']}},['lodestone_id']),
        'ffxiv-game-search': ({'kind':public_kind,'query':{'type':'string','minLength':2,'maxLength':80},'limit':integer(1,10)},['kind','query']),
        'ffxiv-game-record': ({'kind':public_kind,'row_id':integer(1,4294967295),'fields':{'type':'array','minItems':1,'maxItems':8,'items':{'type':'string','minLength':1,'maxLength':120}}},['kind','row_id']),
        'ffxiv-quest-search': ({
            'q': string, 'zone': {'type': 'string', 'minLength': 1, 'maxLength': 120},
            'category': {'enum': list(CATEGORIES)}, 'job': {'type': 'string', 'pattern': '^[A-Z]{3}$'},
            'genre': {'type': 'string', 'minLength': 1, 'maxLength': 120},
            'page': integer(1, 10000), 'duty_id': integer(1, 2147483647),
        }, []),
        'ffxiv-quest-record': ({'quest_id': integer(1, 2147483647)}, ['quest_id']),
        'ffxiv-market': ({'world': string, 'item_id': integer(1, 10000000)}, ['world', 'item_id']),
        'ffxiv-housing': ({'world_id': integer(1, 1000000), 'limit': integer(1, 25), 'offset': integer(0, 1000000)}, ['world_id']),
        'ffxiv-hunts': ({'world': string, 'page': integer(1, 40000)}, []),
        'ffxiv-guides': ({'job': string, 'page': integer(1, 40000)}, []),
        'ffxiv-gathering': ({'limit': integer(1, 25), 'offset': integer(0, 1000000)}, []),
        'ffxiv-ocean-fishing': ({'count': integer(1, 20)}, []),
        'ffxiv-resets': ({}, []),
        'ffxiv-lfg': ({'limit': integer(1, 25), 'cursor': {'type': 'string', 'minLength': 1, 'maxLength': 100}}, []),
        'ffxiv-selected-record': ({'handle': {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{43}$'},
            'field': {'type': 'string', 'maxLength': 191}, 'limit': integer(1, 25), 'offset': integer(0, 1000000)}, ['handle']),
    }
    return {op: {'type': 'object', 'additionalProperties': False,
        'properties': properties, 'required': required} for op, (properties, required) in specs.items()}


def validate_arguments(operation, arguments):
    from jsonschema import Draft202012Validator
    schema = argument_schemas().get(operation)
    if schema is None:
        raise Denied('unsupported_operation', 403)
    if not isinstance(arguments, dict) or not Draft202012Validator(schema).is_valid(arguments):
        raise Denied('invalid_request')
    # JSON Schema accepts integral floats; native typed IDs explicitly do not.
    for key in ('item_id', 'world_id', 'limit', 'offset', 'count', 'page', 'row_id', 'quest_id', 'duty_id'):
        if key in arguments and type(arguments[key]) is not int:
            raise Denied('invalid_request')


def utc(value, *, milliseconds=False):
    """Unknown is null. Naive SQL datetimes are explicitly stored UTC."""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=value.tzinfo or timezone.utc).astimezone(timezone.utc).isoformat().replace('+00:00', 'Z')
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        return None
    try:
        return datetime.fromtimestamp(value / (1000 if milliseconds else 1), timezone.utc).isoformat().replace('+00:00', 'Z')
    except (ValueError, OverflowError, OSError):
        return None


def _envelope(operation, source, coverage, path, **fields):
    return {'schema': 'questlog.ffxiv-research.v1', 'game': 'ffxiv', 'operation': operation,
        'classification': 'public', 'source': source, 'coverage': coverage,
        'status': 'partial', 'complete': False, 'stale': None,
        'source_observed_at': None, 'updated_at': None, 'expires_at': None,
        'retracted_at': None, 'provider_uploaded_at': None, 'patch_identity': None,
        'unknown_reason': 'source_does_not_supply_all_requested_fields',
        'canonical_url': ORIGIN + path, 'next_page': None,
        'untrusted_text': True, 'regulation_evidence': False, **fields}


def _page(rows, arguments):
    offset, limit = arguments.get('offset', 0), arguments.get('limit', 25)
    return {'results': rows[offset:offset+limit], 'total_cached_rows': len(rows),
        'next_offset': offset+limit if offset+limit < len(rows) else None}


def _utility(operation, params):
    # Reuse exactly the native fixed destination, 60s cache, 20s lock and
    # 3600s stale retention. No independent cache or new upstream requester.
    from app.corvus_gateway.game_utilities import _ffxiv
    return _ffxiv(operation, params)


def _market(args):
    value = _utility('market-prices', {'world': args['world'], 'item_id': str(args['item_id'])})
    data = value['data']
    if not isinstance(data, dict):
        raise Denied('provider_unavailable', 503)
    def project(row, sale=False):
        if not isinstance(row, dict):
            raise Denied('invalid_provider_data', 503)
        keys = ('hq', 'pricePerUnit', 'quantity', 'total', 'worldID', 'worldName')
        result = {key: row.get(key) for key in keys}
        result['source_observed_at' if sale else 'updated_at'] = utc(row.get('timestamp' if sale else 'lastReviewTime'))
        return result
    return _envelope('ffxiv-market', 'Universalis via shared QuestLog utility cache',
        'requested registered world/data-center; at most 20 listings and 10 recent sales; not exhaustive',
        '/ffxiv/tools/market-board/', scope=args['world'], item_id=args['item_id'],
        world_id=data.get('worldID'), data_center=data.get('dcName'),
        cache_fetched_at=utc(value.get('observed_at')), stale=bool(value.get('stale')),
        status='stale' if value.get('stale') else 'partial',
        provider_uploaded_at=utc(data.get('lastUploadTime'), milliseconds=True),
        results={'listings': [project(r) for r in data.get('listings', [])[:20]],
            'recent_sales': [project(r, True) for r in data.get('recentHistory', [])[:10]]},
        omissions=['retainer/seller/buyer identity', 'exhaustive order book', 'item patch',
            'missing totals are null, never calculated as provider evidence'], minimum_poll_seconds=60)


def _housing(db, args, now):
    # Deliberately not api_ffxiv_housing_worlds/plots: browser helpers may sync.
    row = db.execute(text('SELECT payload_json,cached_at FROM web_ffxiv_housing_cache WHERE world_id=:world'),
        {'world': args['world_id']}).mappings().first()
    base = _envelope('ffxiv-housing', 'PaissaDB shaped QuestLog housing cache',
        'cached open plots only; no all-market completeness', '/ffxiv/tools/housing/', world_id=args['world_id'])
    if row is None:
        return {**base, 'status': 'never_synced', 'stale': True, 'results': None,
            'cache_age_seconds': None, 'unknown_reason': 'no_cached_world_row'}
    if len(row['payload_json'].encode()) > 2*1024*1024:
        raise Denied('source_record_too_large', 413)
    data = json.loads(row['payload_json'])
    cached = row['cached_at']
    valid_time = type(cached) in (int, float) and 0 < cached <= now
    age = now-cached if valid_time else None
    stale = age is None or age > 3600
    plots = []
    for district in data.get('districts', []):
        for p in district.get('plots', []):
            plots.append({**{key: p.get(key) for key in ('ward', 'plot', 'size', 'size_label', 'price',
                'lotto_phase', 'lotto_entries', 'purchase_system')},
                'district_id': district.get('id'), 'subdivision': None,
                'source_observed_at': None, 'provider_first_seen_at': utc(p.get('first_seen')),
                'updated_at': utc(p.get('last_updated')),
                'lottery_phase_until': utc(p.get('lotto_phase_until')),
                'availability': 'reported_open_at_sync_not_current_confirmation'})
    return {**base, 'status': 'stale' if stale else 'partial', 'stale': stale,
        'cache_synced_at': utc(cached), 'provider_sync_at': None,
        'cache_age_seconds': age, 'world_name': data.get('world_name'),
        **_page(plots, args), 'omissions': ['provider_sync_at distinct from local cache time',
            'subdivision', 'closed plots', 'raw provider fields defaulted by native cache shaper']}


def _hunts(db, args):
    from app.ffxiv.views_ffxiv_marketboard import ALL_WORLDS
    if 'world' in args and args['world'] not in ALL_WORLDS:
        raise Denied('invalid_world')
    page = args.get('page', 1)
    sql = 'SELECT id,hunt_key,world,dc,event_type,reported_at,notes FROM web_ffxiv_hunt_reports'
    if 'world' in args:
        sql += ' WHERE world=:world'
    rows = db.execute(text(sql+' ORDER BY reported_at DESC,id DESC LIMIT 26 OFFSET :offset'),
        {'world': args.get('world'), 'offset': (page-1)*25}).mappings().all()
    types = {'sight': 'sighting', 'pull': 'in_combat_report', 'kill': 'kill_report'}
    results = [{'report_id': r['id'], 'hunt_key': r['hunt_key'], 'world': r['world'],
        'data_center': r['dc'], 'instance': None, 'territory': None, 'occurrence_id': None,
        'event_type': types.get(r['event_type'], 'unknown'), 'source_event_type': r['event_type'],
        'source': 'QuestLog community report', 'reporter': None,
        'source_observed_at': None, 'updated_at': utc(r['reported_at']),
        'expires_at': None, 'retracted_at': None, 'notes': r['notes']}
        for r in rows[:25]]
    return _envelope('ffxiv-hunts', 'web_ffxiv_hunt_reports',
        'latest mutable report per mark/world; NOT event history or current alive state',
        '/ffxiv/tools/hunt-board/', results=results, page=page,
        next_page=page+1 if len(rows)>25 else None,
        omissions=['predictions', 'retractions (native clear deletes rows)', 'occurrence identity',
            'instance', 'verified observer time', 'reporter public projection', 'alive authority'])


def _guides(args):
    value = _utility('job-guides', {k: str(v) for k, v in args.items()})
    data = value['data']
    rows = []
    for row in data['results']:
        rows.append({**{k: row.get(k) for k in ('id', 'job_key', 'title', 'summary', 'tags', 'patch_version')},
            'updated_at': utc(row.get('updated_at')), 'spoiler': 'unknown',
            'boss_strategy_url': None, 'canonical_url': row['database_url']})
    return _envelope('ffxiv-guides', value['source'],
        'published, unhidden job guide summaries by active authors only', '/ffxiv/tools/job-guides/',
        results=rows, page=data['page'], next_page=data['next_page'],
        omissions=['structured spoiler metadata', 'canonical stored boss-strategy relation'])


def _gathering(args):
    path = DATA_ROOT / 'ffxiv_gathering_nodes.json'
    if path.stat().st_size > 4*1024*1024:
        raise Denied('source_record_too_large', 413)
    raw = path.read_bytes()
    rows = json.loads(raw)
    result = _page(rows, args)
    result['results'] = [{**{k: r.get(k) for k in ('id', 'name', 'job', 'lvl', 'limitType',
        'times', 'uptime', 'coords', 'zone', 'items', 'folklore', 'patch')},
        'time_basis': 'Eorzea hours; uptime in Eorzea minutes',
        'territory_id': None, 'item_ids': None, 'weather': None, 'folklore_tome_id': None,
        'coordinate_verification': 'installed_reference_not_independently_verified',
        'zone_resolved': not str(r.get('zone', '')).startswith('Zone ')} for r in result['results']]
    return _envelope('ffxiv-gathering', 'app/ffxiv/static/data/ffxiv_gathering_nodes.json',
        'installed timed-node reference only; placeholder zones retained as unresolved',
        '/ffxiv/tools/gathering/', **result, source_sha256=hashlib.sha256(raw).hexdigest(),
        omissions=['verified current game patch', 'weather', 'stable item/territory/tome IDs'])


def _ocean(args):
    from app.ffxiv.views_ffxiv import _build_schedule
    windows = _build_schedule(args.get('count', 8))
    return _envelope('ffxiv-ocean-fishing', 'app.ffxiv.views_ffxiv._build_schedule',
        'native schedule calculation, not observed departures or patch-verified fish conditions',
        '/ffxiv/tools/ocean-fishing/', results=[{
            'window_num': w['window_num'], 'departure_at': utc(w['departure_ts']),
            'registration_opens_at': utc(w['reg_opens_ts']),
            'route': {k: w['route'].get(k) for k in ('id', 'name', 'stops', 'times')},
        } for w in windows], omissions=['verified registration deadline', 'patch-verified bait/conditional fish'])


def _resets():
    return _envelope('ffxiv-resets', 'app/ffxiv/templates/questlog_web/ffxiv_resets.html',
        'website static schedules, not account checklist state', '/ffxiv/tools/resets/',
        results=[{'key': key, 'hour_utc': hour, 'minute_utc': 0, 'weekday_iso': day}
            for key, hour, day in [('daily', 15, None), ('grand_company', 20, None),
                ('weekly', 8, 2), ('cosmic', 9, None)]],
        account_checklist={'status': 'unsupported', 'reason': 'browser_local_storage_only'})


def _lfg(db, args):
    from app.lfg.lfg_service import list_groups
    before = None
    if 'cursor' in args:
        try:
            parts = json.loads(base64.b64decode(args['cursor']+'='*(-len(args['cursor']) % 4), altchars=b'-_', validate=True))
            if not isinstance(parts, list) or len(parts) != 2:
                raise ValueError()
            before = tuple(_integer(v, 1, 2**63-1) for v in parts)
        except (ValueError, TypeError, UnicodeError):
            raise Denied('invalid_cursor') from None
    limit = args.get('limit', 25)
    groups = list_groups(db, actor=None, game='Final Fantasy XIV', community_id=None,
        mine=False, limit=limit, before=before)
    rows = []
    for g in groups[:limit]:
        rows.append({'title': g.title, 'description': g.description, 'status': g.status,
            'game': g.game_name, 'capacity': {'current': g.current_size, 'maximum': g.group_size},
            'scheduled_at': utc(g.scheduled_time), 'updated_at': utc(g.updated_at),
            'canonical_url': ORIGIN+'/lfg/'+quote(g.share_token, safe='')+'/'})
    cursor = None
    if len(groups)>limit and rows:
        last = groups[limit-1]
        cursor = base64.urlsafe_b64encode(json.dumps([last.created_at, last.id]).encode()).decode().rstrip('=')
    return _envelope('ffxiv-lfg', 'app.lfg.lfg_service.list_groups',
        'canonical public statuses + network discovery only; exact native game-name filter',
        '/lfg/', results=rows, next_cursor=cursor,
        omissions=['private/community-only groups', 'member identities', 'voice links', 'game-name aliases'])


def _quest_catalog(operation, arguments):
    from app.ffxiv import quest_directory
    from app.ffxiv.item_catalog import CatalogUnavailable

    def linked(row):
        return {**row, 'url': f"{ORIGIN}/ffxiv/quests/{row['id']}/"}

    try:
        if operation == 'ffxiv-quest-search':
            listing = quest_directory.browse(**arguments)
            source = listing['source']
            data = {name: listing[name] for name in ('page', 'pages', 'total', 'catalog_count')}
            data['results'] = [linked(row) for row in listing['results']]
            data['facets'] = {name: listing[name] for name in ('zones', 'genres', 'jobs', 'duties')}
            data['facets']['categories'] = quest_directory.CATEGORIES
            path = '/ffxiv/quests/'
        else:
            source, quest = quest_directory.record(arguments['quest_id'])
            if quest is None:
                raise Denied('public_record_not_found', 404)
            data = linked(quest)
            path = f"/ffxiv/quests/{quest['id']}/"
    except CatalogUnavailable:
        raise Denied('public_source_unavailable', 503) from None
    next_page = None
    if operation == 'ffxiv-quest-search' and data['page'] < data['pages']:
        next_page = data['page'] + 1
    return _envelope(operation, 'QuestLog English quest catalog',
        'catalogued quest metadata and objectives; duty links have partial coverage',
        path, data=data, patch_identity=source.get('patch'), source_revision=source.get('source_revision'),
        catalog_schema='questlog.ffxiv-quest-catalog.v1', next_page=next_page,
        observed_live=False, personal_progress=None)


def _canonical_quest(operation, arguments):
    if operation == "ffxiv-game-search":
        result = _quest_catalog("ffxiv-quest-search", {"q": arguments["query"]})
        data = result["data"]
        data["kind"] = "quest"
        data["results"] = [
            {**row, "kind": "quest", "row_id": row["id"]}
            for row in data["results"][:arguments.get("limit", 5)]
        ]
    else:
        result = _quest_catalog("ffxiv-quest-record", {"quest_id": arguments["row_id"]})
        data = result["data"]
        fields = {"Name": data["name"], "JournalGenre": {"fields": {"Name": data["genre"]}}}
        requested = arguments.get("fields")
        if requested is not None:
            fields = {key: value for key, value in fields.items()
                      if key in requested or key == "JournalGenre" and "JournalGenre.Name" in requested}
        data.update(kind="quest", row_id=data["id"], fields=fields, requested_fields=requested)
    return {**result, "operation": operation}


def read_public(db, operation, arguments, *, now=None):
    """Internal fixed read, not an authenticated entrypoint. No private inputs."""
    validate_arguments(operation, arguments)
    now = time.time() if now is None else now
    if operation not in PUBLIC_OPERATIONS:
        raise Denied('unsupported_operation', 403)
    if operation in {'ffxiv-quest-search', 'ffxiv-quest-record'}:
        result = _quest_catalog(operation, arguments)
    elif operation in {"ffxiv-game-search", "ffxiv-game-record"} and arguments["kind"] == "quest":
        result = _canonical_quest(operation, arguments)
    elif operation in {'ffxiv-character-search','ffxiv-character','ffxiv-game-search','ffxiv-game-record'}:
        from .ffxiv_public_sources import character_search,character_profile,game_search,game_record
        if operation=='ffxiv-character-search':data=character_search(arguments['name'],arguments.get('world'))
        elif operation=='ffxiv-character':data=character_profile(arguments['lodestone_id'],arguments.get('section','profile'))
        elif operation=='ffxiv-game-search':data=game_search(arguments['kind'],arguments['query'],arguments.get('limit',5))
        else:data=game_record(arguments['kind'],arguments['row_id'],arguments.get('fields'))
        result=_envelope(operation,data['source'],data['coverage'],'/ffxiv/tools/',
            data=data,status='partial',observed_live=False,
            source_observed_at=utc(data.get('fetched_at')),
            canonical_link_scope='QuestLog tools; source IDs identify the public external record',
            public_snapshot_only=True,personal_progress=None)
    elif operation == 'ffxiv-market':
        result = _market(arguments)
    elif operation == 'ffxiv-housing':
        result = _housing(db, arguments, now)
    elif operation == 'ffxiv-hunts':
        result = _hunts(db, arguments)
    elif operation == 'ffxiv-guides':
        result = _guides(arguments)
    elif operation == 'ffxiv-gathering':
        result = _gathering(arguments)
    elif operation == 'ffxiv-ocean-fishing':
        result = _ocean(arguments)
    elif operation == 'ffxiv-resets':
        result = _resets()
    else:
        result = _lfg(db, arguments)
    return _bounded(result)


def _bounded(result):
    from .research_adapters import output
    result = output(result)
    if len(json.dumps(result, default=str, allow_nan=False).encode()) > MAX_RESULT:
        raise Denied('response_too_large_select_field', 413)
    return result


def execute(db, owner, row, operation, arguments):
    """Hook for admitted worker; broker retains v3 admission/final-delivery checks.

    owner must be broker-derived. A fabricated row is NOT authority. Release and
    selected revisions are checked again here, but token revocation must also
    be checked in the calling broker after this function returns.
    """
    from . import research_adapters as adapters
    validate_arguments(operation, arguments)
    def check():
        now = time.time()
        if row.get('game') != 'ffxiv' or row.get('owner_id') != owner:
            raise Denied('not_found', 404)
        if row.get('status') != 'active':
            raise Denied('session_not_active', 403)
        if row.get('mode') not in ('public', 'selected'):
            raise Denied('session_not_active', 403)
        if now >= row['absolute_expires_at'] or now-row['last_activity_at'] >= 900:
            raise Denied('session_expired', 403)
        adapters.user(db, owner, 'ffxiv')
        release = adapters.release(db, 'ffxiv')
        if release != json.loads(row['release_json']):
            raise Denied('release_changed', 409)
        return release
    release = check()
    if operation == 'ffxiv-selected-record':
        if row.get('mode') != 'selected':
            raise Denied('selected_resource_required', 403)
        # Existing adapter checks exact opaque handle, owner/game query and full
        # selected revision. Never add a list or numeric source selector here.
        result = adapters.execute(db, owner, row, 'selected-record', arguments)
        result.update(classification='selected_owner', cache_control='no-store',
            complete=False, collection_completeness='unknown',
            unknown_reason='stored_snapshot_or_single_row_not_collection_authority')
        kind = result['kind']
        path = {'characters': 'collection', 'clears': 'fc', 'triad_cards': 'triple-triad',
            'triad_decks': 'triple-triad', 'dd_runs': 'deep-dungeon', 'dd_bests': 'deep-dungeon',
            'field_ops': 'field-ops'}.get(kind)
        result['canonical_url'] = ORIGIN+'/ffxiv/tools/'+path+'/' if path else None
        result['canonical_link_scope'] = 'tool_page_not_private_record_link'
    else:
        result = read_public(db, operation, arguments)
    check()
    if operation == 'ffxiv-selected-record':
        # Re-read after projection as well; broker additionally checks every
        # selected resource before delivery (including unreferenced selections).
        again = adapters.execute(db, owner, row, 'selected-record', arguments)
        if again['read_revision'] != result['read_revision']:
            raise Denied('selected_revision_changed', 409)
    return _bounded({**result, 'release': release})
