"""Convergence data adapters for QuestLog's shared Elden Ring database."""
from functools import lru_cache
from html import unescape
import re
from urllib.parse import urlencode

from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.utils.html import strip_tags

from app.questlog_web.database_navigation import database_category_groups

from .links import route
from . import views as game

SLUG = 'elden-ring-convergence'
LABEL = 'Elden Ring The Convergence'
SRC_SHA256 = '6061f79f6b4e8986d92f22cc955087f26c32f97d2b3a36857fb9042ddebf7d40'
QUALITY_SHA256 = 'd4b48dc9e26e97909b2ab0886a60bfe0ba0840c51b2c5495f915122938c023f9'
WEAPON_SKILL_SHA256 = 'cb6ef7158293d063d714b9e2cb585d7077820d321300b746e06094643dc86ee5'
INPUT_GLYPH = re.compile(r'<\?keyicon@\d+\?>')
SECTIONS = {
    'classes': ('Starting Classes', 'fa-user', 'Starting attributes, equipment, spells and locations.'),
    'weapons': ('Weapons', 'fa-shield-halved', 'Weapon families, attacks, requirements and affinity calculations.'),
    'armor': ('Armor', 'fa-shirt', 'Equipment weight, damage negation and status resistance.'),
    'talismans': ('Talismans', 'fa-gem', 'Effects, weight and acquisition.'),
    'ashes': ('Ashes of War', 'fa-wand-sparkles', 'Skills and FP costs.'),
    'spells': ('Magic', 'fa-hat-wizard', 'Spell requirements, costs and memory slots.'),
    'goods': ('Items & Goods', 'fa-box-open', 'Consumables, materials and key items.'),
    'shops': ('Shops', 'fa-coins', 'Named goods and equipment listed for sale.'),
    'bosses': ('Bosses', 'fa-skull', 'Encounters, phases, defenses and New Game Plus estimates.'),
    'map': ('World Map', 'fa-map', 'Find pickups and encounters in the Lands Between and Realm of Shadow.'),
    'locations': ('Interior Maps', 'fa-map-location-dot', 'Browse pickups and boss placements on local grids.'),
    'builder': ('Build Planner', 'fa-calculator', 'Calculate and save a Convergence loadout.'),
    'journeys': ('Builds & Journeys', 'fa-route', 'Open your saved builds and continue a Journey.'),
}
ROUTES = {
    'classes': 'questlog_web_convergence_classes', 'bosses': 'questlog_web_convergence_bosses',
    'map': 'questlog_web_convergence_map', 'locations': 'questlog_web_convergence_interiors',
    'journeys': 'questlog_web_convergence_saved_builds',
}
PUBLIC_CATEGORIES = frozenset({'classes', 'weapons', 'armor', 'talismans', 'ashes', 'spells', 'goods', 'shops', 'bosses'})
REQUIREMENT_SHORT = {'strength': 'str', 'dexterity': 'dex', 'intelligence': 'int', 'faith': 'fai', 'arcane': 'arc'}
CHANNELS = ('phy', 'mag', 'fir', 'lit', 'hol')
SLOT_NAMES = ('Head', 'Chest', 'Hands', 'Legs')
HIDDEN_NAME = re.compile(r'^\s*\[(?:error|unused|debug|dummy|test|placeholder)\]', re.I)


@lru_cache(maxsize=1)
def presentation():
    return game.checked_extension('catalog-presentation.json.gz', SRC_SHA256)



def player_text(value):
    value = unescape(value).replace('Examine using <?keyicon@31?>', 'Examine this item in game.')
    return str(strip_tags(INPUT_GLYPH.sub('', value))).strip()


@lru_cache(maxsize=1)
def quality_data():
    return game.checked_extension('catalog-quality.json.gz', QUALITY_SHA256)


@lru_cache(maxsize=1)
def weapon_skills():
    return game.checked_extension('weapon-skills.json.gz', WEAPON_SKILL_SHA256)['skills']


def item_icon(category, identifier):
    from .media import native_icon_url
    if url := native_icon_url(category, identifier):
        return url
    if category == 'spells' and (identifier in spell_runes() or goods_alias(identifier)):
        if url := native_icon_url('goods', identifier):
            return url
    asset = quality_data()['icons'].get(category, {}).get(str(identifier))
    if not asset:
        return ''
    from app.questlog_web.er_err_site_release import map_image_url
    return map_image_url('elden_ring', asset)


