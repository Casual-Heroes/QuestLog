"""Shared game-owned read/calculation adapters, independent of client credentials.

No arbitrary dispatch, browser cookies, saves, owner overrides or SQL from inputs.
Existing product calculators remain the mathematical authority.
"""
import json
import math
import re
import inspect

from django.http import HttpRequest

from .build_analysis import BuildAnalysisError
from .registry import GAME_ALIASES


MAX_BYTES = 131072
MAX_RESPONSE_BYTES = 512 * 1024
CALCULATIONS = {
    'elden_ring': ('snapshot', 'compare', 'weapon-compare', 'boss-matchup', 'boss-compare'),
    'err': ('snapshot', 'compare', 'weapon-compare', 'weapon-rankings',
            'catalyst-rankings', 'spell-compare', 'boss-matchup', 'boss-compare', 'build-audit','audit-compare'),
    'erv': ('weapon',), 'crimson_desert': ('snapshot', 'compare', 'item'),
    'mortal_shell_2': ('snapshot', 'compare', 'boss-matchup', 'boss-compare', 'weapon'),
    'nrftw': ('snapshot', 'compare'),
    'dragons_dogma_2': ('snapshot', 'compare', 'boss-matchup', 'boss-compare'),
    'remnant_2': ('snapshot', 'compare', 'boss-matchup', 'boss-compare', 'validate-loadout', 'weapon'),
    'enshrouded': ('snapshot', 'compare', 'item', 'validate-loadout'),
    'ffxiv': ('ocean-fishing',), 'helldivers_2': (),
}
INTELLIGENCE_GAMES = {
    'elden_ring': ('elden_ring', 'vanilla'), 'err': ('elden_ring', 'err'),
    'nrftw': ('nrftw', 'early_access'),
    'mortal_shell_2': ('mortal_shell_2', 'retail'),
    'crimson_desert': ('crimson_desert', 'retail'),
}
DENIED_FIELDS = frozenset({'owner_user_id', 'user_id', 'actor_id', 'owner',
    'authorization', 'token', 'api_key', 'session_token', 'share_token',
    'saved_build_id', 'build_id'})


def fail(code, status=400):
    raise BuildAnalysisError(code, code.replace('_', ' '), status=status)


def canonical_game(value):
    game = GAME_ALIASES.get(value)
    if game not in CALCULATIONS:
        fail('unsupported_game', 404)
    return game


def authorize_game(game, user):
    from app.questlog_web.hub_access import (
        effective_access_mode, hub_user_allowed, resolve_hub_access_target,
    )
    from .views import GAME_DATABASE_URLS
    target = resolve_hub_access_target(GAME_DATABASE_URLS[game])
    if target and not hub_user_allowed(user, effective_access_mode(*target)):
        fail('game_access_denied', 403)


def bounded(value, depth=0):
    if depth > 20:
        fail('input_too_deep')
    if isinstance(value, dict):
        if len(value) > 256 or any(key in DENIED_FIELDS for key in value):
            fail('unsupported_input_fields')
        for child in value.values():
            bounded(child, depth + 1)
    elif isinstance(value, list):
        if len(value) > 512:
            fail('too_many_inputs')
        for child in value:
            bounded(child, depth + 1)
    elif isinstance(value, float) and not math.isfinite(value):
        fail('invalid_number')


def portable(value, depth=0):
    """Preserve complete projected collections without summary truncation."""
    if depth > 50:
        fail('response_too_deep_select_field', 413)
    if isinstance(value, dict):
        return {str(key): portable(child, depth + 1) for key, child in value.items()}
    if isinstance(value, (tuple, list, set, frozenset)):
        values = sorted(value, key=str) if isinstance(value, (set, frozenset)) else value
        return [portable(child, depth + 1) for child in values]
    if isinstance(value, float) and not math.isfinite(value):
        fail('non_finite_source_value', 503)
    return value


def parse_body(request):
    if request.content_type != 'application/json':
        fail('unsupported_media_type', 415)
    if len(request.body) > MAX_BYTES:
        fail('request_too_large', 413)
    def pairs(items):
        if len(dict(items)) != len(items):
            fail('duplicate_field')
        return dict(items)
    try:
        value = json.loads(request.body, object_pairs_hook=pairs,
                           parse_constant=lambda _: fail('invalid_number'))
    except (ValueError, UnicodeError, RecursionError):
        fail('invalid_json')
    if not isinstance(value, dict):
        fail('object_required')
    bounded(value)
    return value


