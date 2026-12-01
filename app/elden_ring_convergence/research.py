"""Release-bound Convergence catalog used by Corvus and Alfador research."""
import json
from functools import lru_cache
from urllib.parse import urlencode

from app.alfador_ai.protocol import Denied
from app.corvus_gateway import game_services as native
from app.questlog_web.hub_access import (
    effective_access_mode, hub_user_allowed, resolve_hub_access_target,
)

from . import catalog, views as game

GAME_KEY = game.GAME_KEY
SITE = 'https://questlog.casual-heroes.com'
CATEGORIES = catalog.PUBLIC_CATEGORIES | {'map', 'locations', 'interior_placements'}
ITEM_CATEGORIES = frozenset({'weapons', 'armor', 'talismans', 'spells', 'goods', 'ashes'})
OPERATIONS = ('search', 'record', 'record-data', 'contract', 'calculate')
CALCULATIONS = ('snapshot', 'equipment-compare')
CATEGORY_PATHS = {'interior_placements': 'locations'}
ALIASES = {'weapons': ('shield', 'shields', 'weapon'),
           'goods': ('items', 'item'), 'ashes': ('skills', 'ashes of war'),
           'locations': ('interiors', 'interior maps', 'dungeons'),
           'map': ('world map', 'world markers'),
           'interior_placements': ('interior markers', 'interior pickups'),
           'classes': ('starting classes', 'starting equipment')}


def authorize(user, path):
    target = resolve_hub_access_target(path)
    if not target or not hub_user_allowed(user, effective_access_mode(*target)):
        raise Denied('game_access_denied', 403)


def category_path(category):
    return catalog.path_for(CATEGORY_PATHS.get(category, category))


def category_allowed(user, category):
    try:
        authorize(user, category_path(category))
    except Denied:
        return False
    return True


def record_key(row):
    return str(row.get('key', row.get('id')))


def record_id(category, key):
    from app.corvus_gateway.views import _encode_record_id
    return _encode_record_id(category, key)


def canonical_category(value):
    if not isinstance(value, str):
        raise Denied('invalid_record_category')
    value = value.strip().casefold()
    for category, aliases in ALIASES.items():
        if value in aliases:
            return category
    if value and value not in CATEGORIES:
        raise Denied('invalid_record_category')
    return value


@lru_cache(maxsize=len(CATEGORIES))
def rows(category):
    world = game.world_data()
    if category == 'map':
        return {row['id']: {
            'key': row['id'], 'name': row['label'], 'detail_url': game.focus_url(row),
            'layer': row['layer'], 'kind': row['kind'],
            'terms': tuple(term for item in loot for term in
                           (item['name'], *item.get('spells_learned', ()))),
            'source': (row, loot, kinds),
        } for row, loot, kinds in game.atlas_rows()}
    if category == 'locations':
        return {key: {'key': key, 'name': catalog.interior_name(key),
                      'detail_url': category_path(category) + '?' + urlencode({'map': key}),
                      'placement_count': len(placements)}
                for key, placements in world['interior_placements'].items()}
    if category == 'interior_placements':
        return {f'{map_id}:{index}': {
            'key': f'{map_id}:{index}', 'name': row['name'], 'map_id': map_id,
            'kind': row['kind'], 'detail_url': game.interior_placement_url(map_id, index),
            'terms': (catalog.interior_name(map_id), *(item['name'] for item in game.pickup_items(row))),
            'source': row,
        } for map_id, placements in world['interior_placements'].items()
            for index, row in enumerate(placements, 1)}
    result = {record_key(row): row for row in catalog.catalog_rows(category)}
    if category == 'weapons':
        # Weapon affinity variants are detail pages of a family on the website.
        for key, (name, raw) in catalog.named_records('weapons').items():
            if key not in result:
                result[key] = catalog.listing_row('weapons', int(key), name, raw)
    return result