def interior_name(map_id):
    return game.world_data()['interior_labels'].get(map_id, f'Area {map_id[1:]}')


def source_category(category):
    return 'skills' if category == 'ashes' else category


@lru_cache(maxsize=None)
def named_records(category):
    """Join public records to English names. Keep internal parameter rows in the downloads."""
    category = source_category(category)
    _, table = (game.CATEGORIES | game.EXTRA_CATEGORIES)[category][:2]
    names = game.world_data()['names'].get(category, {})
    return {
        key: (name, row) for key, row in game.records(table).items()
        if (name := player_text(names.get(key, ''))) and not HIDDEN_NAME.match(name)
    }


def goods_alias(identifier):
    return game.world_data().get('catalog_goods_aliases', {}).get(str(identifier))


def detail_url(category, identifier):
    if category == 'goods' and (alias := goods_alias(identifier)):
        category, identifier = alias['category'], alias['id']
    return route('questlog_web_convergence_detail', args=[source_category(category), identifier])


@lru_cache(maxsize=1)
def boss_markers():
    return {row['boss_key']: row for row in game.world_data()['markers'] if row['kind'] == 'boss'}


@lru_cache(maxsize=1)
def event_rewards():
    rewards = {}
    for row in game.world_data()['event_rewards']:
        category, identifier = row['category'], row['item_id']
        if category == 'goods' and (alias := goods_alias(identifier)):
            category, identifier = alias['category'], alias['id']
        rewards.setdefault((category, identifier), []).append(row)
    return rewards


@lru_cache(maxsize=1)
def public_shops():
    result = {}
    _, shop_items = game.shop_links()
    remnant_listings = game.world_data().get('remnant_shop_listings', {})
    for listing, (category, identifier) in shop_items.items():
        if str(listing) in remnant_listings:
            continue
        match = named_records(category).get(str(identifier))
        if match:
            result[listing] = (category, identifier, match[0])
    return result


@lru_cache(maxsize=1)
def public_shop_listings():
    source, _ = game.shop_links()
    shops = public_shops()
    return {key: [entry for entry in entries if entry[0] in shops] for key, entries in source.items()}


@lru_cache(maxsize=1)
def spell_runes():
    index = {}
    for rune, evidence in game.world_data().get('spell_rune_awards', {}).items():
        for grant in evidence['spells']:
            index.setdefault(grant['spell_id'], []).append(int(rune))
    return index


@lru_cache(maxsize=1)
def starting_loadouts():
    index = {}
    for origin in game.world_data()['classes'].values():
        keys = {(game.EQUIPMENT_SLOTS[slot][1], ident) for slot, ident in origin['loadout'].items()}
        keys.update(('goods', row['id']) for row in origin['items'])
        keys.update(('goods', ident) for ident in origin['event_items'])
        canonical = set()
        for category, ident in keys:
            alias = goods_alias(ident) if category == 'goods' else None
            canonical.add((alias['category'], alias['id']) if alias else (category, ident))
        for key in canonical:
            index.setdefault(key, []).append(origin)
    return index


def rune_map_links(rune):
    world, interiors, _, _ = acquisition('goods', rune)
    return [{'label': 'Show rune pickup', 'url': game.focus_url(row)} for row in world] + [
        {'label': f'Show rune in {interior_name(map_id)}', 'url': url} for map_id, url in interiors
    ]


def acquisition(category, identifier):
    key = (category, identifier)
    markers = game.pickup_index().get(key, ())
    interiors = game.interior_links().get(key, ())
    events = event_rewards().get(key, ())
    shop_index = public_shop_listings()
    shops = shop_index.get(key, ())
    if category == 'spells' and (alias := goods_alias(identifier)) and alias['kind'] == 'spell_goods':
        # ShopLineupParam refers to the inventory record for a learnable spell.
        shops = [*shops, *shop_index.get(('goods', identifier), ())]
    return markers, interiors, events, shops


def shop_conditions(identifier):
    return game.world_data().get('shop_conditions', {}).get(str(identifier), {})


def shop_vendor_label(details):
    if details.get('unlock', {}).get('kind') == 'bell_bearing':
        return 'Twin Maiden Husks (Roundtable Hold)'
    return ', '.join(f"{vendor['name']} ({vendor['area']})" if vendor['area'] else vendor['name']
                     for vendor in details.get('vendors', ()))