def exact(value, allowed, required=()):
    if not isinstance(value, dict) or set(value) - set(allowed) or set(required) - set(value):
        fail('unsupported_input_fields')


def integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        fail('invalid_integer')
    return value


def manifest(game, base):
    """Advertise only implemented operations, not universal optimizer parity."""
    from .views import GAME_DATABASE_URLS, _catalog_categories
    from .owned_games import SOURCES
    from .game_utilities import OPERATIONS, INPUTS
    categories = _catalog_categories(game)
    utilities=[{'operation':op,'method':'GET','url':base+'utilities/'+op+'/',
        'inputs':list(INPUTS[op]),'field_pagination':True,'minimum_poll_seconds':60}
        for op in OPERATIONS.get(game,())]
    if game in {'err','elden_ring'}:
        from .err_deep import ERR_REGULATION_DOMAINS
        from app.questlog_web.soulslike_database_release import _err_builder_regulation,_vanilla_builder_regulation
        regulation=(_err_builder_regulation if game=='err' else _vanilla_builder_regulation)()
        for descriptor in utilities:
            if descriptor['operation']=='regulation':descriptor['domains']=[domain for domain,key in ERR_REGULATION_DOMAINS.items() if key in regulation]
    return {
        'schema': 'questlog.game-capabilities.v1', 'game': game,
        'database_url': GAME_DATABASE_URLS[game],
        'domains': [{**row, 'url': base + 'domains/' + row['key'] + '/'} for row in categories],
        'catalog_status': 'available' if categories else 'unavailable',
        'catalog_coverage': 'registered_player_facing_projection',
        'search_url': base + 'search/', 'records_url': base + 'records/',
        'record_url_template': base + 'records/{record_id}/',
        'record_data_url_template': base + 'records/{record_id}/data/',
        'record_summary_may_be_truncated': True,
        'record_data_pagination': 'Use field, limit and offset for lossless native fields; no summary list/depth truncation.',
        'calculations': [{
            'operation': op, 'method': 'POST',
            'url': base + 'calculations/' + op + '/', 'persistent': False,
            'input_kind': 'snapshot_only_no_saved_resource_access',
            'contract_url':base+'calculations/'+op+'/contract/',
            'saved_build_url_template':base+'owned/builds/{id}/calculations/'+op+'/'
                if game in SOURCES['builds'] and op not in {'compare','boss-compare','audit-compare','item','weapon','ocean-fishing'} else None,
        } for op in CALCULATIONS[game]],
        'utilities':utilities,
        'intelligence': {
            'status': 'supported' if game in INTELLIGENCE_GAMES else 'unsupported',
            'operations': ['boss-walls', 'run-compare', 'trends', 'play-sessions', 'session-compare'] if game in INTELLIGENCE_GAMES else [],
            'url_template': base + 'intelligence/{operation}/' if game in INTELLIGENCE_GAMES else None,
            'owner_only': True, 'read_only': True,
        },
        'owned_resources': {kind:{'supported':game in sources,
            'url':base+'owned/'+kind+'/' if game in sources else None,
            'detail_url_template':base+'owned/'+kind+'/{id}/' if game in sources else None,
            'data_url_template':base+'owned/'+kind+'/{id}/data/' if game in sources else None,
            'read_only':True,'owner_only':True} for kind,sources in SOURCES.items()},
        'journey_progress':{'supported':game in SOURCES['journeys'],
            'sections':['bosses','items','deaths','objectives'] if game in SOURCES['journeys'] else [],
            'url_template':base+'owned/journeys/{id}/progress/{section}/' if game in SOURCES['journeys'] else None},
        'limits': {'page_size': 25, 'maximum_page_size': 50,
                   'maximum_request_bytes': MAX_BYTES, 'maximum_response_bytes': MAX_RESPONSE_BYTES,
                   'maximum_compare_sides': 4},
        'limitations': [
            'Catalog discovery is not evidence of complete game-data/calculator parity.',
            'validate-loadout validates selections only; it is not a combat calculator.',
            'Unsupported calculations remain unavailable; no ER/ERR fallback.',
            'Existing dedicated ER/ERR and CD APIs retain their deeper contracts.',
        ],
    }