def public_record(category, row):
    path = row['detail_url']
    return {
        'record_id': record_id(category, record_key(row)), 'game': GAME_KEY,
        'category': category, 'name': row['name'], 'canonical_url': SITE + path,
        'url': path, 'version': game.CONVERGENCE_VERSION,
        'summary': (row.get('location_summary') or row.get('description') or '')[:240],
    }


@lru_cache(maxsize=1)
def _boss_rewards():
    encounters = {}
    for key, boss in game.world_data()['bosses'].items():
        for map_id in {boss['map_id'], boss.get('placement_map')} - {None}:
            encounters.setdefault((map_id, boss['actor']), set()).add(key)
    result = {}
    for (category, identifier), rewards in catalog.event_rewards().items():
        for reward in rewards:
            matches = encounters.get((reward.get('map_id'), reward.get('actor')), ())
            # Multiple phases or repeated names cannot establish an exact join.
            if len(matches) == 1:
                key, = matches
                match = catalog.named_records(category).get(str(identifier))
                if match:
                    result.setdefault(key, []).append({
                        **reward, 'category': category, 'item_id': identifier,
                        'name': match[0], 'url': catalog.detail_url(category, identifier),
                    })
    return result


def weapon_progression(identifier):
    """Expose the same upgrade and scaling calculation as the weapon page."""
    from app.questlog_web.soulslike_database_release import _variant_scaling_at_level

    regulation = game.calculation_data()
    profile = regulation['weapons'].get(identifier)
    if profile is None:
        return None
    required = {name: max(1, profile['requirements'].get(short, 0))
                for short, name in catalog.REQUIREMENT_SHORT.items()}
    profiles = []
    for level in dict.fromkeys((0, profile['max_upgrade'])):
        scaling = _variant_scaling_at_level(regulation, profile, 'convergence', level)
        sheet = game.weapon_sheet(regulation, profile, required, level)
        profiles.append({
            'upgrade': scaling['upgrade_level'],
            'scaling_grades': scaling['grades'],
            'scaling_coefficients': scaling['values'],
            'attack_before_attribute_scaling': {
                label: round(contribution['upgraded_base'], 6)
                for index, label in enumerate(game.DAMAGE_TYPES)
                if (contribution := sheet['attribute_damage_contributions'].get(str(index)))
            },
            'status_buildup': sheet['status_buildup'],
        })
    return {
        'source': 'Convergence regulation and QuestLog weapon calculator',
        'upgrade_limit': profile['max_upgrade'],
        'levels': profiles,
    }