def shop_unlock(details):
    if unlock := details.get('unlock'):
        if unlock['kind'] == 'boss_defeat':
            return f"Defeat {unlock['name']}.", [{
                'label': 'Open boss guide',
                'url': route('questlog_web_convergence_boss', args=[unlock['boss_key']]),
            }]
        links = [{'label': 'Convergence Bell Bearing guide', 'url': unlock['source_url']}]
        if str(unlock['id']) in named_records('goods'):
            links.insert(0, {'label': 'Open Bell Bearing details', 'url': detail_url('goods', unlock['id'])})
        return f"Give {unlock['name']} to the Twin Maiden Husks.", links
    return ('Unlock requirement unresolved' if details.get('release_flag') else ''), []


def shop_card(listing):
    details = shop_conditions(listing)
    requirement, links = shop_unlock(details)
    return {
        'source_label': 'Shop listing', 'label': shop_vendor_label(details) or 'Merchant unidentified',
        'description': requirement,
        'price': details.get('rune_price'), 'stock': details.get('stock'),
        'placements': [{'label': 'Open shop listing', 'url': detail_url('shops', listing)}, *links],
    }


def equipment_guide(category, identifier):
    return game.world_data().get('equipment_guides', {}).get(f'{category}:{identifier}')


def bearing_location(identifier):
    return game.world_data().get('bell_bearing_locations', {}).get(str(identifier))


def rune_location(identifier):
    return game.world_data().get('spell_rune_locations', {}).get(str(identifier))


def rune_location_links(location):
    links = [{'label': 'Convergence rune guide', 'url': location['source_url']}]
    if 'class_id' in location:
        links.insert(0, {'label': 'View class starting location', 'url': route(
            'questlog_web_convergence_class', args=[location['class_id']])})
    return links


def crafting_recipes(category, identifier):
    return game.world_data().get('crafting_recipes', {}).get(f'{category}:{identifier}', ())


def crafting_cards(category, identifier):
    return [{
        'source_label': recipe['menu'],
        'label': 'Craft at a Site of Grace' if recipe['menu'] == 'Remnant Crafting' else 'Use the Item Crafting menu',
        'quantity': recipe['quantity'], 'stock': recipe['stock'],
        'placements': [{
            'label': f"{named_records('goods')[str(material['id'])][0]} ×{material['quantity']}",
            'url': detail_url('goods', material['id']),
        } for material in recipe['ingredients']],
    } for recipe in crafting_recipes(category, identifier)]


def merchant_bearing(category, identifier):
    if category == 'goods':
        return game.world_data().get('merchant_bearing_routes', {}).get(str(identifier))
    return None


@lru_cache(maxsize=1)
def quest_interaction_links():
    return {
        game.interior_placement_url(map_id, index): row['requirement']
        for map_id, rows in game.world_data()['interior_placements'].items()
        for index, row in enumerate(rows, start=1)
        if row.get('source') == 'Quest interaction'
    }


def base_weapon(identifier):
    origin = game.world_data()['loadout_catalog']['weapons'].get(str(identifier), {}).get('weapon_origin')
    if origin and 0 < identifier - origin <= 1200 and str(origin) in named_records('weapons'):
        return origin
    return None


def guide_card(guide, note_id):
    if note_id:
        return {'source_label': 'In-game equipment note', 'label': 'Where to find it',
                'description': guide['location'],
                'placements': [{'label': 'Read in-game note', 'url': detail_url('goods', note_id)}]}
    links = [{'label': 'Open Convergence guide', 'url': guide['source_url']}]
    if atlas := guide.get('atlas'):
        links.insert(0, {'label': 'Show wagon area on map',
                         'url': route('questlog_web_convergence_map') + '?' + urlencode({**atlas, 'zoom': 8, 'focus': 1})})
    if guide.get('status') == 'guide_documented_activation_unverified':
        return {'source_label': 'Convergence guide', 'label': guide['location'],
                'description': guide['instructions'], 'placements': links}
    return {'source_label': 'Convergence guide', 'label': 'Where to find it',
            'description': guide['location'], 'placements': links}


