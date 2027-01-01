"""Convergence hub and regulation-backed reference."""
from collections import Counter, defaultdict
from functools import lru_cache
import gzip
import hashlib
import json
import math
import re
import secrets
import time
from pathlib import Path

from django.core.paginator import Paginator
from django import forms
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django_ratelimit.decorators import ratelimit
from sqlalchemy import column, select, table, text, update
from sqlalchemy.exc import IntegrityError
from urllib.parse import urlencode

from .links import route
from app.db import get_db_session
from app.questlog_web.helpers import add_web_user_context, require_verified, web_login_required
from app.questlog_web.soulslike_games import get_soulslike_game

DATA = Path(__file__).with_name('data')
REFERENCE_SHA256 = 'fad8742a1eea8b6e845a3c38d85ae5439c65efc485f81c0c55ac85c6952ca1ba'
CALCULATIONS_SHA256 = 'd29de8331aa2458202decc6cb8f1fcafb6b3463b2c8437a0e8f49b8c64971a72'
WORLD_SHA256 = '34800560b84d0bda2afad0a3cfa8dbf2b1223908f7fc4d28291df013b3bc4da6'
# Older 3.0.4.1 checklist keys remain valid in each additive world dataset.
JOURNEY_WORLD_HASHES = (
    WORLD_SHA256,
    'fe38c30b79908d580499c3d3f66814c525cd7ab57d5a211e2ed7cfee8554147a',
    '9bc138c906d710287a07980a150607a896c0a91e4e0634478ae84af1dcb71569',
    'a324df46a55139f417a767e07f6f33cabdf2163568618f11da58ca95a7211658',
    '063e0808cb2c3c8c75451b50656e42d6a3d548d83259752779d0e4f35fd9c6dd',
    '201c3f5feb6e2f24f437f449be2d9f8c2dbc48c8209a7ce1f86e20dd3627b42b',
    '476e9eb0047e253f8769d658ce71ae87d8ed5d88ec51be3e45ba3e69f52979c5',
    'd6ff722053c6066e0e93c6012d8bd76061addc4098f24b02b8323e6159cb64dd',
    '34d384a5accc03d4e2d3f160e69ce62e2f1eba1ac3570ac56e18505309ef6def',
    '1b0cc0b965b838c5391fe2b1c59459ac025c153bd5b9825d3108976364abd8a0',
    '3d0958d9d82d31cbe77b8db83e5c94c7728a25ac74761e39df7774084ed47d0a',
    '5150f4338575d54776d3c5d2220db62859b75a2e0517a1066dd91e83b8c8af54',
    '84d4353aa0454cc2d04c37ac7af6f2d3a23ee3baa5d9afe84c7e20b688c85c4b',
    '4129c8a9bc30dea7c5ce0b9968e6cf9e3a160c4eaf6a62736327ce08276396b6',
    '17b57ff7e5e94cad2642f45193d6329670ce63e6c58d2f9bca07b430a5c0ff09',
    '0eb8e8bc4ecd44e1c8cc96738a4930e1864a4638e32b54016d1360668c840fc1',
)
COMBAT_SHA256 = 'd3b6300aef2d0e3c385d23ded211ea68fcab8f003b7bee0209f65beb23a41928'
CONVERGENCE_VERSION = '3.0.4.1'
GAME_KEY = 'elden_ring_convergence'
BUILD_RELEASE = f'{CONVERGENCE_VERSION}:{CALCULATIONS_SHA256}'
BUILD_TABLE = table('sl_builds_v2', *(column(key) for key in (
    'id', 'user_id', 'game_key', 'name', 'share_token', 'archived_at',
    'schema_version', 'catalog_release_id', 'payload_json', 'is_public', 'updated_at',
)))
JOURNEY_TABLE = table('sl_collection_sessions', *(column(key) for key in (
    'id', 'session_token', 'user_id', 'game', 'build_name', 'started_at', 'ended_at', 'is_archived',
    'is_paused', 'session_paused_at', 'timing_mode', 'is_public',
)))
MOD_URL = 'https://www.nexusmods.com/eldenring/mods/3419'
WIKI_URL = 'https://wiki.convergencemod.com/wiki/Main_Page'
COMMUNITY_MAPS = (
    ('Lands Between community map', 'https://map.quack.boo/map?config=6875d1d4d121c033818081ab'),
    ('Realm of Shadow community map', 'https://map.quack.boo/map?config=6877e633ccc564db3803694a'),
)
CATEGORIES = {
    'weapons': ('Weapons', 'EquipParamWeapon', (
        'Physical', 'Magic', 'Fire', 'Lightning', 'Holy', 'Weight',
        'Strength', 'Dexterity', 'Intelligence', 'Faith', 'Arcane',
    )),
    'armor': ('Armor', 'EquipParamProtector', (
        'Weight', 'Physical multiplier', 'Magic multiplier', 'Fire multiplier',
        'Lightning multiplier', 'Holy multiplier', 'Poise rate',
    )),
    'talismans': ('Talismans', 'EquipParamAccessory', ('Weight', 'Effect ID')),
    'spells': ('Spells', 'Magic', ('FP', 'Stamina', 'Slots', 'Intelligence', 'Faith', 'Arcane')),
    'shops': ('Shops', 'ShopLineupParam', ('Item ID', 'Item type', 'Value', 'Unlock flag')),
}
EXTRA_CATEGORIES = {
    'goods': ('Items', 'goods', ('Sell price', 'FP cost', 'Consumed on use')),
    'skills': ('Ashes of War', 'skills', ('Sell price', 'L2 FP', 'R1 FP', 'R2 FP')),
}
SHOP_EQUIPMENT_TYPES = {0: 'weapons', 1: 'armor', 2: 'talismans', 3: 'goods', 4: 'skills'}


@lru_cache(maxsize=1)
def source_data():
    with (DATA / 'inventory.json').open() as source:
        inventory = json.load(source)
    raw = (DATA / 'reference.json.gz').read_bytes()
    if hashlib.sha256(raw).hexdigest() != REFERENCE_SHA256:
        raise ValueError('Convergence reference checksum mismatch')
    reference = json.loads(gzip.decompress(raw))
    if (
        inventory['game'] != 'elden_ring_convergence'
        or reference['game'] != inventory['game']
        or inventory['schema_version'] != 1
        or reference['schema_version'] != 1
        or inventory['regulation_sha256'] != reference['regulation_sha256']
    ):
        raise ValueError('Convergence reference release mismatch')
    for _, table, labels in CATEGORIES.values():
        contents = reference['tables'][table]
        if (len(contents['columns']) != len(labels)
                or any(len(row) != len(labels) + 1 for row in contents['rows'])
                or len({row[0] for row in contents['rows']}) != len(contents['rows'])
                or len(contents['rows']) != inventory['tables'][f'{table}.param']['rows']):
            raise ValueError(f'Convergence reference table mismatch: {table}')
    return inventory, reference['tables']


@require_GET
@add_web_user_context
def home(request):
    from .planner import builder_url
    features = (
        ('World map', 'Find pickups and boss placements across the world.',
         'fa-map', 'database', route('questlog_web_convergence_map')),
        ('Interior maps', 'Find pickups and bosses on separate dungeon grids.',
         'fa-map-location-dot', 'database', route('questlog_web_convergence_interiors')),
        ('Classes', 'See starting stats, equipment and locations.',
         'fa-user-shield', 'database', route('questlog_web_convergence_classes')),
        ('Bosses', 'Compare base HP, stance, defenses and resistances by encounter.',
         'fa-dragon', 'database', route('questlog_web_convergence_bosses')),
        ('Build calculator', 'Calculate weapon attack power, casting scaling, HP, FP and stamina.',
         'fa-calculator', 'database', builder_url()),
        ('Compare equipment', 'Compare base stats and requirements from two entries.',
         'fa-scale-balanced', 'database', route('questlog_web_convergence_compare')),
        *((label, f'Browse {name.lower()} and open individual entries.',
           'fa-table-list', 'database', route('questlog_web_convergence_category', args=[key]))
          for key, (label, name) in {
              'weapons': ('Weapons', 'Weapon stats'),
              'armor': ('Armor', 'Armor stats'),
              'talismans': ('Talismans', 'Talisman stats'),
              'spells': ('Spells', 'Spell costs'),
              'goods': ('Items', 'Item stats'),
              'skills': ('Ashes of War', 'skill costs'),
              'shops': ('Shops', 'Shop listings'),
          }.items()),
    )
    return render(request, 'questlog_web/convergence_game_home.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike',
        'game_profile': get_soulslike_game('convergence'),
        'game_home_database_url': route('questlog_web_database_convergence'),
        'mod_url': MOD_URL,
        'game_page': {
            'mode': 'convergence', 'theme': 'convergence', 'hero_icon': 'fa-wand-sparkles',
            'eyebrow': 'Elden Ring',
            'headline': 'The Convergence',
            'intro': 'Browse weapons, armor, spells and shops, compare equipment, and explore the world map.',
            'dashboard_title': 'Plan your next run',
            'dashboard_items': (
                ('Equipment', 'Weapons and armor', 'Compare base stats and requirements'),
                ('Magic', 'Spells and talismans', 'Check costs and effects'),
                ('World', 'Maps and locations', 'Explore Lands Between and Realm of Shadow'),
            ),
            'features_title': 'Explore The Convergence',
            'features': features,
        },
    })


def catalog_context(category, *, section=None):
    categories = CATEGORIES | EXTRA_CATEGORIES
    if category not in categories:
        raise Http404('Unknown Convergence category')
    label, table, columns = categories[category]
    from .catalog import theme_context
    return {
        **theme_context(section or ('ashes' if category == 'skills' else category)), 'database_has_custom_content': True,
        'active_page': 'soulslike_database',
        'category': category, 'label': label, 'columns': columns,
        'categories': [(key, value[0]) for key, value in categories.items()],
        'wiki_url': WIKI_URL,
    }, table