def records(game, *, category='', query='', limit=25, offset=0, record_id=''):
    from .views import _catalog_page, _catalog_record
    if game in {'elden_ring', 'err'}:
        from .catalog_lookup import canonical_category
        category = canonical_category(game, category)
    if record_id:
        row = _catalog_record(game, record_id)
        if row is None:
            fail('record_not_found', 404)
        result = {'schema': 'questlog.game-record.v1', 'game': game, 'record': row}
        if game in {'elden_ring', 'err'} and row.get('category') == 'builds':
            result['record_digest'] = row['record_digest']
        return result
    rows = _catalog_page(game, query, limit + 1, offset, category=category)
    return {'schema': 'questlog.game-records.v1', 'game': game,
            'category': category, 'results': rows[:limit],
            'has_more': len(rows) > limit,
            'next_offset': offset + limit if len(rows) > limit else None}


def record_data(game, record_id, *, field='', limit=25, offset=0):
    """Lossless field pagination over fixed public catalogs, not files or SQL."""
    field_parts(field)
    from .views import (_decode_record_id, _custom_catalog_rows, _record_category,
                        _record_key, _dd2_catalog_page)
    category, key = _decode_record_id(record_id)
    if not category:
        fail('record_not_found', 404)
    if game in {'elden_ring', 'err'}:
        from .catalog_lookup import raw_record
        row = raw_record(game, category, key)
    elif game == 'dragons_dogma_2':
        candidates = _dd2_catalog_page('', 1, 0, category=category, record_key=key)
        row = candidates[0] if candidates else None
    else:
        row = next((row for row in _custom_catalog_rows(game)
                    if _record_category(row) == category and _record_key(row) == key), None)
    if row is None:
        fail('record_not_found', 404)
    if game in {'elden_ring', 'err'} and category == 'builds':
        from .public_builds import enrich_public_build
        row = enrich_public_build(game, row)
    if game == 'erv':
        from app.elden_ring_vins.release import record as vins_record
        from app.elden_ring_vins.knowledge import enrich_record
        row = {**enrich_record(vins_record(row['stable_id'])), **row}
    result = {'schema': 'questlog.game-record-data.v1', 'game': game,
              'record_id': record_id, **slice_data(row, field=field, limit=limit, offset=offset)}
    if game in {'elden_ring', 'err'} and category == 'builds':
        result['record_digest'] = row['record_digest']
    return result


FIELD_SELECTOR_PATTERN = '^(?:[A-Za-z0-9_-]+(?:\\.[A-Za-z0-9_-]+){0,15}|(?:/(?:[^/~\\u0000-\\u001f]|~[01])*){1,16})?$(?![\\s\\S])'


def field_selector_schema():
    return {'type': 'string', 'maxLength': 300, 'pattern': FIELD_SELECTOR_PATTERN,
            'description': 'One field only: a dotted path or JSON Pointer. Empty selects the root. No wildcards, JSONPath, or comma-separated projections.'}


def field_parts(field):
    if not isinstance(field,str) or len(field)>300 or any(ord(c)<32 for c in field):
        fail('invalid_field')
    if field.startswith('/'):
        parts=field[1:].split('/')
        if len(parts)>16 or any(re.search(r'~(?![01])',part) for part in parts):fail('invalid_field')
        return [part.replace('~1','/').replace('~0','~') for part in parts]
    parts = field.split('.') if field else []
    if len(parts) > 16 or any(not re.fullmatch(r'[A-Za-z0-9_-]+', part) for part in parts):
        fail('invalid_field')
    return parts