def acquisition_cards(category, identifier):
    markers, interiors, events, shops = acquisition(category, identifier)
    rows = [
        {'source_label': ('Inherited map pickup' if row.get('placement_provenance') == 'base_map_fallback'
                          else row['description']), 'label': loot['name'],
         'quantity': loot['quantity'], 'description': row.get('how_to_get', ''),
         'placements': [{'label': 'Show pickup', 'url': game.focus_url(row)}] + (
             [{'label': 'Convergence guide', 'url': row['acquisition_source_url']}]
             if 'acquisition_source_url' in row else [])}
        for row in markers for loot in game.pickup_items(row)
        if (loot['category'], loot['id']) == (category, identifier)
    ]
    gated = game.world_data().get('pickup_requirements', {}).get(f'{category}:{identifier}', {})
    for map_id, url in interiors:
        links = [{'label': 'Show pickup', 'url': url}]
        quest_requirement = quest_interaction_links().get(url)
        requirement = quest_requirement or ''
        if map_id == gated.get('map_id'):
            requirement = gated['requirement']
            if boss_key := gated.get('boss_key'):
                links.append({'label': 'Open boss guide',
                              'url': route('questlog_web_convergence_boss', args=[boss_key])})
            if source_url := gated.get('source_url'):
                links.append({'label': 'Convergence guide', 'url': source_url})
        rows.append({'source_label': 'Quest interaction' if quest_requirement else 'Interior pickup',
                     'label': interior_name(map_id),
                     'description': requirement, 'placements': links})
    for event in events:
        links = [{'label': game.world_data()['bosses'][key]['name'],
                  'url': route('questlog_web_convergence_boss', args=[key])}
                 for key in event.get('boss_keys', ())]
        boss_names = ' / '.join(dict.fromkeys(link['label'] for link in links))
        label = event.get('location') or boss_names or 'Enemy reward'
        description = event['description']
        if (event['map_id'], event.get('event_id'), event.get('lot_id')) == ('m11_00_00_00', 11002900, 11000105):
            description = f"Defeat {boss_names} in {interior_name(event['map_id'])}."
        rows.append({'source_label': event.get('source_label', 'Encounter reward'),
                     'label': label, 'description': description,
                     'quantity': event['quantity'], 'placements': links})
    rows.extend(shop_card(listing) for listing, _ in shops)
    rows.extend(crafting_cards(category, identifier))
    if merchant := merchant_bearing(category, identifier):
        rows.append({
            'source_label': 'Merchant dialogue', 'label': merchant['merchant'],
            'description': f"Talk to {merchant['merchant']} and choose the Bell Bearing option.",
            'quantity': merchant['quantity'],
        })
    if guide := equipment_guide(category, identifier):
        rows.append(guide_card(guide, guide.get('note_id')))
    if category == 'spells':
        for rune in spell_runes().get(identifier, ()):
            name, _ = named_records('goods')[str(rune)]
            location = rune_location(rune)
            rows.append({
                'source_label': 'Learned from a rune', 'label': name,
                'description': location['location'] if location else f'Use {name} to learn this spell.',
                'placements': [{'label': 'Open rune details', 'url': detail_url('goods', rune)},
                               *rune_map_links(rune), *(rune_location_links(location) if location else ())],
            })
    if category == 'goods' and (location := rune_location(identifier)):
        rows.append({'source_label': 'Rune guide', 'label': location['location'],
                     'placements': rune_location_links(location)})
    if category == 'goods' and (location := bearing_location(identifier)):
        rows.append({'source_label': 'Bell Bearing guide', 'label': 'Where to find it',
                     'description': location['location'],
                     'placements': [{'label': 'Convergence Bell Bearing guide', 'url': location['source_url']}]})
    rows.extend({
        'source_label': 'Starting loadout', 'label': origin['name'],
        'placements': [{'label': 'View starting loadout', 'url': route(
            'questlog_web_convergence_class', args=[origin['id']])}],
    } for origin in starting_loadouts().get((category, identifier), ()))
    if not rows and category == 'weapons' and (base := base_weapon(identifier)):
        parent_name = named_records(category)[str(base)][0]
        rows = [{
            **card, 'source_label': 'Base weapon · ' + card['source_label'],
            'description': f"Obtain the base weapon, {parent_name}. " + card.get('description', ''),
            'placements': [{'label': 'Open base weapon', 'url': detail_url(category, base)},
                           *card.get('placements', ())],
            'base_weapon_id': base,
        } for card in acquisition_cards(category, base)]
    return rows