@lru_cache(maxsize=len(CATEGORIES) + len(EXTRA_CATEGORIES))
def records(table):
    rows = world_data()['catalogs'][table] if table in EXTRA_CATEGORIES else source_data()[1][table]['rows']
    return {str(row[0]): row for row in rows}


def record_id(request, name):
    value = request.GET.get(name, '').strip()[:20]
    return value, bool(re.fullmatch(r'-?[0-9]{1,10}', value))


@lru_cache(maxsize=1)
def shop_links():
    listings = {}
    items = {}
    for shop_id, equipment_id, equipment_type, price, _ in records('ShopLineupParam').values():
        category = SHOP_EQUIPMENT_TYPES.get(equipment_type)
        if category and str(equipment_id) in records((CATEGORIES | EXTRA_CATEGORIES)[category][1]):
            items[shop_id] = (category, equipment_id)
            listings.setdefault((category, equipment_id), []).append((shop_id, price))
    return listings, items


@require_GET
@add_web_user_context
def database(request, category=None):
    from .catalog import database as render_database
    return render_database(request, category)


@require_GET
@add_web_user_context
def detail(request, category, identifier):
    from .catalog import detail as render_detail
    return render_detail(request, category, identifier)


@require_GET
@add_web_user_context
def compare(request):
    context, table = catalog_context(request.GET.get('category') or 'weapons')
    index = records(table)
    left, left_valid = record_id(request, 'left')
    right, right_valid = record_id(request, 'right')
    lhs = index.get(left) if left_valid else None
    rhs = index.get(right) if right_valid else None
    return render(request, 'questlog_web/convergence_compare.html', {
        **context, 'web_user': request.web_user, 'left': left, 'right': right,
        'invalid_pair': bool(left or right) and (lhs is None or rhs is None),
        'stats': zip(context['columns'], lhs[1:], rhs[1:], strict=True) if lhs and rhs else None,
    })


@require_GET
@add_web_user_context
def world_map(request):
    from app.questlog_web.er_err_site_release import map_payload

    if local := interior_markers().get(request.GET.get('marker', '')):
        return redirect(local)
    terrain = map_payload('elden_ring')
    if not terrain.get('layers'):
        raise Http404('World map unavailable')
    return render(request, 'questlog_web/er_err_world_map.html', {
        'web_user': request.web_user, 'active_page': 'soulslike_database',
        'database_game': 'convergence', 'database_game_label': 'The Convergence',
        'database_home_url': route('questlog_web_database_convergence'),
        'map_payload': {'canvas': terrain['canvas'], 'layers': terrain['layers'], 'kinds': map_kinds(),
                        'kind_groups': map_kind_groups()},
        'marker_api': route('questlog_web_convergence_map_markers'),
        'convergence_map': True, 'community_maps': COMMUNITY_MAPS,
    })

def checked_extension(file, checksum):
    raw = (DATA / file).read_bytes()
    if hashlib.sha256(raw).hexdigest() != checksum:
        raise ValueError(f'Convergence {file} checksum mismatch')
    result = json.loads(gzip.decompress(raw))
    inventory, _ = source_data()
    if result['version'] != CONVERGENCE_VERSION or result['regulation_sha256'] != inventory['regulation_sha256']:
        raise ValueError(f'Convergence {file} release mismatch')
    return result


@lru_cache(maxsize=1)
def world_data():
    return checked_extension('world.json.gz', WORLD_SHA256)


@lru_cache(maxsize=1)
def combat_data():
    return checked_extension('combat.json.gz', COMBAT_SHA256)


_DOWNLOAD_FILES = {
    'reference': (DATA / 'reference.json.gz', REFERENCE_SHA256),
    'calculations': (DATA / 'calculations.json.gz', CALCULATIONS_SHA256),
    'combat': (DATA / 'combat.json.gz', COMBAT_SHA256),
    'world': (DATA / 'world.json.gz', WORLD_SHA256),
}
DOWNLOADS = {dataset: revision for dataset, (_, revision) in _DOWNLOAD_FILES.items()}


def download_bytes(dataset):
    download = _DOWNLOAD_FILES.get(dataset)
    if download is None:
        raise Http404('Unknown Convergence dataset')
    path, revision = download
    try:
        raw = path.read_bytes()
    except OSError as error:
        raise Http404('Convergence dataset unavailable') from error
    if hashlib.sha256(raw).hexdigest() != revision:
        raise Http404('Convergence dataset unavailable')
    return raw


@ratelimit(key='ip', rate='60/m', block=True)
@require_GET
def download_manifest(request):
    datasets = {
        dataset: {
            'sha256': revision,
            'bytes': len(download_bytes(dataset)),
            'url': request.build_absolute_uri(route('questlog_web_convergence_download',
                                                      args=(dataset, revision))),
        }
        for dataset, revision in DOWNLOADS.items()
    }
    inventory, _ = source_data()
    return JsonResponse({'schema_version': 1, 'game': 'elden_ring_convergence',
                         'regulation_version': CONVERGENCE_VERSION,
                         'regulation_sha256': inventory['regulation_sha256'],
                         'encoding': 'gzip', 'datasets': datasets},
                        headers={'Cache-Control': 'private, no-cache'})


@ratelimit(key='ip', rate='60/m', block=True)
@require_GET
def download(request, dataset, revision):
    if DOWNLOADS.get(dataset) != revision:
        raise Http404('Unknown Convergence revision')
    raw = download_bytes(dataset)
    from app.questlog_web.views_soulslike_data import _etag_matches
    response = HttpResponse(status=304) if _etag_matches(request, revision) else HttpResponse(
        raw, content_type='application/gzip',
        headers={'Content-Disposition': f'attachment; filename="convergence-{dataset}.json.gz"'},
    )
    response['ETag'] = f'"{revision}"'
    response['Cache-Control'] = 'private, no-cache'
    return response


MAP_KINDS = {
    'grace': 'Sites of Grace', 'boss': 'Bosses', 'npc': 'NPCs', 'dungeon': 'Dungeons',
    'weapon': 'Weapons', 'talisman': 'Talismans', 'armor': 'Armor', 'spell': 'Spells & Spell Runes',
    'ash_of_war': 'Ashes of War', 'spirit': 'Spirit Ashes', 'golden': 'Golden Seeds',
    'tear': 'Sacred Tears', 'crystal': 'Crystal Tears', 'greatrune': 'Great Runes',
    'larval': 'Larval Tears', 'memory': 'Memory Stones', 'whetblade': 'Whetblades',
    'region': 'Regions', 'landmark': 'Landmarks', 'waygate': 'Waygates',
    'cross': "Miquella’s Crosses", 'reliquary': 'Rauh Reliquaries',
    'scadutree_fragment': 'Scadutree Fragments', 'revered_spirit_ash': 'Revered Spirit Ashes',
    'quest': 'Quest steps', 'map_fragment': 'Map Fragments',
    'upgrade_material': 'Upgrade Materials', 'crafting_material': 'Crafting Materials',
    'rune_currency': 'Runes', 'remnant': 'Remnants', 'consumable': 'Consumables',
    'key_item': 'Key Items', 'note': 'Notes & Paintings', 'item': 'Other Loot',
}
LOOT_KINDS = {'weapons': 'weapon', 'talismans': 'talisman', 'armor': 'armor',
              'spells': 'spell', 'skills': 'ash_of_war'}
FEATURE_ICONS = {'waygate': 'dungeon', 'landmark': 'region', 'cross': 'scadutree_fragment',
                 'reliquary': 'region', 'map_fragment': 'region', 'note': 'quest'}
LOOT_REPRESENTATIVES = {
    'upgrade_material': 'Smithing Stone',
    'crafting_material': 'Thin Beast Bones', 'rune_currency': 'Golden Rune [1]',
    'remnant': 'Essence Physick Remnant', 'consumable': 'Fire Pot', 'key_item': 'Stonesword Key',
}


def pickup_kind(item, world):
    category = item['category']
    if category != 'goods':
        return LOOT_KINDS.get(category, 'item')
    identifier = str(item['id'])
    alias = world.get('catalog_goods_aliases', {}).get(identifier, {})
    if alias.get('kind') == 'spell_goods' or identifier in world.get('spell_rune_awards', {}):
        return 'spell'
    return world.get('atlas_goods_kinds', {}).get(identifier, 'item')


def greatsword_guide_marker(world: dict) -> dict | None:
    """Expose the documented wagon without asserting that its chest spawns."""
    guide = world.get('equipment_guides', {}).get('weapons:4000000')
    if not guide or guide.get('status') != 'guide_documented_activation_unverified':
        return None
    point = guide.get('atlas')
    if not point or ('weapons', 4000000) in pickup_index():
        return None
    return {
        'id': 'convergence:guide:weapons:4000000', 'kind': 'weapon',
        'category': 'weapons', 'item_id': 4000000, 'label': guide['name'],
        'layer': point['layer'], 'x': point['x'], 'y': point['y'],
        'description': 'Guide location · activation unverified',
        'location': guide['location'], 'how_to_get': guide['instructions'],
        'placement_provenance': guide['status'],
    }


@lru_cache(maxsize=1)
def atlas_rows():
    world = world_data()
    result = []
    if guide := greatsword_guide_marker(world):
        result.append((guide, (), ('weapon',)))
    for row in (*world['markers'], *world.get('atlas_features', ())):
        loot = []
        for item in pickup_items(row):
            source = world.get('spell_rune_awards', {}).get(str(item['id']), {}) if item['category'] == 'goods' else {}
            learned = [world['names']['spells'].get(str(grant['spell_id'])) for grant in source.get('spells', ())]
            loot.append({**item, 'kind': pickup_kind(item, world),
                         **({'spells_learned': [name for name in learned if name]} if learned else {})})
        loot = tuple(loot)
        kinds = tuple(dict.fromkeys(item['kind'] for item in loot)) if loot else (row['kind'],)
        if loot and row.get('description') == 'Quest interaction':
            kinds += ('quest',)
        result.append((row, loot, kinds))
    return result