def record_fields(category, row):
    key = record_key(row)
    world = game.world_data()
    if category == 'map':
        marker, loot, kinds = row['source']
        return {'marker': game.present_marker(marker, loot, kinds), 'loot': loot,
                'coordinate_space': 'world_atlas_pixels'}
    if category == 'interior_placements':
        source = row['source']
        return {'map_id': row['map_id'], 'map_name': catalog.interior_name(row['map_id']),
                'placement': source, 'loot': game.pickup_items(source),
                'coordinate_space': 'interior_local_xyz'}
    if category == 'locations':
        return {**row, 'placements': [
            public_record('interior_placements', rows('interior_placements')[f'{key}:{index}'])
            for index in range(1, row['placement_count'] + 1)]}
    if category == 'classes':
        entry = world['classes'][key]
        return {**row, **entry, 'starting_equipment': [
            {'slot': slot, 'label': label, **game.item_display(kind, entry['loadout'][slot])}
            for slot, (label, kind) in game.EQUIPMENT_SLOTS.items() if slot in entry['loadout']],
            'supplies': [{**game.item_display('goods', item['id']), 'quantity': item['quantity']}
                         for item in entry['items']],
            'event_grants': [game.item_display('goods', identity) for identity in entry['event_items']]}
    if category == 'bosses':
        boss = world['bosses'][key]
        rewards = _boss_rewards().get(key, [])
        return {**row, 'encounter': boss, 'cycle_estimates': boss.get('scaling', {}),
                'world_marker': catalog.boss_markers().get(key),
                'interior_placements': game.interior_links().get(('boss', key), ()),
                'item_rewards': rewards,
                'reward_evidence': 'partial' if rewards else 'unavailable'}
    if category == 'shops':
        source, item_id, _ = catalog.public_shops()[row['id']]
        details = catalog.shop_conditions(row['id'])
        return {**row, 'listing': details, 'item_url': catalog.detail_url(source, item_id),
                'item_id': item_id, 'item_category': source,
                'unlock': catalog.shop_unlock(details)}
    source = catalog.source_category(category)
    identifier = row['id']
    _, _, labels = (game.CATEGORIES | game.EXTRA_CATEGORIES)[source]
    _, raw = catalog.named_records(source)[key]
    cards = catalog.acquisition_cards(source, identifier)
    data = {**row, 'base_attributes': dict(zip(labels, raw[1:], strict=True)), 'acquisition': cards}
    if category == 'weapons':
        data.update(attack_progression=weapon_progression(key),
                    guard=catalog.presentation()['weapons'].get(key, {}).get('guard'),
                    native_skill=catalog.weapon_skills().get(key),
                    affinity_variants=[{'id': value, 'name': name,
                                        'record_id': record_id(category, str(value))}
                                       for value, name in game.weapon_affinities(identifier)
                                       if str(value) in rows('weapons')])
    if category == 'spells':
        data.update(catalog.spell_context(row, identifier, cards)['spell'])
    if category == 'goods':
        data.update(spirit_upgrades=world.get('spirit_upgrades', {}).get(key),
                    spell_rune_awards=world.get('spell_rune_awards', {}).get(key),
                    class_equipment_note=world.get('class_equipment_notes', {}).get(key))
    return data


def page(user, category, query, limit, offset, *, map_id='', layer=''):
    category = canonical_category(category)
    if category:
        authorize(user, category_path(category))
    if (map_id and category != 'interior_placements') or (layer and category != 'map'):
        raise Denied('invalid_catalog_filter')
    if map_id and map_id not in rows('locations'):
        raise Denied('invalid_catalog_filter')
    if layer and layer not in {'lands_between', 'shadow_realm', 'underground'}:
        raise Denied('invalid_catalog_filter')
    query = query.strip().casefold()
    categories = (category,) if category else sorted(kind for kind in CATEGORIES
                                                     if category_allowed(user, kind))
    matches = []
    for kind in categories:
        for key, row in rows(kind).items():
            if (map_id and row.get('map_id') != map_id) or (layer and row.get('layer') != layer):
                continue
            name = row['name'].casefold()
            if query and query not in name and not any(query in term.casefold() for term in row.get('terms', ())):
                continue
            matches.append((name != query, name, kind, key))
    matches.sort()
    has_more = len(matches) > offset + limit
    return {'schema': 'questlog.game-records.v1', 'game': GAME_KEY, 'category': category,
            'results': [public_record(kind, rows(kind)[key])
                        for _, _, kind, key in matches[offset:offset + limit]],
            'has_more': has_more, 'next_offset': offset + limit if has_more else None}


def manifest(user, base):
    authorize(user, category_path('overview'))
    categories = [{'key': key, 'label': ('Interior placements' if key == 'interior_placements'
                                         else catalog.SECTIONS[key][0]),
                   'aliases': list(ALIASES.get(key, ())), 'count': len(rows(key)),
                   'url': base + 'domains/' + key + '/'}
                  for key in sorted(CATEGORIES) if category_allowed(user, key)]
    calculations = [{'operation': key, 'method': 'POST', 'persistent': False,
                     'url': base + 'calculations/' + key + '/',
                     'contract_url': base + 'calculations/' + key + '/contract/'}
                    for key in CALCULATIONS if category_allowed(user, 'builder' if key == 'snapshot' else 'compare')]
    return {'schema': 'questlog.game-capabilities.v1', 'game': GAME_KEY,
            'version': game.CONVERGENCE_VERSION, 'database_url': SITE + category_path('overview'),
            'source_digests': {**game.DOWNLOADS, 'presentation': catalog.SRC_SHA256,
                               'quality': catalog.QUALITY_SHA256, 'weapon_skills': catalog.WEAPON_SKILL_SHA256},
            'domains': categories, 'search_url': base + 'search/', 'records_url': base + 'records/',
            'record_url_template': base + 'records/{record_id}/',
            'record_data_url_template': base + 'records/{record_id}/data/',
            'calculations': calculations, 'limits': {'maximum_page_size': 25}}