def listing_row(category, identifier, name, raw):
    world = game.world_data()
    caption = player_text(world['descriptions'].get(category, {}).get(str(identifier), ''))
    markers, interiors, events, shops = acquisition(category, identifier)
    map_url = game.focus_url(markers[0]) if markers else interiors[0][1] if interiors else ''
    runes = spell_runes().get(identifier, ()) if category == 'spells' else ()
    rune_map = next((link['url'] for rune in runes for link in rune_map_links(rune)), '')
    class_sources = starting_loadouts().get((category, identifier), ())
    recipes = crafting_recipes(category, identifier)
    rune_guide = rune_location(identifier) if category == 'goods' else None
    bearing_guide = bearing_location(identifier) if category == 'goods' else None
    merchant_route = merchant_bearing(category, identifier)
    gear_guide = equipment_guide(category, identifier)
    location = 'Interior pickup' if interiors and not markers else 'World pickup' if map_url else ''
    if not location:
        location = ('Spell rune' if runes else events[0].get('source_label', 'Defeat reward') if events else 'Shop listing' if shops
                    else 'Starting loadout' if class_sources else recipes[0]['menu'] if recipes
                    else rune_guide['location'] if rune_guide else 'Bell Bearing guide' if bearing_guide
                    else 'Merchant dialogue' if merchant_route else 'Convergence guide' if gear_guide else '')
    if not location and category == 'weapons' and base_weapon(identifier):
        if acquisition_cards(category, identifier):
            location = 'Base weapon acquisition'

    result = {
        'id': identifier, 'name': name, 'detail_url': detail_url(category, identifier),
        'description': caption, 'caption': caption, 'regulation_verified': True,
        'image_url': item_icon(category, identifier),
        'map_url': map_url or rune_map, 'location_verified': bool(map_url or rune_map),
        'has_player_acquisition': bool(map_url or events or shops or runes or class_sources or recipes
                                       or rune_guide or bearing_guide or merchant_route or gear_guide or location),
        'location_summary': location,
    }
    if category == 'weapons':
        from app.questlog_web.soulslike_database_release import _BOSS_WEAPON_TYPE_LABELS
        profile = game.calculation_data()['weapons'].get(str(identifier), {})
        native_type = presentation()['weapons'].get(str(identifier), {}).get('type')
        result.update(type=_BOSS_WEAPON_TYPE_LABELS.get(native_type, 'Weapon'),
                      damage=dict(zip(CHANNELS, raw[1:6], strict=True)), weight=raw[6],
                      requirements=dict(zip(REQUIREMENT_SHORT.values(), raw[7:], strict=True)),
                      max_upgrade=profile.get('max_upgrade'), lore_description=caption)
    elif category == 'armor':
        profile = world['loadout_catalog']['armor'].get(str(identifier), {})
        slot = profile.get('slot', -1)
        result.update(presentation()['armor'].get(str(identifier), {}), weight=raw[1],
                      type=SLOT_NAMES[slot] if 0 <= slot < len(SLOT_NAMES) else 'Armor')
    elif category == 'talismans':
        result.update(weight=raw[1], effect=caption)
    elif category == 'spells':
        result.update(type='Magic', fp_cost=raw[1], stamina_cost=raw[2], slots=raw[3],
                      requirements=dict(zip(('int', 'fai', 'arc'), raw[4:], strict=True)))
    elif category == 'skills':
        result.update(fp_costs=[{'input': button, 'cost': cost}
                               for button, cost in zip(('L2', 'R1', 'R2'), raw[2:], strict=True) if cost > 0])
    else:
        kind = 'Spirit Ash' if str(identifier) in world.get('spirit_upgrades', {}) else 'Item'
        result.update(kind=kind, sell_value=raw[1], fp_cost=raw[2])
    return result


@lru_cache(maxsize=None)
def catalog_rows(category):
    world = game.world_data()
    if category == 'classes':
        rows = [{'id': row['id'], 'name': row['name'], 'level': row['level'], **row['attributes'],
                 'detail_url': route('questlog_web_convergence_class', args=[row['id']])}
                for row in world['classes'].values()]
    elif category == 'bosses':
        rows = []
        for key, row in world['bosses'].items():
            marker = boss_markers().get(key)
            phase = row.get('phase')
            interior = next(iter(game.interior_links().get(('boss', key), ())), None)
            map_url = game.focus_url(marker) if marker else interior[1] if interior else ''
            rows.append({'key': key, 'name': row['name'], 'tier': 'boss',
                         'tier_label': f'Phase {phase}' if phase else 'Boss',
                         'detail_url': route('questlog_web_convergence_boss', args=[key]),
                         'map_url': map_url,
                         'location': 'Show encounter placement' if map_url else '',
                         'combat_verified': True, 'combat': {
                             'hp': row['base_hp'], 'stance': row['stance'],
                             'damage_negation': {field: value for field, _, value in row['defenses']},
                             'status_resistance': dict(row['resistances']),
                         }})
    elif category == 'shops':
        rows = [{'id': int(key), 'name': name, 'kind': SECTIONS['ashes' if source == 'skills' else source][0],
                 'price': shop_conditions(key).get('rune_price'),
                 'merchant': shop_vendor_label(shop_conditions(key)),
                 'detail_url': detail_url('shops', key)}
                for key, (source, _, name) in public_shops().items()]
    else:
        source = source_category(category)
        rows = []
        for key, (name, raw) in named_records(source).items():
            if source == 'goods' and goods_alias(key):
                continue
            if source == 'weapons':
                # Affinity children remain reachable from their family detail and by direct ID.
                origin = world['loadout_catalog']['weapons'].get(key, {}).get('weapon_origin')
                if origin and str(origin) != key and str(origin) in named_records(source):
                    continue
            rows.append(listing_row(source, int(key), name, raw))
    return sorted(rows, key=lambda row: row['name'].casefold())