@lru_cache(maxsize=1)
def map_kinds():
    from app.questlog_web.er_err_site_release import map_kind_icon_url
    from .catalog import item_icon

    representatives = {name: int(ident) for ident,name in world_data()['names']['goods'].items()
                       if name in LOOT_REPRESENTATIVES.values()}
    counts = defaultdict(Counter)
    for row, _, kinds in atlas_rows():
        for kind in kinds:
            counts[kind][row['layer']] += 1
    return [{'id': key, 'label': label,
             'image_url': (item_icon('goods', representatives[representative])
                           if (representative := LOOT_REPRESENTATIVES.get(key)) in representatives else '')
                          or map_kind_icon_url('elden_ring', FEATURE_ICONS.get(key, key))
                          or map_kind_icon_url('elden_ring', 'item'),
             'count': sum(counts[key].values()), 'counts': counts[key]}
            for key, label in MAP_KINDS.items() if counts[key]]


@lru_cache(maxsize=1)
def map_kind_groups():
    categories = defaultdict(set)
    for _, loot, kinds in atlas_rows():
        if loot:
            categories['pickup'].update(kinds)
        for item in loot:
            categories[item['category']].add(item['kind'])
    return {name: sorted(kinds) for name, kinds in categories.items()}


def pickup_categories():
    from .catalog import SECTIONS

    return {key: SECTIONS['ashes' if key == 'skills' else key][0]
            for key in ('weapons', 'armor', 'talismans', 'goods', 'spells', 'skills')}


def pickup_items(row):
    if row['kind'] != 'pickup':
        return ()
    return row.get('loot') or ({
        'category': row['category'], 'id': row['item_id'], 'quantity': row['quantity'], 'name': row['name'],
    },)


@lru_cache(maxsize=1)
def pickup_index():
    index = {}
    for row in world_data()['markers']:
        for loot in pickup_items(row):
            index.setdefault((loot['category'], loot['id']), []).append(row)
    return index


def focus_url(marker):
    query = urlencode({
        'layer': marker['layer'], 'x': marker['x'], 'y': marker['y'], 'zoom': 8,
        'focus': 1, 'kinds': marker['kind'], 'marker': marker['id'],
    })
    return route('questlog_web_convergence_map') + '?' + query


def present_marker(row, loot, kinds):
    item = {**row, 'kind': kinds[0], 'kinds': list(kinds)}
    if row.get('placement_provenance') == 'guide_documented_activation_unverified':
        from .catalog import detail_url, item_icon

        item.update(url=detail_url(row['category'], row['item_id']),
                    image_url=item_icon(row['category'], row['item_id']))
    elif row.get('boss_key'):
        item['url'] = route('questlog_web_convergence_boss', args=[row['boss_key']])
    elif row.get('interior_map'):
        item['url'] = route('questlog_web_convergence_interiors') + '?' + urlencode({'map': row['interior_map']})
    elif loot:
        from .catalog import detail_url, item_icon, named_records

        links = [{**entry, 'url': detail_url(entry['category'], entry['id']),
                  'image_url': item_icon(entry['category'], entry['id'])}
                 for entry in loot if str(entry['id']) in named_records(entry['category'])]
        if links:
            first = links[0]
            search_terms = [name for entry in links for name in entry.get('spells_learned', ())]
            item.update(loot=links, label=first['name'], url=first['url'], image_url=first['image_url'],
                        search_terms=search_terms,
                        category=first['category'], item_id=first['id'])
    return item


@require_GET
def map_markers(request):
    layer = request.GET.get('layer', 'lands_between')
    if layer not in {'lands_between', 'shadow_realm', 'underground'}:
        return JsonResponse({'error': 'Unknown map area'}, status=400)
    try:
        x_min, y_min, x_max, y_max = (
            float(request.GET.get(key, default)) for key, default in
            (('x_min', 0), ('y_min', 0), ('x_max', 10496), ('y_max', 10496))
        )
    except (ValueError, OverflowError):
        return JsonResponse({'error': 'Invalid map bounds'}, status=400)
    if (not all(math.isfinite(value) for value in (x_min, y_min, x_max, y_max))
            or x_min >= x_max or y_min >= y_max):
        return JsonResponse({'error': 'Invalid map bounds'}, status=400)
    kinds = set(request.GET.get('kinds', '').split(',')) - {''}
    if kinds - (MAP_KINDS.keys() | {'pickup'}):
        return JsonResponse({'error': 'Unknown marker type'}, status=400)

    marker = request.GET.get('marker', '')[:190]
    query = request.GET.get('q', '').strip()[:100].casefold()
    category = request.GET.get('category', '')
    if category and category not in pickup_categories():
        return JsonResponse({'error': 'Unknown item category'}, status=400)

    matched = []
    for row, loot, row_kinds in atlas_rows():
        if marker:
            if marker != row['id'] and marker not in row.get('marker_aliases', ()):
                continue
        elif query:
            if len(matched) >= 150:
                break
        elif (row['layer'] != layer or not x_min <= row['x'] <= x_max
              or not y_min <= row['y'] <= y_max):
            continue

        if loot:
            show_group = marker or not kinds or 'pickup' in kinds or ('quest' in kinds and 'quest' in row_kinds)
            visible = tuple(entry for entry in loot
                            if (not category or entry['category'] == category)
                            and (show_group or entry['kind'] in kinds))
            if not visible:
                continue
        else:
            if category and (row.get('placement_provenance') != 'guide_documented_activation_unverified'
                             or row.get('category') != category):
                continue
            if not marker and kinds and row['kind'] not in kinds:
                continue
            visible = ()
        if query and not marker:
            if visible:
                names = [(item['name'], *item.get('spells_learned', ())) for item in visible]
                ranked = [(not any(query in name.casefold() for name in terms), item)
                          for item, terms in zip(visible, names, strict=True)]
                if all(unmatched for unmatched, _ in ranked):
                    continue
                visible = tuple(item for _, item in sorted(ranked, key=lambda entry: entry[0]))
            elif query not in row['label'].casefold():
                continue
        display_kinds = tuple(dict.fromkeys(entry['kind'] for entry in visible)) if visible else row_kinds
        if visible and 'quest' in row_kinds:
            display_kinds += ('quest',)
        matched.append(present_marker(row, visible, display_kinds))
    response = JsonResponse({'markers': matched})
    response['Cache-Control'] = 'private, max-age=120'
    return response


def interior_placement_url(map_id, index):
    query = urlencode({'map': map_id, 'placement': index})
    return route('questlog_web_convergence_interiors') + f'?{query}#placement-{index}'


@lru_cache(maxsize=1)
def interior_links():
    links = {}
    for map_id, rows in world_data()['interior_placements'].items():
        for index, row in enumerate(rows, start=1):
            url = interior_placement_url(map_id, index)
            if row['kind'] == 'boss':
                keys = [('boss', row['boss_key'])]
            else:
                keys = [(entry['category'], entry['id']) for entry in pickup_items(row)]
            for key in keys:
                links.setdefault(key, []).append((map_id, url))
    return links


@lru_cache(maxsize=1)
def interior_markers():
    index = {}
    for map_id, rows in world_data()['interior_placements'].items():
        for number, row in enumerate(rows, start=1):
            if identity := row.get('id'):
                url = interior_placement_url(map_id, number)
                index.update({key: url for key in [identity, *row.get('aliases', ())]})
    return index


@lru_cache(maxsize=1)
def interior_terrain_layers():
    from app.questlog_web.er_err_site_release import map_payload

    return {layer['id']: layer for layer in map_payload('elden_ring').get('layers', ())}


def interior_terrain(map_id, center_x, center_z, span):
    atlas = world_data().get('interior_atlas', {}).get(map_id)
    if not atlas:
        return None
    layer = interior_terrain_layers().get(atlas['layer'])
    if not layer or not layer.get('tile_url_prefix'):
        return None
    origin_x, origin_y = atlas['origin']
    # The map uses the same square extent as the marker plane, with 5% padding.
    width = span / 0.9
    x0, y0 = origin_x + center_x - width / 2, origin_y - center_z - width / 2
    cells = set(map(tuple, layer.get('tile_cells', ())))
    tiles = []
    for y in range(math.floor(y0 / 256), math.ceil((y0 + width) / 256)):
        for x in range(math.floor(x0 / 256), math.ceil((x0 + width) / 256)):
            if (x, y) in cells:
                tiles.append({
                    'url': f"{layer['tile_url_prefix']}{y}/{x}.webp/",
                    'left': 100 * (x * 256 - x0) / width,
                    'top': 100 * (y * 256 - y0) / width,
                })
    if not tiles:
        return None
    graces = []
    for row in atlas['graces']:
        x, _, z = row['xyz']
        left, top = 50 + 90 * (x - center_x) / span, 50 - 90 * (z - center_z) / span
        if 3 <= left <= 97 and 3 <= top <= 97:
            graces.append({'name': row['name'], 'left': left, 'top': top})
    return {'tiles': tiles, 'size': 25600 / width, 'graces': graces}