def slice_data(value, *, field='', limit=25, offset=0):
    for part in field_parts(field):
        if isinstance(value, dict) and (part in value or (re.fullmatch(r'0|[1-9][0-9]{0,18}',part) and int(part) in value)):
            value = value[part if part in value else int(part)]
        elif isinstance(value, (list, tuple)) and re.fullmatch(r'0|[1-9][0-9]{0,8}', part) and int(part) < len(value):
            value = value[int(part)]
        else:
            fail('field_not_found', 404)
    if isinstance(value, dict):
        keys = sorted(value,key=str)
        data, count, shape = {k: value[k] for k in keys[offset:offset + limit]}, len(keys), 'object'
    elif isinstance(value, (list, tuple,set,frozenset)):
        if isinstance(value,(set,frozenset)):value=sorted(value,key=str)
        data, count, shape = value[offset:offset + limit], len(value), 'array'
    else:
        data, count, shape = value, 1, 'scalar'
    return {'field': field, 'shape': shape, 'total': count,
            'data': data, 'next_offset': offset + limit if shape != 'scalar' and offset + limit < count else None,
            'truncated': False}


def _public_calculator(game, snapshot, options):
    """Fixed internal public calculator functions; no URL-selected dispatch.

    Their public snapshot modes never select a saved resource. Private selectors
    are rejected before dispatch. Use identical validation/math as website.
    """
    if game == 'nrftw':
        from app.no_rest_for_the_wicked.views import api_nrftw_builder_calculate
        function, payload = api_nrftw_builder_calculate, dict(snapshot)
        if options:
            exact(options, {'target'})
            exact(options.get('target', {}), {'armor'})
            payload['target'] = options.get('target', {})
    else:
        from app.dragons_dogma_2.views import api_dd2_build_stats
        function, payload = api_dd2_build_stats, {'state': snapshot}
        exact(options, set())
    request = _snapshot_request(payload)
    # Ingress applies its own authenticated rate/auth/consent checks. Invoke
    # only these fixed snapshot-only public handlers, not their browser/IP
    # middleware (which would collapse every user into one internal IP).
    response = inspect.unwrap(function)(request)
    if response.status_code >= 400:
        message = 'Calculation input was rejected.'
        if response.status_code == 400:
            details = json.loads(response.content)
            if isinstance(details.get('error'), str):
                message = details['error'][:300]
        raise BuildAnalysisError('calculation_rejected', message, status=response.status_code)
    return json.loads(response.content)


def _snapshot_request(payload):
    # Fixed in-process snapshot calculator invocation, never a forwarded user
    # request. No auth/cookies/private selectors reach the public calculators.
    request = HttpRequest()
    request.method = 'POST'
    request.content_type = 'application/json'
    request._body = json.dumps(payload, allow_nan=False).encode()
    return request