def builder_link(fields=None):
    from .planner import builder_url
    return builder_url(fields)


def path_for(key):
    if key == 'builder':
        return builder_link()
    if key == 'overview':
        return route('questlog_web_database_convergence')
    if key in ROUTES:
        return route(ROUTES[key])
    return route('questlog_web_convergence_category', args=[source_category(key)])


def theme_context(category):
    from app.questlog_web.soulslike_database_release import _SOULSLIKE_DATABASE_GAME_OPTIONS
    base = path_for('overview')
    navigation = [{'key': 'overview', 'label': 'Overview', 'href': base}]
    navigation.extend({'key': key, 'label': fields[0], 'href': path_for(key)} for key, fields in SECTIONS.items())
    return {
        'database_game': game.GAME_KEY, 'database_game_label': LABEL, 'database_slug': SLUG,
        'database_category': category, 'database_base_url': base, 'database_category_prefix': base + '?category=',
        'database_home_url': route('questlog_web_soulslike_convergence'), 'database_builder_url': path_for('builder'),
        'database_game_options': _SOULSLIKE_DATABASE_GAME_OPTIONS,
        'database_categories': navigation, 'database_category_groups': database_category_groups(navigation, category),
        'database_snapshot_ready': True, 'regulation_version': game.CONVERGENCE_VERSION,
        'database_summary': SECTIONS[category][2] if category in SECTIONS else
                            'Explore Convergence equipment, starting classes, maps, and boss encounters.',
    }


def database(request, category=None):
    category = category or request.GET.get('category') or 'overview'
    category = 'ashes' if category == 'skills' else category
    if category not in PUBLIC_CATEGORIES | {'overview'}:
        raise Http404('Unknown Convergence category')
    if 'id' in request.GET and category in PUBLIC_CATEGORIES - {'classes', 'bosses'}:
        identifier, valid = game.record_id(request, 'id')
        source = source_category(category)
        entries = public_shops() if source == 'shops' else named_records(source)
        if not valid or not identifier or (int(identifier) if source == 'shops' else identifier) not in entries:
            raise Http404('Unknown Convergence catalog entry')
        return redirect(detail_url(source, identifier))
    if request.GET.get('format') == 'json' and category in PUBLIC_CATEGORIES:
        return JsonResponse({'game': game.GAME_KEY, 'version': game.CONVERGENCE_VERSION,
                             'aow' if category == 'ashes' else category: catalog_rows(category)})
    context = theme_context(category)
    if category == 'overview':
        context['database_weapon_catalog_url'] = path_for('weapons') + '?format=json'
        context['database_sections'] = [
            {'key': key, 'label': label, 'icon': icon, 'description': description, 'href': path_for(key),
             'count': len(catalog_rows(key)) if key in PUBLIC_CATEGORIES else None}
            for key, (label, icon, description) in SECTIONS.items()
        ]
    else:
        context['database_catalog_url'] = path_for(category) + '?format=json'
    return render(request, 'questlog_web/soulslike_database.html', {
        **context, 'web_user': request.web_user, 'active_page': 'soulslike_database',
    })