@require_GET
@add_web_user_context
def interiors(request):
    from .catalog import detail_url, interior_name, item_icon, named_records

    maps = world_data()['interior_placements']
    filters = (('all', 'All placements'), ('pickup', 'Pickups'), ('boss', 'Bosses'))
    map_id = request.GET.get('map', next(iter(maps)))
    kind = request.GET.get('kind', 'all' if 'map' in request.GET else 'boss')
    query = request.GET.get('q', '').strip()[:100]
    category = request.GET.get('category', '')
    categories = pickup_categories()
    if map_id not in maps or kind not in dict(filters) or (category and category not in categories):
        raise Http404('Unknown Convergence interior or marker filter')
    rows = maps[map_id]
    requested = request.GET.get('placement', '')
    selected_index = int(requested) if re.fullmatch('[1-9][0-9]{0,5}', requested) else 0
    if selected_index > len(rows):
        selected_index = 0
    markers, terrain = [], None
    if rows:
        xs, _, zs = zip(*(row['xyz'] for row in rows), strict=True)
        span = max(max(xs) - min(xs), max(zs) - min(zs), 1)
        center_x = (min(xs) + max(xs)) / 2
        center_z = (min(zs) + max(zs)) / 2
        terrain = interior_terrain(map_id, center_x, center_z, span)
        for index, row in enumerate(rows, start=1):
            selected = index == selected_index
            loot = pickup_items(row)
            if not selected and (
                (kind != 'all' and row['kind'] != kind)
                or (category and not any(entry['category'] == category for entry in loot))
                or (query.casefold() not in row['name'].casefold()
                    and not any(query.casefold() in entry['name'].casefold() for entry in loot))
            ):
                continue
            label = 'Boss'
            image_url = ''
            x, _, z = row['xyz']
            if row['kind'] == 'boss':
                record_url = route('questlog_web_convergence_boss', args=[row['boss_key']])
            else:
                item_category, identifier = row['category'], row['item_id']
                label = categories.get(item_category, 'Pickup')
                image_url = item_icon(item_category, identifier)
                record_url = (
                    route('questlog_web_convergence_detail', args=[item_category, identifier])
                    if str(identifier) in named_records(item_category) else ''
                )
            marker_query = {'map': map_id, 'placement': index}
            if kind != 'all':
                marker_query['kind'] = kind
            if category:
                marker_query['category'] = category
            if query:
                marker_query['q'] = query
            anchor = f'placement-{index}'
            markers.append({
                **row, 'anchor': anchor, 'record_url': record_url, 'image_url': image_url, 'category_label': label,
                'additional_loot': [{**entry, 'url': detail_url(entry['category'], entry['id'])}
                                    for entry in loot[1:]],
                'placement_url': '?' + urlencode(marker_query) + '#' + anchor, 'selected': selected,
                'left': 50 + 90 * (x - center_x) / span, 'top': 50 - 90 * (z - center_z) / span,
            })
    groups = {}
    for marker in markers:
        cell = (marker['kind'], int(marker['left'] / 4), int(marker['top'] / 4))
        group = groups.setdefault(cell, [])
        group.append(marker)
    for group in groups.values():
        leader = next((marker for marker in group if marker['selected']), group[0])
        leader['count'] = len(group)
    context, _ = catalog_context('weapons', section='locations')
    return render(request, 'questlog_web/convergence_interiors.html', {
        **context, 'web_user': request.web_user, 'label': 'Interior maps', 'kind': kind,
        'map_id': map_id, 'map_label': interior_name(map_id), 'query': query, 'terrain': terrain,
        'filters': filters, 'category_choices': categories.items(), 'selected_category': category,
        'markers': markers, 'points': [marker for marker in markers if marker.get('count')],
        'selected_marker': next((marker for marker in markers if marker['selected']), None),
        'maps': sorted(((key, interior_name(key), len(values)) for key, values in maps.items()),
                       key=lambda entry: (entry[1].casefold(), entry[0])),
    })


@require_GET
@add_web_user_context
def bosses(request):
    from .catalog import database as render_database
    return render_database(request, 'bosses')


@require_GET
@add_web_user_context
def boss_detail(request, key):
    from app.questlog_web.soulslike_database_release import _boss_damage_summary
    from .catalog import boss_markers, interior_name, theme_context
    from .planner import builder_url

    world = world_data()
    bosses = world['bosses']
    profile = bosses.get(key)
    if profile is None:
        raise Http404('Unknown Convergence boss')
    marker = boss_markers().get(key)
    interior = next(iter(interior_links().get(('boss', key), ())), None)
    linked = dict.fromkeys([*profile.get('phase_links', ()), profile.get('other_phase')])
    phase_options = [{
        'key': phase_key, 'label': f"View phase {phase['phase']} · {phase['name']}",
        'base_hp': phase['base_hp'], 'area_scaled_hp': phase.get('scaling', {}).get('ng', {}).get('hp'),
        'url': route('questlog_web_convergence_boss', args=[phase_key]),
    } for phase_key in linked if (phase := bosses.get(phase_key))]
    defenses = {('physical' if channel == 'standard' else channel): negation
                for channel, _, negation in profile['defenses']}
    status_rows = [{'label': name.title(), 'threshold_display': threshold}
                   for name, threshold in profile['resistances']]
    boss = {
        'name': profile['name'], 'hp': profile['base_hp'], 'stance': profile['stance'] or 'Unavailable',
        'region': '',
        'location': world['interior_labels'].get(profile.get('placement_map', profile['map_id'])),
        'area_scaling': {'area_scaled_hp': profile.get('scaling', {}).get('ng', {}).get('hp')},
    }
    return render(request, 'questlog_web/soulslike_boss_detail.html', {
        **theme_context('bosses'), 'web_user': request.web_user, 'boss': boss, 'boss_key': key,
        'boss_reference_only': True, 'boss_builder_url': builder_url({'boss': key}),
        'boss_map_url': focus_url(marker) if marker else '', 'boss_interior_url': interior,
        'boss_interior_name': interior_name(interior[0]) if interior else '',
        'phase_options': phase_options, 'boss_reference_phase': profile.get('phase'),
        **_boss_damage_summary({'damage_negation': defenses}, physical_label='Standard'),
        'damage_negation_verified': bool(defenses), 'status_resistance_verified': bool(status_rows),
        'status_rows': status_rows, 'boss_base_resistance': True,
        'boss_reference_stats': profile,
        'boss_scaling_rows': [
            (choice['label'], profile['scaling'][choice['key']])
            for choice in world.get('boss_scaling_choices', ())
            if choice['key'] in profile.get('scaling', {})
        ],
    })


DAMAGE_TYPES = ('Physical', 'Magic', 'Fire', 'Lightning', 'Holy')
STATS = {
    'strength': 'Strength', 'dexterity': 'Dexterity', 'intelligence': 'Intelligence',
    'faith': 'Faith', 'arcane': 'Arcane', 'vigor': 'Vigor', 'mind': 'Mind', 'endurance': 'Endurance',
}


@lru_cache(maxsize=1)
def calculation_data():
    raw = (DATA / 'calculations.json.gz').read_bytes()
    if hashlib.sha256(raw).hexdigest() != CALCULATIONS_SHA256:
        raise ValueError('Convergence calculation checksum mismatch')
    data = json.loads(gzip.decompress(raw))
    inventory, _ = source_data()
    if data['game'] != inventory['game'] or data['regulation_sha256'] != inventory['regulation_sha256']:
        raise ValueError('Convergence calculation input mismatch')
    return data


LOADOUT_SLOTS = {
    'right2': ('Right hand 2', 'weapons'), 'right3': ('Right hand 3', 'weapons'),
    'left1': ('Left hand 1', 'weapons'), 'left2': ('Left hand 2', 'weapons'),
    'left3': ('Left hand 3', 'weapons'),
    'head': ('Head', 'armor'), 'chest': ('Chest', 'armor'),
    'hands': ('Hands', 'armor'), 'legs': ('Legs', 'armor'),
    **{f'talisman{index}': (f'Talisman {index}', 'talismans') for index in range(1, 5)},
    **{f'spell{index}': (f'Spell {index}', 'spells') for index in range(1, 13)},
}
ARMOR_SLOTS = dict(head=0, chest=1, hands=2, legs=3)
EQUIPMENT_SLOTS = {'weapon': ('Right hand 1', 'weapons'), **LOADOUT_SLOTS}
SECONDARY_UPGRADES = tuple(slot + '_upgrade' for slot in LOADOUT_SLOTS if LOADOUT_SLOTS[slot][1] == 'weapons')
ATTRIBUTES = ('vigor', 'mind', 'endurance', 'strength', 'dexterity', 'intelligence', 'faith', 'arcane')


def item_display(category, identifier):
    from .catalog import HIDDEN_NAME, item_icon, named_records
    name = world_data()['names'].get(category, {}).get(str(identifier), '')
    return {
        'name': name if name and not HIDDEN_NAME.match(name) else 'Unknown item',
        'image_url': item_icon(category, identifier),
        'url': route('questlog_web_convergence_detail', args=[category, identifier])
               if str(identifier) in named_records(category) else '',
    }


def weapon_affinities(identifier):
    roles = world_data()['loadout_catalog']['weapons']
    source = roles.get(str(identifier), {})
    origin = source.get('weapon_origin')
    if not origin or identifier < origin or identifier > origin + 1200:
        return ()
    weapons = calculation_data()['weapons']
    entries = [(candidate, name) for candidate in range(origin, origin + 1201, 100)
               if (name := weapons.get(str(candidate), {}).get('name'))
               and roles.get(str(candidate), {}).get('weapon_origin') == origin]
    return entries if len(entries) > 1 else ()


@require_GET
@add_web_user_context
def classes(request):
    from .catalog import database as render_database
    return render_database(request, 'classes')