def calculate(game, operation, payload, owner_id):
    if operation not in CALCULATIONS[game]:
        fail('unsupported_calculation', 422)
    if 'projection' in payload:
        projection=payload['projection']
        exact(projection,{'field','limit','offset'})
        limit=integer(projection.get('limit',25),1,50)
        offset=integer(projection.get('offset',0),0,1000000)
        field=projection.get('field','')
        field_parts(field)
        result=calculate(game,operation,{k:v for k,v in payload.items() if k!='projection'},owner_id)
        from .build_analysis import canonical_digest
        return {'schema':'questlog.game-calculation-data.v1','game':game,'operation':operation,
            'calculation_digest':canonical_digest(portable(result)),
            'persistent':False,**slice_data(result,field=field,limit=limit,offset=offset)}
    if operation in {'compare','boss-compare','audit-compare'}:
        exact(payload, {'snapshots', 'options'}, {'snapshots'})
        sides = payload['snapshots']
        if not isinstance(sides, list) or not 2 <= len(sides) <= (2 if operation=='audit-compare' else 4):
            fail('invalid_compare_sides')
        target={'compare':'snapshot','boss-compare':'boss-matchup','audit-compare':'build-audit'}[operation]
        results = [calculate(game, target, {'snapshot': side,
                    'options': payload.get('options', {})}, owner_id) for side in sides]
        return {'schema': 'questlog.game-calculation-compare.v1', 'game': game,
                'operation':operation,'results': results, 'universal_winner': None,
                'comparison_policy': 'Compare the returned native metrics and assumptions, not cross-game scores.'}
    exact(payload, {'snapshot', 'options'}, {'snapshot'})
    snapshot, options = payload['snapshot'], payload.get('options', {})
    if not isinstance(snapshot, dict) or not isinstance(options, dict):
        fail('object_required')
    bounded(payload)
    if game in {'elden_ring', 'err'}:
        from .views import _analyze_snapshot, _validated_analysis_snapshot
        if operation == 'snapshot':
            exact(options, set())
            result = _analyze_snapshot(owner_id, game, _validated_analysis_snapshot(snapshot))
        else:
            from .game_deep import calculate as deep_calculate
            result = deep_calculate(game,operation,snapshot,options,owner_id)
    elif game == 'crimson_desert':
        from .crimson_desert import analyze_crimson_desert_build, analyze_crimson_desert_item
        exact(options, set())
        if operation == 'item':
            exact(snapshot, {'item_id', 'name', 'enhancement_level'})
            result = analyze_crimson_desert_item(**snapshot)
        else:
            result = analyze_crimson_desert_build(snapshot)
    elif game == 'erv':
        from app.elden_ring_vins.calculator import analyze_weapon,validate_fixtures
        exact(snapshot, {'weapon_id', 'upgrade_level', 'stats','affinity'}, {'weapon_id'})
        exact(options, set())
        try:validate_fixtures()
        except (ValueError,OSError,KeyError):fail('vins_fixture_validation_failed',503)
        result = analyze_weapon(snapshot['weapon_id'], snapshot.get('upgrade_level', 0), snapshot.get('stats', {}),snapshot.get('affinity','Standard'))
    elif game == 'mortal_shell_2':
        from app.mortal_shell_2.mortal_shell_2_builds import normalize_snapshot, present_snapshot
        from app.mortal_shell_2.mortal_shell_2_matchup import build_matchup_context, build_weapon_combat_context
        from app.mortal_shell_2.mortal_shell_2_releases import active_release, mortal_shell_2_boss_registry
        release = active_release()
        if not release:
            fail('release_unavailable', 503)
        exact(options, {'boss_key', 'ng_plus'})
        if operation == 'weapon':
            from app.mortal_shell_2.mortal_shell_2_reference import build_reference_data
            exact(snapshot, {'weapon_id', 'level'}, {'weapon_id'})
            weapon = next((row for row in build_reference_data(release)['weapons']
                           if row['source_id'] == snapshot['weapon_id']), None)
            if not weapon:
                fail('weapon_not_found', 404)
            result = build_weapon_combat_context(weapon, release, integer(snapshot.get('level', 20), 0, 20))
        elif operation == 'boss-matchup':
            boss = next((row for row in mortal_shell_2_boss_registry()
                         if str(row.get('key')) == options.get('boss_key')), None)
            if not boss:
                fail('boss_not_found', 404)
            result = build_matchup_context(boss, normalize_snapshot(snapshot, release), release,
                                          integer(options.get('ng_plus', 0), 0, 100))
            result.pop('manual_weapons', None)
            result.pop('manual_shells', None)
        else:
            result = present_snapshot(normalize_snapshot(snapshot, release), release)
            selected_pickups = {str(snapshot.get(key) or '') for key in (
                'active_permanent_pickup_id', 'passive_permanent_pickup_id')}
            result['permanent_pickups'] = [row for row in result.get('permanent_pickups', [])
                if row.get('owned_count') or row.get('found_count') or str(row.get('item_id')) in selected_pickups]
            result['permanent_pickup_projection'] = 'owned_found_or_equipped; full catalog is in permanent_pickups domain'
    elif game in {'nrftw', 'dragons_dogma_2'}:
        if operation == 'boss-matchup':
            from app.dragons_dogma_2.views import api_dd2_matchup
            exact(options, {'enemy_id', 'combat_mode', 'variant_id', 'lane',
                            'action_rate', 'damage_rate', 'damage_rate_action'}, {'enemy_id'})
            request = _snapshot_request({
                **options, 'input_mode': 'build_state', 'state': snapshot,
            })
            response = inspect.unwrap(api_dd2_matchup)(request)
            if response.status_code >= 400:
                message = 'Matchup input was rejected.'
                if response.status_code == 400:
                    details = json.loads(response.content)
                    if isinstance(details.get('error'), str):message = details['error'][:300]
                raise BuildAnalysisError('calculation_rejected', message, status=response.status_code)
            result = json.loads(response.content)
        else:
            result = _public_calculator(game, snapshot, options)
    elif game == 'remnant_2':
        from app.remnant_2.catalog import validate_build_state, find_by_source_id
        if operation in {'snapshot','boss-matchup'}:
            from app.remnant_2.calculator import analyze
            result = analyze(snapshot, options, matchup=operation == 'boss-matchup')
        elif operation == 'weapon':
            exact(options,set())
            exact(snapshot, {'weapon_id', 'level'}, {'weapon_id'})
            item = find_by_source_id('weapons', snapshot['weapon_id'])
            if not item:
                fail('weapon_not_found', 404)
            level = integer(snapshot.get('level', 0), 0, int(item.get('max_upgrade_level') or 0))
            selected = next((row for row in (item.get('upgrade_model') or {}).get('levels', [])
                             if row.get('level') == level), None)
            result = {'name': item['name'], 'source_id': item['source_id'], 'level': level,
                      'upgrade': selected, 'display_stats': item.get('display_stats'),
                      'conditional_effects': item.get('special_effect_inputs'),
                      'full_build_bonuses_applied': False}
        else:
            exact(options,set())
            result = {'state': validate_build_state(snapshot), 'combat_totals_calculated': False}
    elif game == 'enshrouded':
        from app.enshrouded.builds import normalize_build_state
        from app.enshrouded.catalog import catalog, select_weapon_roll, select_equipment_roll, MAX_EQUIPMENT_LEVEL, WEAPON_RARITY_UPGRADES
        exact(options, set())
        items = {row['stable_id']: row for row in catalog()['items'] if row.get('is_player_facing')}
        def roll(selection):
            exact(selection, {'item_id', 'level', 'rarity', 'upgrade'}, {'item_id'})
            item = items.get(selection['item_id'])
            if item is None:
                fail('item_not_found', 404)
            if 'level' in selection:
                integer(selection['level'], 1, MAX_EQUIPMENT_LEVEL)
            if 'upgrade' in selection:
                integer(selection['upgrade'], 0, max(WEAPON_RARITY_UPGRADES.values()))
            selector = select_weapon_roll if item.get('weapon_profile') else select_equipment_roll
            return {'id': item['stable_id'], 'name': item.get('label') or item.get('name'),
                    'roll': selector(item, **{k: v for k, v in selection.items() if k != 'item_id'}),
                    'conditional_bonuses_applied': False}
        if operation == 'item':
            result = roll(snapshot)
        else:
            from app.enshrouded.builder import builder_catalog, MAX_SKILL_POINTS
            state = normalize_build_state(snapshot)
            equipment = {slot: roll({'item_id': identity, **state['slot_options'].get(slot, {})})
                         for slot, identity in state['slots'].items() if identity}
            nodes={row['id']:row for row in builder_catalog()['skill_nodes']}
            selected=[]
            points={'warrior':0,'ranger':0,'mage':0,'neutral':0}
            for identity,rank in state['skills'].items():
                node=nodes[identity]
                cost=max(0,int(node.get('cost') or 0))*rank
                branch=str(node.get('tree') or 'neutral').lower()
                points[branch]=points.get(branch,0)+cost
                selected.append({'node':node,'rank':rank,'points':cost})
            result = {'state': state, 'equipment': equipment,
                      'skills':selected,'skill_points':{'used':sum(points.values()),
                          'maximum':MAX_SKILL_POINTS,'by_branch':points},
                      'combat_totals_calculated': False,
                      'limitations': ['Roll/base damage and enhancement paths only; combined conditional effects are not simulated.']}
    elif game == 'ffxiv':
        from app.ffxiv.views_ffxiv import _build_schedule
        exact(snapshot, {'count'})
        exact(options, set())
        result = {'windows': _build_schedule(integer(snapshot.get('count', 8), 1, 20)),
                  'source': 'QuestLog ocean-fishing schedule engine'}
    else:
        fail('unsupported_calculation', 422)
    return {'schema': 'questlog.game-calculation.v1', 'game': game,
            'operation': operation, 'persistent': False, 'result': result}