def weapon_context(request, identifier, item, acquisition_rows):
    from app.questlog_web.soulslike_database_release import _variant_scaling_at_level
    regulation = game.calculation_data()
    profiles = regulation['weapons']
    stats = {key: max(1, min(99, int(value))) if re.fullmatch(r'[0-9]{1,3}', value) else 10
             for key in REQUIREMENT_SHORT
             for value in [request.GET.get(key, '10')]}
    current = profiles.get(str(identifier))
    levels = range(current['max_upgrade'] + 1) if current else ()
    upgrade_text = request.GET.get('upgrade', '0')
    selected = int(upgrade_text) if re.fullmatch(r'[0-9]{1,2}', upgrade_text) else 0
    upgrade = min(selected, levels.stop - 1) if levels else 0
    variants = [(candidate, name) for candidate, name in game.weapon_affinities(identifier)
                if str(candidate) in named_records('weapons')]
    rows = []
    for candidate, name in (variants or [(identifier, item['name'])]) if current else ():
        profile = profiles[str(candidate)]
        result = game.weapon_sheet(regulation, profile, stats, upgrade)
        scaling = _variant_scaling_at_level(regulation, profile, 'convergence', result['upgrade_level'])
        channels = {label: result['breakdown'][str(index)] for index, label in enumerate(game.DAMAGE_TYPES)
                    if str(index) in result['breakdown']}
        rows.append({
            'affinity': name, 'affinity_label': name, 'ar': result['ar'], 'ar_breakdown': channels,
            'weight': profile['weight'], 'max_upgrade': result['max_upgrade'], 'upgrade_level': result['upgrade_level'],
            'status_buildup': [{'label': key.replace('_', ' ').title(), 'value': val}
                               for key, val in result['status_buildup'].items()],
            'sorcery_scaling': result['sorcery_scaling'], 'incantation_scaling': result['incantation_scaling'],
            'selected_scaling': scaling['grades'],
            'requirements': profile['requirements'], 'requirements_met': result['requirements_met'],
            'attack_progression': [{'type': label, 'base': profile['attack'].get(str(index), 0),
                                    'selected': channels[label]}
                                   for index, label in enumerate(game.DAMAGE_TYPES) if label in channels],
        })
    return {**theme_context('weapons'), 'web_user': request.web_user, 'active_page': 'soulslike_database',
            'weapon_icon_url': item['image_url'], 'weapon_name': item['name'], 'weapon_description': item['description'], 'weapon_class': item['type'],
            'weapon_native_skill': {'name': weapon_skills().get(str(identifier)), 'fp_cost': None},
            'weapon_guard': presentation()['weapons'].get(str(identifier), {}).get('guard'),
            'weapon_calculation_warnings': [] if rows else ['Attack rating is unavailable for this weapon.'],
            'weapon_upgrade_levels': levels, 'weapon_upgrade_level': upgrade, 'affinity_rows': rows,
            'weapon_is_fixed': len(rows) == 1, 'calculator_stats': stats, 'weapon_has_calculation': bool(rows),
            'weapon_acquisition': acquisition_rows, 'weapon_map_url': item['map_url'],
            'weapon_builder_url': builder_link({'weapon': identifier})}


def spell_context(item, identifier, cards):
    combat = game.combat_data()
    contacts = [
        {'label': f"{effect['type']} {effect['slot']}", 'stance_damage': hit['flat_stance'],
         'weapon_multiplier': hit['weapon_multiplier'], 'repeatable': hit.get('repeatable'),
         'attack_power': hit.get('attack_power', {}),
         'motion': {channel: hit['motion'].get(channel) for channel in hit.get('attack_power', {})}}
        for effect in combat['spells'].get(str(identifier), ())
        for hit in effect['contacts']
        if hit['source_id'] > 0 and (hit['flat_stance'] or hit['weapon_multiplier'] or hit.get('attack_power'))
    ]
    requirements = item['requirements']
    return {
        'spell': {
            **item, 'spell_type': item['type'], 'slots_required': item['slots'],
            'int_requirement': requirements['int'], 'fai_requirement': requirements['fai'],
            'arc_requirement': requirements['arc'], 'combat_profile_rows': contacts,
            'active_effect': combat.get('spell_effects', {}).get(str(identifier)),
            'show_acquisition_routes': True, 'acquisition_routes': cards,
            'regulation_version': game.CONVERGENCE_VERSION, 'regulation_id': identifier,
        },
        'spell_game_name': LABEL,
        'spell_back_url': path_for('spells'),
        'spell_builder_url': builder_link({'slot': 'spell1', 'item': identifier}),
        'spell_contact_components': True,
        'spell_attack_power_components': any(row['attack_power'] for row in contacts),
        'spell_scaling_note': (
            'Match the catalyst affinity to the spell’s damage type. For dual-stat catalysts, '
            'spell scaling caps at 50 in each scaling attribute.'
        ) if any(row['attack_power'] for row in contacts) else '',
        'spell_accent': 'text-sky-300',
        'spell_border': 'border-sky-900/50',
        'active_page': 'soulslike_database',
    }