@require_GET
@add_web_user_context
def class_detail(request, identifier):
    entry = world_data()['classes'].get(str(identifier))
    if not entry:
        raise Http404('Unknown Convergence class')
    context, _ = catalog_context('weapons', section='classes')
    equipment = [(label, item_display(category, entry['loadout'][slot]))
                 for slot, (label, category) in EQUIPMENT_SLOTS.items() if slot in entry['loadout']]
    unresolved_equipment = [(EQUIPMENT_SLOTS[row['slot']][0], row['id'])
                            for row in entry['missing_equipment']]
    supplies = [(item_display('goods', row['id']), row['quantity']) for row in entry['items']]
    grants = [item_display('goods', ident) for ident in entry['event_items']]
    return render(request, 'questlog_web/convergence_class.html', {
        **context, 'web_user': request.web_user, 'label': entry['name'],
        'origin': entry, 'equipment': equipment, 'unresolved_equipment': unresolved_equipment,
        'supplies': supplies, 'grants': grants,
        'starting_attributes': [(key, entry['attributes'][key]) for key in ATTRIBUTES],
    })


def loadout_summary(params):
    world = world_data()
    entries = []
    total_weight, memory = 0, 0
    passive = {'capacity': 1, 'HP': 1, 'FP': 1, 'Stamina': 1}
    damage_taken = {label: 1 for label in DAMAGE_TYPES}
    spells = []
    for slot, (label, category) in EQUIPMENT_SLOTS.items():
        identifier = params.get(slot)
        if not identifier:
            continue
        native = world['loadout_catalog'][category][str(identifier)]
        item = item_display(category, identifier)
        entries.append((label, item))
        total_weight += native.get('weight', 0)
        memory += native.get('memory', 0)
        for label, multiplier in native.get('passive', {}).items():
            passive[label] *= multiplier
        for label, multiplier in native.get('damage_multipliers', {}).items():
            damage_taken[label] *= multiplier
        if category == 'spells':
            required = [(key, value) for key, value in native['requirements'].items() if params[key] < value]
            spells.append((item['name'], required))
    capacity = world['equip_load_curve'][params['endurance']] * passive['capacity']
    return {
        'entries': entries, 'weight': round(total_weight, 2), 'capacity': round(capacity, 2),
        'percent': round(100 * total_weight / capacity, 1), 'memory': memory,
        'armor_negation': [(label, round(100 * (1 - taken), 2)) for label, taken in damage_taken.items()],
        'spell_requirements': [(name, required) for name, required in spells if required],
        'resource_multipliers': {label: factor for label, factor in passive.items()
                                 if label != 'capacity' and factor != 1},
    }


class CalculatorForm(forms.Form):
    origin = forms.ChoiceField(label='Starting class', required=False)
    weapon = forms.IntegerField(label='Primary weapon ID', required=False, min_value=1, max_value=2147483647)
    upgrade = forms.IntegerField(label='Upgrade level', min_value=0, max_value=25)
    strength = forms.IntegerField(min_value=1, max_value=99, initial=20)
    dexterity = forms.IntegerField(min_value=1, max_value=99, initial=20)
    intelligence = forms.IntegerField(min_value=1, max_value=99, initial=20)
    faith = forms.IntegerField(min_value=1, max_value=99, initial=20)
    arcane = forms.IntegerField(min_value=1, max_value=99, initial=20)
    vigor = forms.IntegerField(min_value=1, max_value=99, initial=25)
    mind = forms.IntegerField(min_value=1, max_value=99, initial=20)
    endurance = forms.IntegerField(min_value=1, max_value=99, initial=15)
    boss = forms.ChoiceField(label='Boss for damage and stance comparison', required=False)
    boss_cycle = forms.ChoiceField(label='Boss scaling', required=False, initial='base')

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields['origin'].choices = [('', 'Custom')] + [
            (key, row['name']) for key, row in sorted(world_data()['classes'].items(),
                                                     key=lambda pair: pair[1]['name'].casefold())
        ]
        for slot, (label, _) in LOADOUT_SLOTS.items():
            self.fields[slot] = forms.IntegerField(label=f'{label} ID', required=False,
                                                  min_value=1, max_value=2147483647)
        for key in SECONDARY_UPGRADES:
            self.fields[key] = forms.IntegerField(required=False, min_value=0, max_value=25,
                                                  widget=forms.HiddenInput)
        choices = sorted(world_data()['bosses'].items(), key=lambda row: (row[1]['name'].casefold(), row[0]))
        self.fields['boss'].choices = [('', 'No boss selected')] + [
            (key, f"{row['name']} · {row['map_id']}") for key, row in choices if row['stance']
        ]
        self.fields['boss_cycle'].choices = [('base', 'Base stats')] + [
            (choice['key'], choice['label']) for choice in world_data().get('boss_scaling_choices', ())
        ]
        for key in ('origin', 'boss', 'boss_cycle'):
            self.fields[key].widget.attrs['class'] = (
                'mt-1 w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2'
            )

    def clean(self):
        data = super().clean()
        profile = calculation_data()['weapons'].get(str(data.get('weapon')))
        if data.get('weapon') is not None and profile is None:
            self.add_error('weapon', 'No calculation is available for that weapon ID.')
        upgrade = data.get('upgrade')
        if profile and upgrade is not None and upgrade > profile['max_upgrade']:
            self.add_error('upgrade', f"Choose an upgrade from +0 to +{profile['max_upgrade']}.")
        origin = world_data()['classes'].get(data.get('origin'))
        if origin:
            for attribute, minimum in origin['attributes'].items():
                if attribute in data and data[attribute] < minimum:
                    self.add_error(attribute, f"{origin['name']} starts with {minimum}.")
        used_unique = set()
        for slot, (_, category) in LOADOUT_SLOTS.items():
            identifier = data.get(slot)
            if identifier is None:
                continue
            gear = world_data()['loadout_catalog'][category].get(str(identifier))
            if gear is None or (slot in ARMOR_SLOTS and gear['slot'] != ARMOR_SLOTS[slot]):
                self.add_error(slot, 'Choose an item that fits this slot.')
                continue
            if category == 'weapons':
                upgrade_key = slot + '_upgrade'
                other_upgrade = data.get(upgrade_key)
                other = calculation_data()['weapons'].get(str(identifier))
                if other_upgrade is not None and (not other or other_upgrade > other['max_upgrade']):
                    self.add_error(upgrade_key, f'Choose a supported upgrade for {LOADOUT_SLOTS[slot][0]}.')
            if category in ('talismans', 'spells'):
                group = gear.get('stack_group', -1)
                key = (category, 'group', group) if group >= 0 else (category, 'item', identifier)
                if key in used_unique:
                    self.add_error(slot, 'This item is already selected.')
                used_unique.add(key)
        if 'boss_cycle' in data:
            cycle = data['boss_cycle'] = data['boss_cycle'] or 'base'
            if cycle != 'base':
                target = world_data()['bosses'].get(data.get('boss', ''))
                if not target or cycle not in target.get('scaling', {}):
                    self.add_error('boss_cycle', 'Choose a boss with an estimate for this cycle.')
        return data


class SaveBuildForm(CalculatorForm):
    name = forms.CharField(max_length=200)
    is_public = forms.BooleanField(required=False)
    edit_token = forms.CharField(required=False, max_length=100)
    expected_revision = forms.IntegerField(required=False, min_value=0)


def owner_build(db, owner, token, lock=False):
    b = BUILD_TABLE.c
    query = select(BUILD_TABLE).where(
        b.user_id == owner, b.game_key == GAME_KEY, b.share_token == token, b.archived_at.is_(None),
    )
    return db.execute(query.with_for_update() if lock else query).mappings().first()


def current_revision(db, build_id):
    return db.execute(text(
        'SELECT MAX(revision_number) FROM sl_build_revisions WHERE build_id=:id'
    ), {'id': build_id}).scalar() or 0


def save_revision(db, build_id, revision, name, payload, public, now, reason):
    db.execute(text("""
        INSERT INTO sl_build_revisions
            (build_id, revision_number, catalog_release_id, calculation_profile, schema_version,
             name, description, payload_json, calculation_json, playstyle_tag,
             is_public, change_reason, created_at)
        VALUES (:id,:revision,:release,:release,1,:name,'',:payload,'{}','pve',:public,:reason,:now)
    """), {'id': build_id, 'revision': revision, 'release': BUILD_RELEASE, 'name': name,
           'payload': payload, 'public': public, 'reason': reason, 'now': now})


@require_POST
@csrf_protect
@web_login_required
def save_build(request):
    denied = require_verified(request)
    if denied is not None:
        return denied
    form = SaveBuildForm(request.POST)
    if not form.is_valid():
        return JsonResponse({'errors': form.errors.get_json_data()}, status=400)
    data = form.cleaned_data
    params = {key: value for key, value in data.items()
              if key not in ('name', 'edit_token', 'expected_revision', 'is_public') and value is not None}
    payload = json.dumps(params, sort_keys=True)
    token = data['edit_token'] or secrets.token_urlsafe(18)
    arguments = {'owner': request.web_user.id, 'game': GAME_KEY, 'release': BUILD_RELEASE, 'name': data['name'],
                 'payload': payload, 'token': token, 'now': int(time.time()), 'public': int(data['is_public'])}
    try:
        with get_db_session() as db:
            if data['edit_token']:
                build = owner_build(db, request.web_user.id, token, lock=True)
                if not build:
                    raise Http404('Unknown Convergence build')
                if build['catalog_release_id'] != BUILD_RELEASE or build['schema_version'] != 1:
                    return JsonResponse({'error': 'This build uses a different Convergence release.'}, status=409)
                build_id = build['id']
                revision = current_revision(db, build_id)
                if data['expected_revision'] != revision:
                    return JsonResponse({'error': 'This build changed. Reopen it before saving.'}, status=409)
                if revision == 0:
                    save_revision(db, build_id, 1, build['name'], build['payload_json'],
                                  build['is_public'], build['updated_at'], 'original')
                    revision = 1
                db.execute(update(BUILD_TABLE).where(BUILD_TABLE.c.id == build_id).values(
                    name=data['name'], payload_json=payload, is_public=arguments['public'],
                    updated_at=arguments['now'],
                ))
            else:
                revision = 0
                build_id = db.execute(text("""
                    INSERT INTO sl_builds_v2
                        (user_id, game_key, catalog_release_id, schema_version, name, description,
                         payload_json, is_public, share_token, created_at, updated_at)
                    VALUES (:owner, :game, :release, 1, :name, '', :payload, :public, :token, :now, :now)
                """), arguments).lastrowid
            save_revision(db, build_id, revision + 1, data['name'], payload, arguments['public'],
                          arguments['now'], 'edit' if data['edit_token'] else 'save')
            db.commit()
    except IntegrityError:
        return JsonResponse({'error': 'A build with that name already exists.'}, status=409)
    if request.headers.get('Accept') == 'application/json':
        return JsonResponse({'url': route('questlog_web_soulslike_builder') + '?' + urlencode({
            'game': GAME_KEY, 'edit': token,
        })})
    return redirect('questlog_web_convergence_saved_build', token=token)