# These fields cover an item introduction. Full record-data remains available
# for calculations, raw effects, selectors and records too large for an overview.
ITEM_OVERVIEW_FIELDS = frozenset({
    'name', 'description', 'type', 'requirements', 'weight', 'native_skill',
    'base_attributes', 'attack_progression', 'acquisition', 'guard', 'effect',
    'effects', 'item_effects', 'spell_rune_awards', 'class_equipment_note',
})
ITEM_OVERVIEW_BYTES = 24 * 1024


def item_overview(data):
    fields = {key: data[key] for key in sorted(ITEM_OVERVIEW_FIELDS & data.keys())}
    overview = {'schema': 'questlog.item-overview.v1', 'fields': fields}
    body = json.dumps(native.portable(overview), allow_nan=False, separators=(',', ':')).encode()
    return overview if len(body) <= ITEM_OVERVIEW_BYTES else None


def execute(user, operation, arguments):
    from app.corvus_gateway.views import _decode_record_id

    authorize(user, category_path('overview'))
    if operation not in OPERATIONS:
        raise Denied('unsupported_operation', 403)
    native.bounded(arguments)
    if operation in {'contract', 'calculate'}:
        from .research_calculations import execute_calculation
        return execute_calculation(user, operation, arguments)
    if operation == 'search':
        native.exact(arguments, {'query', 'category', 'limit', 'offset'}, {'query'})
        query = arguments['query']
        if not isinstance(query, str) or not 2 <= len(query.strip()) <= 100:
            raise Denied('invalid_query')
        return page(user, arguments.get('category', ''), query,
                    native.integer(arguments.get('limit', 25), 1, 25),
                    native.integer(arguments.get('offset', 0), 0, 1000000))

    data_only = operation == 'record-data'
    allowed = {'record_id', 'field', 'limit', 'offset'} if data_only else {'record_id'}
    native.exact(arguments, allowed, {'record_id'})
    identity = arguments['record_id']
    if not isinstance(identity, str) or len(identity) > 191:
        raise Denied('invalid_request')
    category, key = _decode_record_id(identity)
    if category not in CATEGORIES or record_id(category, key) != identity:
        raise Denied('record_not_found', 404)
    authorize(user, category_path(category))
    row = rows(category).get(key)
    if not row:
        raise Denied('record_not_found', 404)
    summary = public_record(category, row)
    data = {**record_fields(category, row), **summary}
    if not data_only:
        if category in ITEM_CATEGORIES:
            summary['database_url'] = SITE + category_path('overview')
            summary['browser_action'] = {
                'action': 'open_default_browser',
                'url': summary['canonical_url'],
                'allowed_host': 'questlog.casual-heroes.com',
                'requires_user_action': True,
            }
        result = {'schema': 'questlog.game-record.v1', 'game': GAME_KEY,
                  'record': {**summary, 'fields': sorted(data)}}
        if category in ITEM_CATEGORIES:
            overview = item_overview(data)
            if overview is not None:
                result['overview'] = overview
        return result
    return {'schema': 'questlog.game-record-data.v1', 'game': GAME_KEY, 'record_id': identity,
            **native.slice_data(data, field=arguments.get('field', ''),
                               limit=native.integer(arguments.get('limit', 25), 1, 25),
                               offset=native.integer(arguments.get('offset', 0), 0, 1000000))}