def detail(request, category, identifier):
    category = source_category(category)
    if category == 'goods' and goods_alias(identifier):
        return redirect(detail_url(category, identifier))
    label, table, fields = (game.CATEGORIES | game.EXTRA_CATEGORIES).get(category, (None, None, None))
    if table is None:
        raise Http404('Unknown Convergence category')
    if category == 'shops':
        remnant_item = game.world_data().get('remnant_shop_listings', {}).get(str(identifier))
        if remnant_item:
            return redirect(detail_url(*remnant_item))
        entry = public_shops().get(identifier)
        if entry is None:
            raise Http404('Unknown Convergence shop listing')
        source, item_id, name = entry
        details = shop_conditions(identifier)
        price = details.get('rune_price')
        facts = [('Merchant', shop_vendor_label(details) or 'Unidentified')]
        requirement, links = shop_unlock(details)
        if requirement:
            facts.append(('Unlock requirement', requirement))
        if details.get('stock', -1) >= 0:
            facts.append(('Stock', details['stock']))
        item = {'name': name, 'kind': 'Shop listing', 'hide_map_panel': True, 'caption': '',
                'description': f'{price} runes' if price is not None else '',
                'detail_facts': facts,
                'convergence_acquisitions': [{'source_label': 'Unlock requirement', 'label': requirement,
                                             'placements': links}] if links else (),
                'related_url': detail_url(source, item_id), 'related_label': 'Open item details'}
    else:
        entry = named_records(category).get(str(identifier))
        if entry is None:
            raise Http404('Unknown Convergence catalog entry')
        name, raw = entry
        item = listing_row(category, identifier, name, raw)
        if category == 'goods' and (note := game.world_data().get('class_equipment_notes', {}).get(str(identifier))):
            item['caption'] = player_text(note)
        cards = acquisition_cards(category, identifier)
        if category == 'weapons':
            context = weapon_context(request, identifier, item, cards)
            return render(request, 'questlog_web/soulslike_weapon_detail.html', context)
        if category == 'spells':
            return render(request, 'soulslike/spell_detail.html', {
                **spell_context(item, identifier, cards), 'web_user': request.web_user,
            })
        item.update(kind=item.get('type', item.get('kind', label)), hide_map_panel=True,
                    acquisition_map_url=item['map_url'], description=item['caption'])
        if category in ('armor', 'talismans'):
            item[category.removesuffix('s') + '_acquisition_rows'] = cards
            if category == 'armor' and item['type'] in SLOT_NAMES:
                item['slot'] = item['type']
                slot = tuple(game.ARMOR_SLOTS)[SLOT_NAMES.index(item['type'])]
            else:
                slot = 'talisman1' if category == 'talismans' else ''
            if slot:
                item.update(related_url=builder_link({'slot': slot, 'item': identifier}),
                            related_label='Use in Build Planner')
        else:
            item['convergence_acquisitions'] = cards
            item['detail_facts'] = list(zip(fields, raw[1:], strict=True))
            if category == 'goods':
                spirit_steps = game.world_data().get('spirit_upgrades', {}).get(str(identifier), ())
                if spirit_steps:
                    item['spirit_upgrade_steps'] = [{
                        **step, 'materials': [{
                            'name': named_records('goods')[str(material['id'])][0],
                            'quantity': material['quantity'], 'url': detail_url('goods', material['id']),
                        } for material in step['ingredients']],
                    } for step in spirit_steps]
                rune = game.world_data().get('spell_rune_awards', {}).get(str(identifier))
                if rune:
                    spell_names = game.world_data()['names']['spells']
                    item['learned_spells'] = [
                        {'name': spell_names[str(grant['spell_id'])], 'url': detail_url('spells', grant['spell_id'])}
                        for grant in rune['spells']
                    ]
    key = 'ashes' if category == 'skills' else category
    return render(request, 'questlog_web/er_err_catalog_detail.html', {
        **theme_context(key), 'web_user': request.web_user, 'active_page': 'soulslike_database',
        'entity_type': category, 'entity_label': label, 'item': item,
        'entity_category_url': path_for(key),
    })