@require_GET
@never_cache
@web_login_required
def saved_builds(request):
    with get_db_session() as db:
        rows = db.execute(text("""
            SELECT b.name, b.share_token, b.catalog_release_id, b.is_public,
                   (SELECT s.session_token FROM sl_collection_sessions s
                    WHERE s.user_id=b.user_id AND s.game=:game AND s.build_id=b.id
                      AND s.ended_at IS NULL AND s.is_archived=0 ORDER BY s.id DESC LIMIT 1) AS journey_token
            FROM sl_builds_v2 b
            WHERE b.user_id=:owner AND b.game_key=:game AND b.archived_at IS NULL
            ORDER BY b.updated_at DESC, b.id DESC
        """), {'owner': request.web_user.id, 'game': GAME_KEY}).mappings().all()
    context, _ = catalog_context('weapons', section='journeys')
    return render(request, 'questlog_web/convergence_saved_builds.html', {
        **context, 'web_user': request.web_user, 'label': 'Saved builds',
        'builds': rows, 'release': BUILD_RELEASE,
    })


@require_GET
@never_cache
@web_login_required
def saved_build(request, token):
    with get_db_session() as db:
        row = db.execute(text("""
            SELECT schema_version, catalog_release_id, payload_json FROM sl_builds_v2
            WHERE user_id=:owner AND game_key=:game AND share_token=:token AND archived_at IS NULL
        """), {'owner': request.web_user.id, 'game': GAME_KEY, 'token': token}).mappings().first()
    if row is None:
        raise Http404('Unknown Convergence build')
    if row['schema_version'] != 1 or row['catalog_release_id'] != BUILD_RELEASE:
        return JsonResponse({'error': 'This build uses a different Convergence release.'}, status=409)
    try:
        params = json.loads(row['payload_json'])
    except (TypeError, ValueError):
        params = None
    form = CalculatorForm(params if isinstance(params, dict) else None)
    if not form.is_valid() or set(params) - form.fields.keys():
        return JsonResponse({'error': 'The saved build could not be loaded.'}, status=409)
    from .planner import builder_url
    return redirect(builder_url({'edit': token}))


@require_GET
@never_cache
@web_login_required
def build_history(request, token):
    with get_db_session() as db:
        build = owner_build(db, request.web_user.id, token)
        if not build:
            raise Http404('Unknown Convergence build')
        revisions = db.execute(text("""
            SELECT revision_number, name, created_at, payload_json FROM sl_build_revisions
            WHERE build_id=:id AND catalog_release_id=:release ORDER BY revision_number DESC LIMIT 100
        """), {'id': build['id'], 'release': BUILD_RELEASE}).mappings().all()
    context, _ = catalog_context('weapons', section='journeys')
    links = []
    for row in revisions:
        query = urlencode({'calculate': 1, **json.loads(row['payload_json'])})
        links.append((row, f"{route('questlog_web_convergence_calculator')}?{query}"))
    return render(request, 'questlog_web/convergence_build_history.html', {
        **context, 'web_user': request.web_user, 'label': f"{build['name']} · Build history", 'links': links,
    })


@require_GET
@never_cache
@add_web_user_context
def shared_build(request, token):
    with get_db_session() as db:
        row = db.execute(select(BUILD_TABLE).where(
            BUILD_TABLE.c.game_key == GAME_KEY, BUILD_TABLE.c.is_public == 1,
            BUILD_TABLE.c.share_token == token, BUILD_TABLE.c.archived_at.is_(None),
            BUILD_TABLE.c.schema_version == 1, BUILD_TABLE.c.catalog_release_id == BUILD_RELEASE,
        )).mappings().first()
    if not row:
        raise Http404('Unknown Convergence build')
    params = json.loads(row['payload_json'])
    form = CalculatorForm(params)
    if not form.is_valid():
        raise Http404('Unknown Convergence build')
    context, _ = catalog_context('weapons', section='journeys')
    return render(request, 'questlog_web/convergence_shared_build.html', {
        **context, 'web_user': request.web_user, 'label': row['name'], 'loadout': loadout_summary(form.cleaned_data),
        'calculator_url': f"{route('questlog_web_convergence_calculator')}?{urlencode({'calculate': 1, **params})}",
    })


@require_POST
@csrf_protect
@never_cache
@web_login_required
def start_journey(request, token):
    denied = require_verified(request)
    if denied is not None:
        return denied
    owner = {'owner': request.web_user.id, 'game': GAME_KEY}
    with get_db_session() as db:
        builds = BUILD_TABLE.c
        build = db.execute(select(builds.id, builds.name, builds.catalog_release_id,
                                  builds.schema_version, builds.payload_json).where(
            builds.user_id == owner['owner'], builds.game_key == GAME_KEY,
            builds.share_token == token, builds.archived_at.is_(None),
        ).with_for_update()).mappings().first()
        if build is None:
            raise Http404('Unknown Convergence build')
        active = db.execute(text("""
            SELECT session_token FROM sl_collection_sessions
            WHERE user_id=:owner AND game=:game AND build_id=:build
              AND ended_at IS NULL AND is_archived=0
            ORDER BY id DESC LIMIT 1
        """), {**owner, 'build': build['id']}).scalar()
        if active:
            return redirect('questlog_web_convergence_journey', token=active)
        if build['schema_version'] != 1 or build['catalog_release_id'] != BUILD_RELEASE:
            return JsonResponse({'error': 'This build uses a different Convergence release.'}, status=409)
        try:
            params = json.loads(build['payload_json'])
        except (ValueError, TypeError):
            params = None
        form = CalculatorForm(params if isinstance(params, dict) else None)
        if not form.is_valid():
            return JsonResponse({'error': 'The saved build could not be loaded.'}, status=409)
        run_token = secrets.token_urlsafe(18)
        now = int(time.time())
        run = db.execute(text("""
            INSERT INTO sl_collection_sessions
                (build_id, game, user_id, build_name, started_at, session_token, session_type,
                 game_mode, timing_mode, is_public, spoiler_mode)
            VALUES (:build, :game, :owner, :name, :now, :token, 'run', 'mod', 'manual', 0, 'region')
        """), {**owner, 'build': build['id'], 'name': build['name'], 'now': now, 'token': run_token})
        run_id = run.lastrowid
        snapshot = {'catalog_release_id': BUILD_RELEASE, 'schema_version': 1, 'world_sha256': WORLD_SHA256,
                    'calculator': form.cleaned_data}
        db.execute(text("""
            INSERT INTO sl_run_build_snapshots
                (session_id, game_key, build_id, build_version, payload_json, captured_at)
            VALUES (:session, :game, :build, NULL, :payload, :now)
        """), {'session': run_id, 'game': GAME_KEY, 'build': build['id'],
               'payload': json.dumps(snapshot, sort_keys=True), 'now': now})
        db.commit()
    return redirect('questlog_web_convergence_journey', token=run_token)


@require_GET
@never_cache
@web_login_required
def journey(request, token):
    with get_db_session() as db:
        row = db.execute(text("""
            SELECT s.id, s.build_name, s.started_at, s.ended_at, s.is_paused, s.timing_mode, s.is_public, p.payload_json
            FROM sl_collection_sessions s JOIN sl_run_build_snapshots p
              ON p.session_id=s.id AND p.game_key=s.game AND p.build_id=s.build_id
            WHERE s.session_token=:token AND s.user_id=:owner AND s.game=:game AND s.is_archived=0
        """), {'token': token, 'owner': request.web_user.id, 'game': GAME_KEY}).mappings().first()
        cleared = set(db.execute(text("""
            SELECT boss_key FROM sl_session_bosses
            WHERE session_id=:session AND game=:game AND is_defeated=1
        """), {'session': row['id'], 'game': GAME_KEY}).scalars()) if row else set()
        if row:
            builds = db.execute(text("""
                SELECT name, share_token FROM sl_builds_v2 WHERE user_id=:owner AND game_key=:game
                  AND catalog_release_id=:release AND schema_version=1 AND archived_at IS NULL
                ORDER BY name
            """), {'owner': request.web_user.id, 'game': GAME_KEY, 'release': BUILD_RELEASE}).mappings().all()
            segments = db.execute(text("""
                SELECT build_id, build_version, payload_json, starts_at, ends_at FROM sl_run_build_segments
                WHERE session_id=:id AND game_key=:game ORDER BY id DESC LIMIT 30
            """), {'id': row['id'], 'game': GAME_KEY}).mappings().all()
    if row is None:
        raise Http404('Unknown Convergence Journey')
    try:
        snapshot = json.loads(row['payload_json'])
    except (ValueError, TypeError):
        snapshot = None
    if not isinstance(snapshot, dict):
        return JsonResponse({'error': 'The saved Journey could not be loaded.'}, status=409)
    calculator_link = ''
    current = snapshot.get('catalog_release_id') == BUILD_RELEASE and snapshot.get('schema_version') == 1
    if current:
        form = CalculatorForm(snapshot.get('calculator'))
        if form.is_valid():
            query = urlencode({'calculate': 1, **{key: value for key, value in form.cleaned_data.items() if value is not None}})
            calculator_link = f"{route('questlog_web_convergence_calculator')}?{query}"
    compatible = current and snapshot.get('world_sha256') in JOURNEY_WORLD_HASHES
    goals = snapshot.get('goals', [])
    boss_profiles = world_data()['bosses']
    segment_links = []
    for segment in segments:
        payload = json.loads(segment['payload_json'])
        if payload.get('catalog_release_id') == BUILD_RELEASE and payload.get('calculator'):
            query = urlencode({'calculate': 1, **payload['calculator']})
            segment_links.append((payload['name'], segment['build_version'],
                                  f"{route('questlog_web_convergence_calculator')}?{query}"))
    context, _ = catalog_context('weapons', section='journeys')
    return render(request, 'questlog_web/convergence_journey.html', {
        **context, 'web_user': request.web_user, 'label': row['build_name'],
        'journey': row, 'calculator_link': calculator_link,
        'version': str(snapshot.get('catalog_release_id', '')).partition(':')[0],
        'token': token,
        'can_manage': compatible and row['timing_mode'] == 'manual' and request.web_user.email_verified,
        'builds': builds, 'build_segments': segment_links,
        'goals': [(key, boss_profiles[key], key in cleared) for key in goals if key in boss_profiles],
        'bosses': [(key, boss, key in cleared) for key, boss in sorted(
            boss_profiles.items(), key=lambda pair: (pair[1]['name'].casefold(), pair[0])
        )] if compatible else (),
        'can_mark': compatible and not row['ended_at'] and request.web_user.email_verified,
    })


@require_POST
@csrf_protect
@never_cache
@web_login_required
def journey_lifecycle(request, token):
    denied = require_verified(request)
    if denied is not None:
        return denied
    action = request.POST.get('action')
    if action not in ('pause', 'resume', 'finish', 'archive', 'share', 'unshare', 'plan', 'build'):
        return JsonResponse({'error': 'Choose a Journey action.'}, status=400)
    with get_db_session() as db:
        runs = JOURNEY_TABLE.c
        row = db.execute(select(JOURNEY_TABLE).where(
            runs.session_token == token, runs.user_id == request.web_user.id, runs.game == GAME_KEY,
            runs.timing_mode == 'manual',
        ).with_for_update()).mappings().first()
        if not row or row['is_archived']:
            raise Http404('Unknown Convergence Journey')
        params = {'id': row['id'], 'game': GAME_KEY}
        snapshot = json.loads(db.execute(text("""
            SELECT payload_json FROM sl_run_build_snapshots WHERE session_id=:id AND game_key=:game
        """), params).scalar() or '{}')
        if (snapshot.get('catalog_release_id') != BUILD_RELEASE or snapshot.get('schema_version') != 1
                or snapshot.get('world_sha256') not in JOURNEY_WORLD_HASHES):
            return JsonResponse({'error': 'This Journey uses a different Convergence release.'}, status=409)
        now = int(time.time())
        if action == 'archive':
            if not row['ended_at']:
                return JsonResponse({'error': 'Finish the Journey before archiving it.'}, status=409)
            values = {'is_archived': 1, 'is_public': 0}
        elif action in ('share', 'unshare'):
            values = {'is_public': int(action == 'share')}
        elif row['ended_at']:
            if action == 'finish':
                return redirect('questlog_web_convergence_journey', token=token)
            return JsonResponse({'error': 'This Journey has ended.'}, status=409)
        elif action == 'finish':
            db.execute(text("""
                UPDATE sl_run_build_segments SET ends_at=:now
                WHERE session_id=:id AND game_key=:game AND ends_at IS NULL
            """), {**params, 'now': now})
            values = {'ended_at': now, 'is_paused': 0, 'session_paused_at': None}
        elif action == 'pause':
            values = {'is_paused': 1, 'session_paused_at': row['session_paused_at'] or now}
        elif action == 'resume':
            values = {'is_paused': 0, 'session_paused_at': None}
        elif action == 'plan':
            goals = request.POST.getlist('goal')
            if len(goals) > 25 or len(set(goals)) != len(goals) or any(
                    key not in world_data()['bosses'] for key in goals):
                return JsonResponse({'error': 'Choose up to 25 distinct Convergence bosses.'}, status=400)
            snapshot['goals'] = goals
            db.execute(text("""
                UPDATE sl_run_build_snapshots SET payload_json=:payload WHERE session_id=:id AND game_key=:game
            """), {**params, 'payload': json.dumps(snapshot, sort_keys=True)})
            values = {}
        else:
            build = owner_build(db, request.web_user.id, request.POST.get('build', ''), lock=True)
            if not build or build['catalog_release_id'] != BUILD_RELEASE or build['schema_version'] != 1:
                raise Http404('Unknown Convergence build')
            form = CalculatorForm(json.loads(build['payload_json']))
            if not form.is_valid():
                return JsonResponse({'error': 'The selected build could not be loaded.'}, status=409)
            revision = current_revision(db, build['id']) or None
            latest = db.execute(text("""
                SELECT build_id, build_version FROM sl_run_build_segments
                WHERE session_id=:id AND game_key=:game AND ends_at IS NULL
            """), params).first()
            if latest and tuple(latest) == (build['id'], revision):
                return redirect('questlog_web_convergence_journey', token=token)
            db.execute(text("""
                UPDATE sl_run_build_segments SET ends_at=:now
                WHERE session_id=:id AND game_key=:game AND ends_at IS NULL
            """), {**params, 'now': now})
            payload = {'name': build['name'], 'catalog_release_id': BUILD_RELEASE,
                       'calculator': json.loads(build['payload_json'])}
            db.execute(text("""
                INSERT INTO sl_run_build_segments
                    (session_id,game_key,build_id,build_version,payload_json,capture_source,starts_at)
                VALUES (:id,:game,:build,:version,:payload,'build_swap',:now)
            """), {**params, 'build': build['id'], 'version': revision,
                   'payload': json.dumps(payload, sort_keys=True), 'now': now})
            values = {}
        if values:
            db.execute(update(JOURNEY_TABLE).where(runs.id == row['id']).values(**values))
        db.commit()
    if action == 'archive':
        return redirect('questlog_web_convergence_saved_builds')
    return redirect('questlog_web_convergence_journey', token=token)


@require_GET
@never_cache
def journey_overlay(request, token):
    with get_db_session() as db:
        row = db.execute(text("""
            SELECT s.id, s.build_name, s.ended_at, s.is_paused,
                   (SELECT COUNT(*) FROM sl_session_bosses b WHERE b.session_id=s.id AND b.game=s.game
                    AND b.is_defeated=1) AS cleared
            FROM sl_collection_sessions s
            WHERE s.session_token=:token AND s.game=:game AND s.is_public=1 AND s.is_archived=0
        """), {'token': token, 'game': GAME_KEY}).mappings().first()
    if not row:
        raise Http404('Unknown Convergence Journey')
    return render(request, 'questlog_web/convergence_journey_overlay.html', {'journey': row})


@require_POST
@csrf_protect
@never_cache
@web_login_required
def mark_journey_boss(request, token):
    denied = require_verified(request)
    if denied is not None:
        return denied
    boss_key, cleared = request.POST.get('boss'), request.POST.get('cleared')
    boss = world_data()['bosses'].get(boss_key)
    if boss is None or cleared not in ('0', '1'):
        return JsonResponse({'error': 'Choose a valid boss and progress state.'}, status=400)
    with get_db_session() as db:
        runs = JOURNEY_TABLE.c
        run_id = db.execute(select(runs.id).where(
            runs.session_token == token, runs.user_id == request.web_user.id, runs.game == GAME_KEY,
            runs.is_archived == 0, runs.ended_at.is_(None),
        ).with_for_update()).scalar()
        if run_id is None:
            raise Http404('Unknown Convergence Journey')
        params = {'session': run_id, 'boss': boss_key, 'game': GAME_KEY}
        raw = db.execute(text("""
            SELECT payload_json FROM sl_run_build_snapshots
            WHERE session_id=:session AND game_key=:game
        """), params).scalar()
        try:
            snapshot = json.loads(raw) if raw else None
        except (TypeError, ValueError):
            snapshot = None
        if (not isinstance(snapshot, dict) or snapshot.get('catalog_release_id') != BUILD_RELEASE
                or snapshot.get('schema_version') != 1 or snapshot.get('world_sha256') not in JOURNEY_WORLD_HASHES):
            return JsonResponse({'error': 'This Journey uses a different Convergence release.'}, status=409)
        prior = db.execute(text("""
            SELECT id FROM sl_session_bosses WHERE session_id=:session AND game=:game AND boss_key=:boss
        """), params).scalar()
        if cleared == '1' and prior is None:
            db.execute(text("""
                INSERT INTO sl_session_bosses
                    (session_id, game, game_mode, boss_key, boss_name, location, region, tier,
                     is_defeated, defeated_at)
                VALUES (:session, :game, 'mod', :boss, :name, '', '', 'boss', 1, :now)
            """), {**params, 'name': boss['name'][:100], 'now': int(time.time())})
        elif prior is not None and cleared == '0':
            db.execute(text("""
                DELETE FROM sl_session_bosses WHERE id=:id AND session_id=:session AND game=:game
            """), {**params, 'id': prior})
        db.commit()
    return redirect('questlog_web_convergence_journey', token=token)


def weapon_sheet(regulation, profile, stats, upgrade):
    from app.questlog_web.soulslike_database_release import _regulation_weapon_ar

    result = _regulation_weapon_ar(regulation, profile, stats, 'convergence', upgrade)
    if buildup := profile.get('innate_status'):
        # Convergence exports fixed native buildup by reinforcement level.
        result['status_buildup'] = dict(buildup[result['upgrade_level']])
    return result


@require_GET
@never_cache
@add_web_user_context
def combat_calculator(request):
    from app.questlog_web.soulslike_database_release import _stance_hits_to_break

    regulation = calculation_data()
    fields = CalculatorForm.base_fields
    initial = {name: field.initial for name, field in fields.items()}
    initial.update(weapon=request.GET.get('weapon', ''), upgrade=0, boss=request.GET.get('boss', ''),
                   boss_cycle=request.GET.get('boss_cycle', 'base'))
    submitted = request.GET.get('calculate') == '1'
    editing = None
    edit_token = request.GET.get('edit', '')
    if edit_token:
        if not request.web_user or len(edit_token) > 100:
            raise Http404('Unknown Convergence build')
        with get_db_session() as db:
            build = owner_build(db, request.web_user.id, edit_token)
            if not build or build['catalog_release_id'] != BUILD_RELEASE or build['schema_version'] != 1:
                raise Http404('Unknown Convergence build')
            revision = current_revision(db, build['id'])
        editing = {'token': edit_token, 'name': build['name'], 'is_public': build['is_public'],
                   'revision': request.GET.get('revision', revision)}
        if not submitted:
            initial.update(json.loads(build['payload_json']))
    if not submitted and not editing and (entry := world_data()['classes'].get(request.GET.get('origin'))):
        initial.update(entry['attributes'], origin=str(entry['id']), **entry['loadout'])
    slot = request.GET.get('slot')
    if not submitted and not editing and slot in LOADOUT_SLOTS:
        initial[slot] = request.GET.get('item', '')
    form = CalculatorForm(request.GET if submitted else None, initial=initial)
    result, resources, profile = None, {}, None
    if submitted and form.is_valid():
        params = form.cleaned_data
        profile = regulation['weapons'].get(str(params.get('weapon')))
        requirements = profile['requirements'] if profile else {}
        unmet = [(STATS[name], requirements.get(key, 0)) for key, name in (
            ('str', 'strength'), ('dex', 'dexterity'), ('int', 'intelligence'),
            ('fai', 'faith'), ('arc', 'arcane')) if params[name] < requirements.get(key, 0)]
        resources = {
            label: regulation['derived_curves'][curve][params[attribute]]
            for label, curve, attribute in (
                ('HP', 'vigor_hp', 'vigor'), ('FP', 'mind_fp', 'mind'),
                ('Stamina', 'endurance_stamina', 'endurance'),
            )
        }
        if not profile:
            result = {'channels': [], 'sorcery': None, 'incantation': None}
        elif unmet:
            result = {'unmet': unmet}
        else:
            upgrade = params['upgrade']
            sheet = weapon_sheet(regulation, profile, params, upgrade)
            scenario = combat_data()
            weapon_profile = scenario['weapons'].get(str(params['weapon']))
            moves = []
            target = world_data()['bosses'].get(params.get('boss', ''))
            cycle = params['boss_cycle']
            scaling = target.get('scaling', {}).get(cycle) if target else None
            scaled_target = {**target, **scaling} if scaling else target
            cycle_label = dict(form.fields['boss_cycle'].choices)[cycle]
            stance_rate = scaling['stance_damage_rate'] if scaling else 1
            shield_crash = None
            if weapon_profile:
                rate = scenario['profiles'][str(weapon_profile['upgrade_profile'])][upgrade]
                for move in scenario['move_sets'][str(weapon_profile['variation'])]:
                    stance = round(weapon_profile['base_stance'] * rate * move['weapon_multiplier'] + move['flat_stance'], 3)
                    hits = _stance_hits_to_break(target['stance'], stance * stance_rate) if target else None
                    moves.append({
                        'label': move['label'], 'stance': stance, 'hits': hits,
                        'physical_motion': move['motion'].get('physical'),
                        **standard_move_damage(move, weapon_profile, sheet, scaled_target, profile["aec_id"]),
                    })
                skill = scenario['shield_crash']
                if params['weapon'] == skill['weapon_id']:
                    shield_crash = shield_crash_result(skill, sheet, scaled_target, weapon_profile['base_stance'] * rate)
            result = {
                'moves': moves, 'boss': target, 'boss_scaling': scaling, 'boss_cycle': cycle_label,
                'shield_crash': shield_crash,
                'ar': sheet['ar'],
                'channels': [(label, sheet['breakdown'][str(index)])
                             for index, label in enumerate(DAMAGE_TYPES) if str(index) in sheet['breakdown']],
                'sorcery': sheet['sorcery_scaling'], 'incantation': sheet['incantation_scaling'],
                'innate': {name.replace('_', ' '): value for name, value in sheet['status_buildup'].items()},
            }
    context, _ = catalog_context('weapons', section='builder')
    summary = loadout_summary(form.cleaned_data) if result else None
    if summary is not None:
        summary['adjusted_resources'] = [
            (label, math.floor(resources[label] * factor))
            for label, factor in summary['resource_multipliers'].items()
        ]
    origin = world_data()['classes'].get(form.cleaned_data.get('origin')) if result else None
    if summary is not None and origin:
        summary['rune_level'] = origin['level'] + sum(form.cleaned_data[attribute] - minimum
                                                      for attribute, minimum in origin['attributes'].items())
    return render(request, 'questlog_web/convergence_calculator.html', {
        **context, 'web_user': request.web_user, 'form': form, 'result': result,
        'loadout': summary, 'loadout_slots': LOADOUT_SLOTS, 'editing': editing,
        'loadout_fields': [form[name] for name in LOADOUT_SLOTS],
        'resources': resources, 'profile': profile,
        'save_params': [(key, value) for key, value in form.cleaned_data.items() if value is not None] if result else (),
    })


CONTACT_CHANNELS = ('physical', 'magic', 'fire', 'lightning', 'holy')


def contact_power(sheet, motion, physical_type):
    return {channel: sheet['raw_breakdown'].get(str(index), 0) * motion[key] / 100
            for index, (key, channel) in enumerate(
                zip(CONTACT_CHANNELS, (physical_type, *CONTACT_CHANNELS[1:]), strict=True)
            )}


def target_contact_damage(power, target, physical_type):
    from app.questlog_web.soulslike_database_release import _boss_normalized_channel_damage

    if not target:
        return None
    defenses = {key: (defense, negation) for key, defense, negation in target['defenses']}
    subtype = defenses.get(physical_type)
    # NpcParam stores the shared physical base separately from its subtype
    # modifier. A zero subtype value leaves the physical base intact.
    if subtype is not None and subtype[0] == 0 and 'standard' in defenses:
        defenses[physical_type] = (defenses['standard'][0], subtype[1])
    if any(channel not in defenses for channel, value in power.items() if value):
        return None
    return sum(_boss_normalized_channel_damage('elden_ring', value, *defenses[channel])
               for channel, value in power.items() if value)


def standard_move_damage(move, weapon, sheet, target, weapon_aec):
    damage_type = move.get('damage_type')
    physical_type = weapon.get('attack_attributes', {}).get(damage_type, damage_type)
    if physical_type not in ('standard', 'slash', 'strike', 'pierce') or move.get('aec_id', weapon_aec) != weapon_aec:
        return {'physical_type': None, 'attack_power': None, 'damage': None}
    power = contact_power(sheet, move['motion'], physical_type)
    damage = target_contact_damage(power, target, physical_type)
    return {'physical_type': physical_type, 'attack_power': round(sum(power.values()), 1),
            'damage': round(damage, 1) if damage is not None else None}


def shield_crash_result(skill, sheet, target, shield_stance):
    physical = skill['physical_type']
    received_rate = target.get('stance_damage_rate', 1) if target else 1
    keys = dict(zip(CONTACT_CHANNELS, ('Phys', 'Mag', 'Fire', 'Thun', 'Dark'), strict=True))

    def estimate(clip, enough_fp):
        windows = []
        total_stance = total_attack = 0
        total_damage = 0 if target else None
        for window in skill['windows'][str(clip)]:
            motion = {channel: window['motion_percent'][key] for channel, key in keys.items()}
            power = contact_power(sheet, motion, physical)
            attack_power = sum(power.values())
            stance = shield_stance * window['stance_multiplier'] * received_rate
            damage = target_contact_damage(power, target, physical)
            total_stance += stance
            total_attack += attack_power
            total_damage = total_damage + damage if total_damage is not None and damage is not None else None
            windows.append({
                'start': round(window['start'], 3), 'attack_power': round(attack_power, 1),
                'stance': round(stance, 3), 'damage': round(damage, 1) if damage is not None else None,
            })
        return {
            'enough_fp': enough_fp, 'windows': windows, 'attack_power': round(total_attack, 1),
            'damage': round(total_damage, 1) if total_damage is not None else None,
            'stance': round(total_stance, 3),
        }

    groups = []
    for route, label in (
        ('left_full', 'Left hand, full charge'), ('both_full', 'Two hands, full charge'),
        ('left_cancel', 'Left hand, early-release finisher'), ('both_cancel', 'Two hands, early-release finisher'),
    ):
        groups.append({'label': label, 'branches': [
            estimate(clip, enough_fp) for clip, enough_fp in zip(skill['routes'][route], (True, False), strict=True)
        ]})
    return {'fp_cost': skill['fp_cost'], 'groups': groups}
