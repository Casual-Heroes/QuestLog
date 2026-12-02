"""Public No Rest for the Wicked catalogue pages.

These views expose only facts from a snapshot that passed the NRFTW importer.
Imported descriptions are intentionally not rendered, and all relationships
use stable decimal string IDs rather than display names.
"""

from collections import Counter
import json
import re
import secrets
import time
from urllib.parse import urlencode

from django.core.paginator import Paginator
from django.http import Http404, HttpResponsePermanentRedirect, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils.html import strip_tags
from django.utils.text import slugify
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods
from django_ratelimit.decorators import ratelimit
from sqlalchemy import text

from app.public_errors import PublicInputError
from app.db import get_db_session
from app.questlog_web.helpers import (
    add_web_user_context,
    safe_int,
    sanitize_text,
    web_verified_required,
)
from app.questlog_web.database_navigation import database_category_groups
from .releases import (
    active_artifact,
    active_release,
    installed_releases,
    item_name,
    localized_text,
    load_dataset,
    load_release_dataset,
    load_action_index,
    release_lifecycle,
    release_summary,
    valid_item_id,
)
from .calculator import (
    calculation_profile,
    calculate_build,
    equipment_requirements,
    resistance_reduction,
)
from app.questlog_web.soulslike_games import get_soulslike_game
from app.questlog_web.soulslike_run_snapshots import advance_active_run_build_segments
from app.questlog_web.views_pages import render_soulslike_live_game


CATEGORY_ORDER = (
    'weapon',
    'shield',
    'armor',
    'trinket',
    'quiver',
    'consumable',
    'ingredient',
    'resource',
    'refined_resource',
    'recipe',
    'tool',
    'housing',
    'custom',
    'unknown',
)

STAT_LABELS = {
    0: 'Damage',
    1: 'Poise',
    2: 'Stamina cost',
    3: 'Focus gain',
    4: 'Weight',
    5: 'Durability',
    10: 'Stagger',
    11: 'Critical chance',
    12: 'Critical damage',
}

NRFTW_BUILD_GAME_KEY = 'no_rest_for_the_wicked'
NRFTW_DATABASE_PATH = '/soulslike/database/'
NRFTW_BUILD_SCHEMA_VERSION = 8
NRFTW_BUILD_TAGS = {'pve', 'boss', 'crucible', 'co_op', 'exploration'}


@ensure_csrf_cookie
@add_web_user_context
def soulslike_nrftw_home(request):
    """No Rest for the Wicked destination using the shared game-home UI."""
    return render_soulslike_live_game(request, 'nrftw')
NRFTW_CHARACTER_ATTRIBUTES = (
    'health', 'stamina', 'strength', 'dexterity',
    'intelligence', 'faith', 'focus', 'equip_load',
)
NRFTW_ARMOR_SLOTS = ('helm', 'body', 'gloves', 'legs')
NRFTW_ARMOR_TYPE_SLOTS = {1: 'helm', 2: 'body', 3: 'legs', 4: 'gloves'}
NRFTW_ARMOR_WEIGHT_CLASSES = {1: 'Cloth', 2: 'Leather', 3: 'Mesh', 4: 'Plate'}
NRFTW_SHIELD_TYPES = {31: 'Small Shield', 33: 'Medium Shield', 34: 'Greatshield'}
NRFTW_WEAPON_RUNE_SLOTS = 4
NRFTW_RING_ROLL_STATS = {
    'fire_damage_taken',
    'cold_damage_taken',
    'lightning_damage_taken',
    'plague_damage_taken',
    'durability',
}
NRFTW_GEM_CONTEXTS = {
    0: 'Weapon',
    1: 'Shield',
    2: 'Quiver',
    3: 'Body Armor',
    4: 'Helmet',
    5: 'Leg Armor',
    6: 'Gloves',
}
NRFTW_GEM_BUILD_TARGETS = {
    'weapon_0': 0, 'shield_0': 1,
    'weapon_1': 0, 'shield_1': 1,
    'weapon_2': 0, 'shield_2': 1,
    'armor_body': 3, 'armor_helm': 4,
    'armor_legs': 5, 'armor_gloves': 6,
}
NRFTW_EQUIPMENT_RARITIES = ('common', 'rare', 'plagued', 'unique')
NRFTW_GEM_SLOTS_BY_RARITY = {
    'common': 4,
    'rare': 1,
    'plagued': 1,
    'unique': 1,
}
NRFTW_RARITY_FALLBACKS = (
    {
        'key': 'common', 'label': 'Common', 'gem_slots': 4,
        'enchantment_min': 0, 'enchantment_max': 0,
        'tradeoff_min': 0, 'tradeoff_max': 0,
        'description': 'Four gem slots and no magical enchantments.',
    },
    {
        'key': 'rare', 'label': 'Rare', 'gem_slots': 1,
        'enchantment_min': 1, 'enchantment_max': 3,
        'tradeoff_min': 0, 'tradeoff_max': 0,
        'description': 'One gem slot and up to three magical enchantments.',
    },
    {
        'key': 'plagued', 'label': 'Plagued', 'gem_slots': 1,
        'enchantment_min': 2, 'enchantment_max': 4,
        'tradeoff_min': 1, 'tradeoff_max': 1,
        'description': 'One gem slot, two to four positive enchantments, and one mandatory negative enchantment.',
    },
    {
        'key': 'unique', 'label': 'Unique', 'gem_slots': 1,
        'enchantment_min': 1, 'enchantment_max': 4,
        'tradeoff_min': 0, 'tradeoff_max': 0,
        'fixed_enchantments': True,
        'description': 'One gem slot with one to four fixed exclusive enchantments.',
    },
)


def _is_unique_equipment(item):
    config = ((item or {}).get('gameplay') or {}).get('UniqueItemConfig') or {}
    return config.get('IsUnique') is True


def _equipment_rarity(item, requested=None):
    """Normalize generated equipment quality without inventing unique items."""
    if _is_unique_equipment(item):
        return 'unique'
    requested = str(requested or '').lower()
    return requested if requested in {'common', 'rare', 'plagued'} else 'common'


def _builder_rarity_fields(item):
    unique = _is_unique_equipment(item)
    return {
        'is_unique': unique,
        'rarity_options': (
            ['unique'] if unique else ['common', 'rare', 'plagued']
        ),
        'default_rarity': 'unique' if unique else 'common',
    }


def _equipment_rarity_rules(balance=None):
    """Decode player-facing equipment quality rules from the active build."""
    if balance is None:
        balance = load_dataset('nrftw_balance') or {}
    entries = (((balance.get('sections') or {}).get('Rarities') or {})
               .get('Definitions') or {}).get('entries') or []
    by_index = {
        row.get('key'): row.get('value') or {}
        for row in entries if isinstance(row, dict)
    }
    rules = []
    for index, fallback in enumerate(NRFTW_RARITY_FALLBACKS):
        value = by_index.get(index)
        if not isinstance(value, dict):
            rules.append(dict(fallback))
            continue
        groups = value.get('EnchantmentGroups') or []
        if not isinstance(groups, list):
            groups = []
        positive_type = {1: 0, 2: 1, 3: 3}.get(index)
        positive = next((
            group for group in groups
            if isinstance(group, dict)
            and group.get('rarityType') == positive_type
        ), {})
        tradeoff = next((
            group for group in groups
            if isinstance(group, dict) and group.get('rarityType') == 2
        ), {})
        rule = dict(fallback)
        rule.update({
            'gem_slots': safe_int(
                value.get('UnlockedGemSlots'), fallback['gem_slots'], 0, 4,
            ),
            'rune_slots': safe_int(
                value.get('UnlockedRuneSlots'), 4, 0, 4,
            ),
            'enchantment_min': safe_int(
                positive.get('EnchantmentCountMin'),
                fallback['enchantment_min'], 0, 10,
            ),
            'enchantment_max': safe_int(
                positive.get('EnchantmentCountMax'),
                fallback['enchantment_max'], 0, 10,
            ),
            'tradeoff_min': safe_int(
                tradeoff.get('EnchantmentCountMin'),
                fallback['tradeoff_min'], 0, 10,
            ),
            'tradeoff_max': safe_int(
                tradeoff.get('EnchantmentCountMax'),
                fallback['tradeoff_max'], 0, 10,
            ),
        })
        rules.append(rule)
    return rules


def _gem_socket_capacity(rarity, rarity_rules=None):
    rules = rarity_rules or NRFTW_RARITY_FALLBACKS
    by_key = {row['key']: row for row in rules}
    rule = by_key.get(str(rarity or '').lower())
    return safe_int(
        (rule or {}).get('gem_slots'),
        NRFTW_GEM_SLOTS_BY_RARITY.get(str(rarity or '').lower(), 1),
        0, 4,
    )

# The current export does not preserve this baked item -> action relationship.
# Keep the confirmed relationship pinned to the game build instead of applying
# it to future releases where the item definition may change.
NRFTW_BUILTIN_RUNE_OVERRIDES = {
    '22928553': {
        '1803458902118588703': ('704992378633742206',),  # Mayhem: Tremor Slam
    },
}

NRFTW_WORLD_DOMAINS = {
    'regions': ('Regions', 'Choose a region to see its locations, bosses, enemies, and gathering materials.', 'fa-map-location-dot', 'systems', 'map_regions', 'explore'),
    'gathering': ('Gathering', 'Find where each material appears and which gathering method it requires.', 'fa-pickaxe', 'gathering', 'nodes', 'explore'),
    'readables_and_lore': ('Lore', 'Read the lore entries found throughout Isola Sacra.', 'fa-book-open', 'systems', 'readables_and_lore', 'explore'),
    'challenges': ('Challenges', 'Compare challenge objectives without duplicate tier records.', 'fa-trophy', 'systems', 'challenges', 'progress'),
    'town_projects': ('Town Projects', 'Plan project stages, timers, and material costs for your Realm.', 'fa-hammer', 'world', 'town_projects', 'progress'),
    'activities': ('Bounties', 'Review named bounties and the targets described by Captain Randolph.', 'fa-skull-crossbones', 'world', 'activities', 'progress'),
    'world_events': ('Realm Events', 'See player-facing outbreaks and limited Realm activities.', 'fa-bolt', 'world', 'activities', 'progress'),
    'boons': ('Crucible Echoes', 'Choose temporary Echoes for a Crucible run.', 'fa-sparkles', 'world', 'boons', 'build'),
    'armor_sets': ('Armor Sets', 'Browse complete armor sets and their matching pieces.', 'fa-vest', 'world', 'armor_sets', 'build'),
    'upgrades': ('Equipment Upgrades', 'Compare every upgrade level, gold cost, and required material.', 'fa-arrow-up-right-dots', 'systems', 'upgrade_templates', 'build'),
    'status_effects': ('Status Effects', 'Browse buffs, penalties, and other character effects.', 'fa-wand-magic-sparkles', 'systems', 'status_modifiers', 'build'),
    'cooking': ('Cooking', 'Browse cooking stations, recipes, and food-related systems.', 'fa-utensils', 'systems', 'cooking', 'build'),
    'housing': ('Housing', 'Browse player houses and housing systems.', 'fa-house', 'systems', 'player_houses', 'build'),
    'gestures': ('Gestures', 'Browse available character gestures.', 'fa-person-rays', 'systems', 'gestures', 'build'),
    'vendors': ('Vendors', 'Browse merchants and their available configuration.', 'fa-store', 'world', 'vendors', 'reference'),
    'loot_sources': ('Loot Sources', 'Browse item-selection rules used by rewards and encounters.', 'fa-box-open', 'world', 'loot_sources', 'reference'),
    'reward_tables': ('Rewards', 'Browse gold, experience, item, and loot rewards.', 'fa-gift', 'world', 'reward_tables', 'reference'),
    'interactive_objects': ('World Objects', 'Browse chests, doors, teleports, and other interactions.', 'fa-dungeon', 'world', 'interactive_objects', 'reference'),
}

# These are useful destinations on their own. The remaining exported collections
# are relationship tables that support other pages; publishing them as generic
# record lists turns the guide into an engine-data browser.
NRFTW_WORLD_PUBLIC_KEYS = (
    'regions', 'gathering', 'readables_and_lore', 'challenges',
    'town_projects', 'activities', 'world_events', 'boons', 'armor_sets',
    'upgrades',
)

NRFTW_ACTIVITY_TYPE_LABELS = {
    10: 'Challenge',
    40: 'Special merchant activity',
    60: 'Bounty',
    70: 'Town or vendor upgrade',
    90: 'Pestilence outbreak',
    100: 'Vendor restock',
    110: 'Boss encounter reset',
    120: 'Pestilence boss encounter',
}

def _category_label(value):
    label = str(value or 'unknown').replace('_', ' ').strip().title()
    return 'Rings' if label == 'Trinket' else label


def _database_category_url(category='overview', **params):
    """Return the canonical shared-database URL for an NRFTW surface."""
    query = {'game': 'nrftw'}
    if category and category != 'overview':
        query['category'] = category
    query.update({key: value for key, value in params.items() if value not in (None, '')})
    return f'{NRFTW_DATABASE_PATH}?{urlencode(query)}'


def _armor_slot(item):
    item_types = item.get('item_types') or {}
    explicit = str(
        (item.get('armor') or {}).get('slot')
        or item_types.get('ArmorSlot')
        or item_types.get('ArmourSlot')
        or ''
    ).lower()
    if explicit in NRFTW_ARMOR_SLOTS:
        return explicit
    armor_type = item_types.get('ArmourType', item_types.get('ArmorType'))
    return NRFTW_ARMOR_TYPE_SLOTS.get(armor_type, '')


def _catalog_items():
    payload = load_dataset('nrftw_items') or {}
    return payload.get('items', [])


def _is_gem_item(item):
    """Identify infusion gems by the exported item-type enum."""
    return (item.get('item_types') or {}).get('CustomItemType') == 7


def _gem_records():
    """Return the authoritative gem records from the active elements feed."""
    return (load_dataset('nrftw_elements') or {}).get('gems') or []


def _gem_effect_sources(modifiers=None, systems=None):
    if modifiers is None:
        modifiers = load_dataset('nrftw_modifiers') or {}
    if systems is None:
        systems = load_dataset('nrftw_systems') or {}
    return {
        'enchantments': {
            str(row.get('id')): row
            for row in modifiers.get('enchantments') or []
            if valid_item_id(str(row.get('id') or ''))
        },
        'effects': {
            str(row.get('id')): row
            for row in systems.get('status_modifiers') or []
            if valid_item_id(str(row.get('id') or ''))
        },
    }


def _effect_base_values(value):
    """Collect decoded 16.16 base values used by a modifier description."""
    values = []
    if isinstance(value, dict):
        base = value.get('BaseValue')
        if isinstance(base, dict) and isinstance(base.get('RawValue'), int):
            values.append(base['RawValue'] / 65536)
        for child in value.values():
            values.extend(_effect_base_values(child))
    elif isinstance(value, list):
        for child in value:
            values.extend(_effect_base_values(child))
    return values


def _effect_value_label(value):
    value = abs(float(value))
    if value and value < 1:
        percentage = value * 100
        return f'{percentage:.2f}'.rstrip('0').rstrip('.') + '%'
    return f'{value:.2f}'.rstrip('0').rstrip('.')


def _gem_effect_description(effect, enchantment):
    presentation = (effect or {}).get('presentation') or {}
    description = strip_tags(localized_text(presentation.get('description')))
    description = re.sub(r'\[(?:!?/?)[^\]]+\]', '', description)
    description = re.sub(r'\s+', ' ', description).strip()
    values = []
    for value in _effect_base_values((effect or {}).get('gameplay') or {}):
        if value not in values:
            values.append(value)
    for index, value in enumerate(values):
        description = re.sub(
            rf'\{{{index}(?::[^}}]+)?\}}', _effect_value_label(value), description,
        )
    description = re.sub(r'\{\d+(?::[^}]+)?\}', 'a variable amount', description)
    if description:
        return description
    return _human_internal_name(
        (presentation.get('internal_name')
         or ((enchantment or {}).get('presentation') or {}).get('internal_name')
         or 'Infusion effect')
    )


def _gem_effect_calculation(effect):
    """Classify one exported gem modifier without activating conditions."""
    effect = effect or {}
    gameplay = effect.get('gameplay') or {}
    internal_name = str(
        (effect.get('presentation') or {}).get('internal_name') or ''
    )
    normalized_name = internal_name.split('.')[0]
    raw_modifiers = gameplay.get('Modifiers') or []
    modifiers = []
    wrapper_types = set()
    for raw in raw_modifiers:
        if not isinstance(raw, list) or len(raw) < 2:
            continue
        wrapper, payload = raw[0], raw[1]
        if not isinstance(payload, dict):
            continue
        wrapper_types.add(wrapper)
        values = _effect_base_values(payload.get('ScalingData') or {})
        modifiers.append({
            'wrapper_type': wrapper,
            'modification_type': payload.get('ModificationType'),
            'stat_type': payload.get('StatType'),
            'value': values[0] if values else None,
        })

    conditional_wrappers = {
        1379808756,   # conditionally enabled modifier group
        -1124407836,  # periodic payload
        -2036201090,  # event payload
        -1153686587,  # conditional barrier payload
    }
    conditional = gameplay.get('EntityCondition') is not None or bool(
        wrapper_types & conditional_wrappers
    )
    value = next((
        row['value'] for row in modifiers
        if isinstance(row.get('value'), (int, float))
    ), None)
    application = 'passive'
    stat = re.sub(r'(?<!^)(?=[A-Z])', '_', normalized_name).lower()
    damage_school = None

    if normalized_name.startswith('maxHealthIncreased'):
        application, stat = 'character', 'health'
    elif normalized_name.startswith('maxStaminaIncreased'):
        application, stat = 'character', 'stamina'
    elif normalized_name.startswith('itemWeightDecreased'):
        application, stat = 'equipment', 'weight'
    elif normalized_name.startswith('poiseDamageOnBlockIncreased'):
        application, stat = 'offhand', 'poise_damage_on_block'
    elif normalized_name.startswith('poiseDamageIncreased'):
        application, stat = 'weapon', 'poise_damage'
    elif normalized_name.startswith('poiseDefenseIncreased'):
        application, stat = 'equipment', 'poise_defense'
    elif normalized_name.startswith('attackStaminaCostDecreased'):
        application, stat = 'weapon', 'attack_stamina_cost'
    elif normalized_name.startswith('focusGainIncreased'):
        application, stat = 'equipment', 'focus_gain'
    else:
        for prefix, school in (
            ('physicalDamageIncreased', 'physical'),
            ('fireDamageIncreased', 'fire'),
            ('coldDamageIncreased', 'cold'),
            ('lightningDamageIncreased', 'lightning'),
            ('plagueDamageIncreased', 'plague'),
        ):
            if normalized_name.startswith(prefix):
                application, stat = 'damage', school
                break

    infusion_names = {
        'fireDamageOverrideModifierA': 'fire',
        'coldDamageOverrideModifierA': 'cold',
        'lightningDamageOverrideModifierA': 'lightning',
        'plagueDamageOverrideModifierA': 'plague',
        'bleedDamageOverrideModifierA': 'physical',
    }
    if normalized_name in infusion_names:
        application = 'damage_school'
        stat = 'damage_school'
        damage_school = infusion_names[normalized_name]

    if conditional:
        classification = 'conditional'
    elif application in {
        'character', 'equipment', 'weapon', 'offhand', 'damage',
        'damage_school',
    }:
        classification = 'deterministic'
    elif modifiers:
        classification = 'deterministic_passive'
    else:
        classification = 'descriptive'
    stat_labels = {
        'dodge_stamina_cost_decreased': 'Dodge stamina cost',
        'parry_stamina_cost_decreased': 'Parry stamina cost',
        'stamina_cost_decreased': 'Stamina cost',
        'focus_cost_decreased': 'Focus cost',
        'stamina_regeneration_increased': 'Stamina recovery',
        'regen_health_in_combat': 'Health regeneration',
        'regen_focus_in_combat': 'Focus regeneration',
        'lifesteal_increased': 'Lifesteal',
        'health_rally_increased': 'Regainable health',
        'experience_gain_increased': 'Experience gain',
        'gain_more_experience_lose_experience_on_death_modifier_a': 'Experience gain',
        'heat_potency_modifier_a': 'Heat potency',
        'cold_potency_modifier_a': 'Cold potency',
        'electric_potency_modifier_a': 'Electric potency',
        'plague_potency_modifier_a': 'Plague potency',
        'elemental_damage_taken_decreased': 'Elemental resistance',
        'heat_resistance_increased_modifier_a': 'Fire resistance',
    }
    return {
        'classification': classification,
        'conditional': conditional,
        'application': application,
        'stat': stat,
        'stat_label': stat_labels.get(stat, stat.replace('_', ' ').title()),
        'value': value,
        'value_kind': (
            'flat' if stat == 'regen_health_in_combat' else 'percent'
        ),
        'damage_school': damage_school,
        'modifiers': modifiers,
    }


def _gem_effects(item, sources=None):
    sources = sources or _gem_effect_sources()
    exported = ((item.get('gameplay') or {}).get('Enchants') or [])
    if not (
        isinstance(exported, list) and len(exported) == 2
        and isinstance(exported[0], list) and isinstance(exported[1], list)
    ):
        return []
    effects = []
    for context_id, reference in zip(exported[0], exported[1]):
        if not isinstance(context_id, int) or context_id not in NRFTW_GEM_CONTEXTS:
            continue
        enchantment_id = str(
            (((reference or {}).get('Id') or {}).get('Value') or '')
            if isinstance(reference, dict) else ''
        )
        if not valid_item_id(enchantment_id) or enchantment_id == '0':
            continue
        enchantment = sources['enchantments'].get(enchantment_id)
        modifier_id = str((enchantment or {}).get('modifier_id') or '')
        effect = sources['effects'].get(modifier_id)
        effects.append({
            'context_id': context_id,
            'slot': NRFTW_GEM_CONTEXTS[context_id],
            'enchantment_id': enchantment_id,
            'modifier_id': modifier_id,
            'description': _gem_effect_description(effect, enchantment),
            'calculation': _gem_effect_calculation(effect),
        })
    return effects


def _selected_gem_effects(build, items, sources=None):
    """Join selected gem IDs to their slot-specific exported effects."""
    item_map = {str(row.get('id')): row for row in items}
    sources = sources or _gem_effect_sources()
    selected = []
    for target, gem_ids in (build.get('gems') or {}).items():
        context_id = NRFTW_GEM_BUILD_TARGETS.get(target)
        if context_id is None:
            continue
        for slot_index, gem_id in enumerate(gem_ids or []):
            item = item_map.get(str(gem_id or ''))
            if not item:
                continue
            effect = next((
                row for row in _gem_effects(item, sources)
                if row['context_id'] == context_id
            ), None)
            if not effect:
                continue
            selected.append({
                'target': target,
                'slot': slot_index + 1,
                'gem_id': str(gem_id),
                'name': item_name(item),
                'effect': effect['description'],
                'calculation': effect['calculation'],
            })
    return selected


def _present_gem(gem, item_map, revision=None, media_ids=None, effect_sources=None):
    """Build a player-facing gem row without exposing unresolved enum keys."""
    gem_id = str(gem.get('id') or '')
    item = item_map.get(gem_id) or gem
    families = [
        str(value).replace('_', ' ').strip().title()
        for value in gem.get('families') or []
        if str(value).strip()
    ]
    description = strip_tags(localized_text(
        (gem.get('presentation') or {}).get('description')
        or (item.get('presentation') or {}).get('description')
    )).strip()
    effects = _gem_effects(item, effect_sources)
    return {
        'id': gem_id,
        'name': item_name(item),
        'description': description,
        'effects': effects,
        'effect_summary': ' · '.join(
            f"{row['slot']}: {row['description']}" for row in effects
        ),
        'families': families,
        'family_label': ', '.join(families) or 'Infusion Gem',
        'filter_types': [slugify(value) for value in families] or ['gem'],
        'image_url': _image_url(gem_id, revision, media_ids),
        'url': _item_url(item),
    }


def _item_url(item):
    name = item_name(item)
    return reverse(
        'questlog_web_database_nrftw_item_detail',
        args=[f'{slugify(name) or "item"}-{item["id"]}'],
    )


def _item_back_link(item, is_rune=False, is_gem=False):
    """Return the most useful catalogue link for an item detail page."""
    if is_rune:
        return {
            'label': 'All Runes',
            'url': _database_category_url('runes'),
        }
    if is_gem:
        return {
            'label': 'All Gems',
            'url': _database_category_url('gems'),
        }
    category = str(item.get('category') or 'unknown').lower()
    dedicated = {
        'weapon': ('All Weapons', 'weapons'),
        'armor': ('All Armor', 'armor'),
        'armour': ('All Armor', 'armor'),
        'ring': ('All Rings', 'rings'),
        'trinket': ('All Rings', 'rings'),
        'quiver': ('All Quivers', 'quivers'),
    }
    if category in dedicated:
        label, database_category = dedicated[category]
        return {'label': label, 'url': _database_category_url(database_category)}

    plural_labels = {
        'shield': 'Shields',
        'consumable': 'Consumables',
        'ingredient': 'Ingredients',
        'resource': 'Resources',
        'refined_resource': 'Refined Resources',
        'recipe': 'Recipes',
        'tool': 'Tools',
        'housing': 'Housing Items',
        'custom': 'Custom Items',
        'unknown': 'Other Items',
    }
    label = plural_labels.get(category, f'{_category_label(category)} Items')
    return {
        'label': f'All {label}',
        'url': _database_category_url('items', item_type=category),
    }


def _media_revision():
    artifact = active_artifact('nrftw_media')
    return artifact[0].get('revision', '') if artifact else ''


def _entity_media_revision():
    artifact = active_artifact('nrftw_entity_media')
    return artifact[0].get('revision', '') if artifact else ''


def _world_media_revision():
    artifact = active_artifact('nrftw_world_media')
    return artifact[0].get('revision', '') if artifact else ''


def _media_item_ids():
    """Return the item ids that have a published media record."""
    media = load_dataset('nrftw_media') or {}
    return {
        record.get('item_id') for record in media.get('media', [])
        if isinstance(record, dict)
    }


def _image_url(item_id, revision=None, media_ids=None):
    # ``revision is None`` means "not resolved yet". An already-resolved empty
    # revision (no active media artifact) must not trigger another full
    # artifact read for every item.
    if revision is None:
        revision = _media_revision()
    if not revision or not valid_item_id(item_id):
        return ''
    if media_ids is None:
        media_ids = _media_item_ids()
    if item_id not in media_ids:
        return ''
    return reverse('api_nrftw_item_media', args=[revision, item_id])


def _entity_media_url(entity_id, asset_kind):
    revision = _entity_media_revision()
    if not revision or not valid_item_id(entity_id):
        return ''
    assignments = {
        row.get('entity_id'): row
        for row in (load_dataset('nrftw_entity_media') or {}).get('assignments', [])
    }
    assignment = assignments.get(entity_id) or {}
    asset_key = assignment.get(
        'portrait_asset' if asset_kind == 'portrait' else 'map_icon_asset'
    )
    asset_slug = {
        'boss_map_icon': 'boss-map-icon',
        'caretaker_portrait': 'caretaker-portrait',
    }.get(asset_key)
    if not asset_slug:
        return ''
    return reverse('api_nrftw_entity_media', args=[revision, asset_slug])


def _world_image_url(category, record_id):
    revision = _world_media_revision()
    if not revision or not valid_item_id(record_id):
        return ''
    media = load_dataset('nrftw_world_media') or {}
    if not any(
        row.get('category') == category and row.get('record_id') == record_id
        for row in media.get('media', [])
    ):
        return ''
    return reverse(
        'api_nrftw_world_media', args=[revision, category, record_id],
    )


def _present_item(item, media_revision=None, media_ids=None):
    presentation = item.get('presentation') or {}
    weapon = item.get('weapon') or {}
    return {
        'id': item['id'],
        'name': item_name(item),
        'internal_name': presentation.get('internal_name') or '',
        'category': str(item.get('category') or 'unknown').lower(),
        'category_label': _category_label(item.get('category')),
        'item_types': item.get('item_types') or {},
        'weapon': weapon,
        'description': strip_tags(localized_text(
            presentation.get('description')
        )).strip(),
        'url': _item_url(item),
        'image_url': _image_url(item['id'], media_revision, media_ids),
    }


def _entity_name(entity):
    presentation = entity.get('presentation') or {}
    return (
        localized_text(presentation.get('name'))
        or _human_entity_name(presentation.get('internal_name'))
        or 'Unknown enemy'
    )


def _human_entity_name(value):
    raw = str(value or '')
    raw = re.sub(r'^npc', '', raw, flags=re.IGNORECASE)
    previous = None
    while raw and raw != previous:
        previous = raw
        raw = re.sub(
            r'(?:Variant|Boss|Bounty|Base|Data|Config|Critter|Skeeto)$', '', raw,
            flags=re.IGNORECASE,
        )
    return _human_internal_name(raw) if raw else ''


def _entity_url(entity):
    return reverse(
        'questlog_web_database_nrftw_boss_detail',
        args=[f'{slugify(_entity_name(entity)) or "boss"}-{entity["id"]}'],
    )


def _reference_ids(value):
    """Return stable decimal IDs from one exported entity reference list."""
    if not isinstance(value, dict):
        return []
    sources = value.get('Sources')
    if not isinstance(sources, list):
        return []
    identifiers = []
    for source in sources:
        identifier = ((source or {}).get('Id') or {}).get('Value')
        if isinstance(identifier, int) and identifier > 0:
            identifiers.append(str(identifier))
    return identifiers


def _boss_variant_label(entity):
    internal = str((entity.get('presentation') or {}).get('internal_name') or '').casefold()
    if 'bounty' in internal:
        return 'Bounty'
    if 'duobossa' in internal:
        return 'Duo A'
    if 'duobossb' in internal:
        return 'Duo B'
    if 'mounted' in internal:
        return 'Mounted'
    if 'outskirts' in internal:
        return 'Outskirts'
    if 'mutant' in internal:
        return 'Mutant'
    if 'plaguesystem' in internal:
        return 'Plague'
    return 'Standard'


def _present_entity(entity):
    """Normalize only entity fields that are explicit in the active export."""
    gameplay = entity.get('gameplay') or {}
    combat_profile = entity.get('combat_profile') or {}
    danger = (
        combat_profile.get('danger_level_range')
        or gameplay.get('AppearsInDangerLevels')
        or {}
    )
    regions = gameplay.get('NativeRegions')
    if not isinstance(regions, list):
        regions = []
    affixes = combat_profile.get('affixes')
    if not isinstance(affixes, list):
        affixes = gameplay.get('AdditionalAffixes')
    if not isinstance(affixes, list):
        affixes = []
    normalized = entity.get('combat') or {}
    drops = entity.get('drops')
    if not isinstance(drops, list):
        drops = []
    loot_tables_by_label = {}
    entity_loot_tables = entity.get('loot_tables')
    if isinstance(entity_loot_tables, list):
        for reference in entity_loot_tables:
            if not isinstance(reference, dict):
                continue
            identifier = str(reference.get('loot_table_id') or '')
            player_count = reference.get('player_count')
            if not valid_item_id(identifier) or player_count not in (1, 2, 3, 4):
                continue
            label = _player_count_label(player_count)
            loot_tables_by_label.setdefault(label, []).append(identifier)
    else:
        for label, key in (
            ('Solo', 'LootCollection'),
            ('2 Players', 'LootCollectionTwoPlayer'),
            ('3 Players', 'LootCollectionThreePlayer'),
            ('4 Players', 'LootCollectionFourPlayer'),
        ):
            identifiers = _reference_ids(gameplay.get(key))
            if identifiers:
                loot_tables_by_label[label] = identifiers
    loot_tables = [
        {'label': label, 'ids': identifiers}
        for label, identifiers in loot_tables_by_label.items()
    ]
    return {
        'id': entity['id'],
        'name': _entity_name(entity),
        'internal_name': str((entity.get('presentation') or {}).get('internal_name') or ''),
        'kind': str(entity.get('kind') or 'normal'),
        'variant_label': _boss_variant_label(entity),
        'factions': [str(value).replace('_', ' ').title() for value in entity.get('factions', [])],
        'danger_min': danger.get('X'),
        'danger_max': danger.get('Y'),
        'region_codes': regions,
        'affix_count': len({
            str((row or {}).get('modifier_data_id') or (row or {}).get('id') or index)
            for index, row in enumerate(affixes)
        }),
        'loot_tables': loot_tables,
        'loot_reference_count': sum(len(row['ids']) for row in loot_tables),
        # Future entity exports can add these normalized fields without a page
        # contract change. The current Early Access export does not contain them.
        'health': normalized.get('health'),
        'damage': normalized.get('damage'),
        'weaknesses': normalized.get('weaknesses') or [],
        'resistances': normalized.get('resistances') or [],
        'drops': drops,
        'map_icon_url': _entity_media_url(entity['id'], 'map_icon'),
        'portrait_url': _entity_media_url(entity['id'], 'portrait'),
        'url': _entity_url(entity),
    }


def _boss_groups(entities):
    """Group internal boss variants into player-facing encounters."""
    grouped = {}
    for entity in entities:
        if entity.get('kind') != 'boss':
            continue
        grouped.setdefault(_entity_name(entity).casefold(), []).append(
            _present_entity(entity)
        )
    priority = {
        'Standard': 0, 'Plague': 1, 'Mutant': 2, 'Outskirts': 3,
        'Mounted': 4, 'Duo A': 5, 'Duo B': 6, 'Bounty': 7,
    }
    encounters = []
    for variants in grouped.values():
        variants.sort(key=lambda row: (
            priority.get(row['variant_label'], 99), int(row['id'])
        ))
        encounter = dict(variants[0])
        encounter['variants'] = variants
        encounter['variant_count'] = len(variants)
        encounter['factions'] = sorted({
            faction for variant in variants for faction in variant['factions']
        })
        encounter['affix_count'] = max(
            (variant['affix_count'] for variant in variants), default=0
        )
        loot_tables = {}
        for variant in variants:
            for table in variant['loot_tables']:
                loot_tables.setdefault(table['label'], [])
                for identifier in table['ids']:
                    if identifier not in loot_tables[table['label']]:
                        loot_tables[table['label']].append(identifier)
        encounter['loot_tables'] = [
            {'label': label, 'ids': identifiers}
            for label, identifiers in loot_tables.items()
        ]
        encounter['loot_reference_count'] = sum(
            len(table['ids']) for table in encounter['loot_tables']
        )
        encounter['search_text'] = ' '.join(
            [encounter['name']]
            + [variant['internal_name'] for variant in variants]
            + encounter['factions']
        )
        encounters.append(encounter)
    encounters.sort(key=lambda row: (row['name'].casefold(), int(row['id'])))
    return encounters


def _rune_presentation_key(rune):
    presentation = rune.get('presentation') or {}
    name = presentation.get('name') or {}
    description = presentation.get('description') or {}
    name_key = str(name.get('key') or '')
    description_key = str(description.get('key') or '')
    identity_key = name_key or description_key
    identity_key = re.sub(
        r'\.(?:name|description)$', '', identity_key, flags=re.IGNORECASE,
    )
    return (
        str(identity_key or _modifier_name(rune)).casefold(),
        str(description_key or localized_text(description)).casefold(),
        bool(rune.get('utility')),
    )


def _canonical_runes(runes):
    """Collapse extractor aliases that point at the same localized rune."""
    grouped = {}
    for rune in runes:
        presentation = rune.get('presentation') or {}
        has_player_text = bool(
            localized_text(presentation.get('name'))
            or localized_text(presentation.get('description'))
            or (presentation.get('description') or {}).get('key')
        )
        if valid_item_id(str(rune.get('id') or '')) and has_player_text:
            grouped.setdefault(_rune_presentation_key(rune), []).append(rune)

    canonical = []
    for key, aliases in grouped.items():
        name_key = key[0].rsplit('.', 1)[-1]

        def priority(rune):
            internal = str((rune.get('presentation') or {}).get('internal_name') or '')
            return (
                internal.casefold() != name_key,
                -len(rune.get('compatible_weapon_classes') or []),
                int(rune['id']),
            )

        selected = min(aliases, key=priority)
        selected = {**selected, '_alias_ids': [str(row['id']) for row in aliases]}
        canonical.append(selected)
    return canonical


def _weapon_class_groups(items, media_revision, media_ids=None):
    groups = {}
    for item in items:
        if str(item.get('category') or '').lower() != 'weapon':
            continue
        class_id = (item.get('gameplay') or {}).get('Class')
        if not isinstance(class_id, int):
            continue
        weapon = item.get('weapon') or {}
        label = str(weapon.get('class') or f'Weapon class {class_id}').replace('_', ' ').title()
        group = groups.setdefault(class_id, {'id': class_id, 'label': label, 'weapons': []})
        group['weapons'].append({
            'id': item['id'],
            'name': item_name(item),
            'url': _item_url(item),
            'image_url': _image_url(item['id'], media_revision, media_ids),
        })
    for group in groups.values():
        group['weapons'].sort(key=lambda row: (row['name'].casefold(), row['id']))
    return groups


def _present_rune(rune, item_map, media_revision, weapon_classes):
    rune_id = str(rune.get('id') or '')
    catalog_item = item_map.get(rune_id)
    compatible_ids = [
        value for value in rune.get('compatible_weapon_classes') or []
        if isinstance(value, int)
    ]
    compatible = [weapon_classes[value] for value in compatible_ids if value in weapon_classes]
    description = strip_tags(localized_text(
        (rune.get('presentation') or {}).get('description')
    )).strip()
    route_item = catalog_item or {
        'id': rune_id,
        'category': 'rune',
        'presentation': rune.get('presentation') or {
            'internal_name': _modifier_name(rune),
        },
    }
    return {
        'id': rune_id,
        'name': _modifier_name(rune),
        'image_url': _image_url(rune_id, media_revision) if catalog_item else '',
        'url': _item_url(route_item),
        'utility': bool(rune.get('utility')),
        'compatible_count': len(compatible),
        'compatible_classes': compatible,
        'compatible_label': ', '.join(row['label'] for row in compatible),
        'compatible_weapon_count': sum(len(row['weapons']) for row in compatible),
        'description': description,
        'collapsed_alias_count': max(0, len(rune.get('_alias_ids') or []) - 1),
    }


def _present_drop(drop, item_map, media_revision):
    if not isinstance(drop, dict):
        return None
    item_id = str(drop.get('item_id') or drop.get('id') or '')
    item = item_map.get(item_id)
    if not item:
        return None
    return {
        'id': item_id,
        'name': item_name(item),
        'url': _item_url(item),
        'image_url': _image_url(item_id, media_revision),
        'quantity': drop.get('quantity'),
        'chance': drop.get('chance'),
    }


def _player_count_label(player_count):
    return {
        1: 'Solo',
        2: '2 Players',
        3: '3 Players',
        4: '4 Players',
    }.get(player_count, f'{player_count} players')


def _format_decimal(value):
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        return 'Unknown'
    rounded = round(float(value))
    if abs(float(value) - rounded) < 0.001:
        return f'{rounded:,}'
    return f'{float(value):,.2f}'.rstrip('0').rstrip('.')


def _combat_effect_label(stat):
    value = str(stat or 'unknown').replace('_armor', ' defense')
    return value.replace('_', ' ').strip().title()


def _affix_name(affix, modifier_names):
    modifier_id = str((affix or {}).get('modifier_data_id') or '')
    internal = modifier_names.get(modifier_id, '')
    if internal:
        internal = re.sub(r'^enemyAffix', '', internal, flags=re.IGNORECASE)
        internal = re.sub(r'Modifier[A-Z0-9]*$', '', internal, flags=re.IGNORECASE)
        internal = re.sub(r'(?<=\D)\d+(?=[A-Z]|$)', '', internal)
        name = _human_internal_name(internal)
        for strength in ('Light', 'Medium', 'Heavy'):
            if name.endswith(f' {strength}'):
                name = f'{strength} {name[:-len(strength) - 1]}'
        if name.startswith('Armor '):
            name = f'{name[6:]} Armor'
        if name.startswith('Faction '):
            name = name[8:]
        return name
    effects = (affix or {}).get('combat_modifiers', {}).get('modifiers') or []
    labels = [_combat_effect_label(row.get('stat')) for row in effects if row.get('stat')]
    return ' and '.join(labels) or 'Combat modifier'


def _curve_value_at_level(curve, level):
    if not isinstance(curve, dict):
        return None
    samples = curve.get('samples')
    if isinstance(samples, list):
        sample = next(
            (row for row in samples if row.get('level') == level),
            None,
        )
        if sample:
            return sample.get('decimal')
    keyframes = curve.get('keyframes')
    if isinstance(keyframes, list) and keyframes:
        return (keyframes[0].get('value') or {}).get('decimal')
    return None


def _present_combat_profile(entity, requested_level, modifier_names=None):
    profile = entity.get('combat_profile') or {}
    evaluated = profile.get('evaluated') or {}
    stat_rows = {
        row.get('stat'): row
        for row in evaluated.get('stats') or []
        if isinstance(row, dict) and row.get('stat')
    }
    available_levels = sorted({
        sample.get('level')
        for row in stat_rows.values()
        for sample in row.get('samples') or []
        if isinstance(sample, dict) and isinstance(sample.get('level'), int)
    })
    if available_levels:
        selected_level = min(
            available_levels,
            key=lambda level: (abs(level - requested_level), level),
        )
    else:
        selected_level = requested_level

    def stat_value(stat_name):
        row = stat_rows.get(stat_name) or {}
        sample = next(
            (value for value in row.get('samples') or []
             if value.get('level') == selected_level),
            None,
        )
        return ((sample or {}).get('value') or {}).get('decimal')

    affixes = []
    for index, affix in enumerate(profile.get('affixes') or [], start=1):
        modifiers = []
        combat_modifiers = (affix or {}).get('combat_modifiers') or {}
        for modifier in combat_modifiers.get('modifiers') or []:
            value = _curve_value_at_level(modifier.get('curve'), selected_level)
            if value is None:
                continue
            modification_type = modifier.get('modification_type')
            if modification_type == 'percentage':
                effect = f'{value * 100:+.0f}%'
            elif modification_type == 'base':
                effect = f'{value:+g}'
            else:
                effect = _format_decimal(value)
            modifiers.append({
                'stat': _combat_effect_label(modifier.get('stat')),
                'effect': effect,
                'type': modification_type or 'unknown',
            })
        presented_affix = {
            'name': _affix_name(affix, modifier_names or {}),
            'resolved': combat_modifiers.get('resolved') is True,
            'effects': modifiers,
        }
        identity = (
            presented_affix['name'],
            tuple((row['stat'], row['effect']) for row in modifiers),
        )
        if identity not in {
            (row['name'], tuple((effect['stat'], effect['effect']) for effect in row['effects']))
            for row in affixes
        }:
            affixes.append(presented_affix)

    def present_defenses(rows, relationship):
        presented = []
        for row in rows or []:
            modifier = row.get('modifier')
            stat = str(row.get('stat') or '')
            if stat == 'damage_taken':
                damage_type = 'All Damage'
            elif stat.endswith('_armor'):
                damage_type = (
                    stat.removesuffix('_armor').replace('_', ' ').title()
                    + ' Damage'
                )
            else:
                damage_type = _combat_effect_label(stat)
            if not isinstance(modifier, (int, float)):
                effect = 'Unknown'
            elif stat == 'damage_taken' and modifier <= -1:
                effect = 'Immune'
            elif relationship == 'weakness':
                effect = f'{abs(modifier) * 100:.0f}% vulnerability'
            else:
                effect = f'{abs(modifier) * 100:.0f}% resistance'
            presented.append({
                'stat': damage_type,
                'effect': effect,
            })
        return presented

    health = stat_value('max_health')
    base_damage = stat_value('damage')
    return {
        'available_levels': available_levels,
        'selected_level': selected_level,
        'health': _format_decimal(health),
        'base_damage': _format_decimal(base_damage),
        'has_health': health is not None,
        'has_base_damage': base_damage is not None,
        'affixes': affixes,
        'weaknesses': present_defenses(evaluated.get('weaknesses'), 'weakness'),
        'resistances': present_defenses(evaluated.get('resistances'), 'resistance'),
        'has_data': bool(stat_rows or affixes),
    }


def _present_resolved_loot(entity, loot_table_map, item_map, media_revision):
    route_groups = {}
    for reference in entity.get('loot_tables') or []:
        if not isinstance(reference, dict):
            continue
        table_id = str(reference.get('loot_table_id') or '')
        table = loot_table_map.get(table_id)
        if not isinstance(table, dict):
            continue
        groups = []
        for group in table.get('groups') or []:
            loot_records = group.get('loots') or []
            loot_weight_total = sum(
                float((row.get('frequency') or {}).get('decimal') or 0)
                for row in loot_records
                if isinstance((row.get('frequency') or {}).get('decimal'), (int, float))
            )
            rows = []
            random_pool_index = 0
            for loot in loot_records:
                item_id = str(loot.get('specific_item_id') or '')
                item = item_map.get(item_id)
                amount_min = loot.get('amount_min')
                amount_max = loot.get('amount_max')
                if amount_min == amount_max and amount_min is not None:
                    quantity = f'×{amount_min}'
                elif amount_min is not None and amount_max is not None:
                    quantity = f'×{amount_min}–{amount_max}'
                else:
                    quantity = ''
                specific_name = str(loot.get('specific_item_name') or '')
                filter_id = loot.get('filter')
                if not item and not specific_name and filter_id is not None:
                    random_pool_index += 1
                loot_weight = (loot.get('frequency') or {}).get('decimal')
                rows.append({
                    'item_id': item_id,
                    'name': (
                        item_name(item) if item else specific_name
                        or (
                            f'Random item pool {random_pool_index}'
                            if filter_id is not None else 'Random loot'
                        )
                    ),
                    'url': _item_url(item) if item else '',
                    'image_url': _image_url(item_id, media_revision) if item else '',
                    'quantity': quantity,
                    'weight': _format_decimal((loot.get('frequency') or {}).get('decimal')),
                    'selection_chance': (
                        f'{float(loot_weight) / loot_weight_total * 100:.1f}%'
                        if isinstance(loot_weight, (int, float)) and loot_weight_total > 0
                        else ''
                    ),
                    'filter': filter_id,
                    'has_filter': filter_id is not None,
                    'rarity_mask': loot.get('rarity_mask'),
                    'has_rarity_mask': loot.get('rarity_mask') is not None,
                    'specific': bool(item_id),
                })
            roll_records = group.get('roll_counts') or []
            roll_weight_total = sum(
                float((row.get('frequency') or {}).get('decimal') or 0)
                for row in roll_records
                if isinstance((row.get('frequency') or {}).get('decimal'), (int, float))
            )
            roll_counts = [
                {
                    'count': row.get('count'),
                    'weight': _format_decimal((row.get('frequency') or {}).get('decimal')),
                    'chance': (
                        f"{float((row.get('frequency') or {}).get('decimal')) / roll_weight_total * 100:.1f}%"
                        if isinstance((row.get('frequency') or {}).get('decimal'), (int, float))
                        and roll_weight_total > 0 else ''
                    ),
                }
                for row in roll_records
            ]
            groups.append({
                'index': group.get('index'),
                'rows': rows,
                'roll_counts': roll_counts,
            })
        label = _player_count_label(reference.get('player_count'))
        route = route_groups.setdefault(label, {
            'label': label, 'resolved': True, 'groups': [], 'row_count': 0,
        })
        route['resolved'] = route['resolved'] and table.get('resolved') is True
        route['groups'].extend(groups)
        route['row_count'] += sum(len(group['rows']) for group in groups)
    routes = list(route_groups.values())
    has_multiplayer_routes = any(route['label'] != 'Solo' for route in routes)
    for route in routes:
        route['display_label'] = (
            route['label'] if has_multiplayer_routes else 'Drops'
        )
        for display_index, group in enumerate(route['groups'], start=1):
            group['display_index'] = display_index
    return routes


def _display_value(value):
    if isinstance(value, bool):
        return 'Yes' if value else 'No'
    return value


def _human_internal_name(value):
    text_value = re.sub(
        r'(?:RPGRegionData|RPGRegion|RegionData|Data|Config)$',
        '', str(value or ''), flags=re.IGNORECASE,
    )
    text_value = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', text_value)
    text_value = re.sub(r'(?<=[A-Za-z])(?=[0-9])|(?<=[0-9])(?=[A-Za-z])', ' ', text_value)
    text_value = text_value.replace('_', ' ').strip()
    for suffix in (' Data', ' Config'):
        if text_value.endswith(suffix):
            text_value = text_value[:-len(suffix)]
    return text_value.title() or 'Unnamed record'


def _world_record_name(record):
    presentation = record.get('presentation') or {}
    return (
        localized_text(presentation.get('name'))
        or _human_internal_name(presentation.get('internal_name'))
        or str(record.get('id') or 'Unnamed record')
    )


def _activity_name(record):
    gameplay = (record or {}).get('gameplay') or {}
    internal = ((record or {}).get('presentation') or {}).get('internal_name')
    if gameplay.get('ActivityType') in {70, 100, 110, 120} and internal:
        return _human_internal_name(internal)
    return _world_record_name(record)


def _present_world_item(reference, item_map, media_revision):
    item_id = str((reference or {}).get('item_id') or '')
    item = item_map.get(item_id)
    return {
        'id': item_id,
        'name': item_name(item) if item else str((reference or {}).get('item_name') or item_id),
        'count': (reference or {}).get('count'),
        'slot': (reference or {}).get('slot') or '',
        'url': _item_url(item) if item else '',
        'image_url': _image_url(item_id, media_revision) if item else '',
    }


def _clean_objective_text(value):
    """Split localized challenge copy into an introduction and objective."""
    text_value = strip_tags(localized_text(value)).strip()
    match = re.search(r'\b(?:OBJECTIVE|PATROL AREA):\s*', text_value, re.IGNORECASE)
    if not match:
        return text_value, ''
    return (
        text_value[:match.start()].strip(),
        text_value[match.end():].strip(' \n\t:.-'),
    )


def _challenge_fallback_objective(internal_name):
    internal = str(internal_name or '').casefold()
    if 'randomizedcollect' in internal:
        return 'Collect the requested supplies'
    if 'randomizedkill' in internal:
        return 'Defeat the assigned enemies'
    if internal.startswith('collect'):
        return 'Collect the requested item'
    if internal.startswith('patrol'):
        return 'Patrol the assigned region'
    return ''


def _collapse_player_variants(rows, variant_label='variants'):
    """Collapse internal/tier variants that share one player-facing name."""
    grouped = {}
    for row in rows:
        key = row['name'].casefold()
        group = grouped.setdefault(key, {**row, '_rows': []})
        group['_rows'].append(row)
    collapsed = []
    for group in grouped.values():
        variants = group.pop('_rows')
        objectives = []
        for variant in variants:
            for objective in variant.get('objectives') or []:
                if objective and objective not in objectives:
                    objectives.append(objective)
        group['objectives'] = objectives
        group['variant_count'] = len(variants)
        if len(variants) > 1:
            group['meta'] = [
                *group.get('meta', []),
                f'{len(variants)} {variant_label}',
            ]
        group['search_text'] = ' '.join([
            *(variant.get('search_text', '') for variant in variants),
            *objectives,
        ])
        collapsed.append(group)
    collapsed.sort(key=lambda row: row['name'].casefold())
    return collapsed


def _present_world_record(domain, record, item_map, media_revision, activity_map=None):
    gameplay = record.get('gameplay') or {}
    presentation = record.get('presentation') or {}
    description = strip_tags(localized_text(presentation.get('description'))).strip()
    if domain == 'activities':
        description = re.sub(
            r'\s*(?:Location|Patrol Area):\s*$', '', description,
            flags=re.IGNORECASE,
        ).strip()
    display_name = _activity_name(record) if domain == 'activities' else _world_record_name(record)
    meta = []
    related_items = []
    project_rows = []
    if domain == 'armor_sets':
        for slot, piece in (record.get('pieces') or {}).items():
            if not piece:
                continue
            related_items.append(_present_world_item(
                {**(piece or {}), 'slot': 'legs' if slot == 'pants' else slot},
                item_map, media_revision,
            ))
        meta.append(f'{len(related_items)} joined armor pieces')
    elif domain == 'boons':
        meta.extend([
            f"Rarity {gameplay.get('Rarity')}",
            'Crucible Echo',
        ])
    elif domain == 'activities':
        activity_type = gameplay.get('ActivityType')
        meta.append(NRFTW_ACTIVITY_TYPE_LABELS.get(activity_type, 'Unclassified activity'))
    elif domain == 'world_events':
        activity_type = gameplay.get('ActivityType')
        meta.append(NRFTW_ACTIVITY_TYPE_LABELS.get(activity_type, 'Realm event'))
    elif domain == 'regions':
        meta.append(
            f"Danger {gameplay.get('BaseDangerLevel', '?')}–{gameplay.get('MaxDangerLevel', '?')}"
        )
        if gameplay.get('IsPlagueSafeHaven'):
            meta.append('Plague safe haven')
    elif domain in {'loot_sources', 'interactive_objects'}:
        groups = record.get('groups') or gameplay.get('Groups') or []
        meta.append(f'{len(groups)} loot group{"" if len(groups) == 1 else "s"}')
    elif domain == 'reward_tables':
        meta.extend([
            f"{gameplay.get('Gold', 0)} gold",
            f"{gameplay.get('Experience', 0)} experience",
        ])
    elif domain == 'town_projects':
        projects = record.get('projects') or []
        meta.append(f'{len(projects)} project{"" if len(projects) == 1 else "s"}')
        for project in projects:
            minutes = project.get('minutes_to_complete')
            activity = (activity_map or {}).get(str(project.get('activity_id') or ''))
            requirements = [
                _present_world_item(requirement, item_map, media_revision)
                for requirement in project.get('required_items') or []
            ]
            project_rows.append({
                'id': str(project.get('activity_id') or ''),
                'name': _activity_name(activity) if activity else 'Unnamed project stage',
                'minutes': minutes if isinstance(minutes, int) else None,
                'timer_label': (
                    f'{minutes // 60}h {minutes % 60}m' if isinstance(minutes, int) and minutes >= 60
                    else f'{minutes}m' if isinstance(minutes, int) else 'Unknown'
                ),
                'required_items': requirements,
            })
            related_items.extend(requirements)
        if project_rows:
            first_name = project_rows[0]['name']
            display_name = re.sub(
                r'\s+(?:Level|Tier)\s+\d+$', '', first_name, flags=re.IGNORECASE,
            ).strip() or display_name
    elif domain == 'vendors':
        raw_multiplier = ((gameplay.get('CostMultiplier') or {}).get('RawValue'))
        if isinstance(raw_multiplier, int):
            meta.append(f'{_format_decimal(raw_multiplier / 65536)}× cost multiplier')
    icon_category = (
        'activities' if domain == 'world_events'
        else domain if domain in {'activities', 'boons', 'interactive_objects'}
        else ''
    )
    return {
        'id': record['id'],
        'name': display_name,
        'internal_name': str(presentation.get('internal_name') or ''),
        'description': description,
        'meta': [value for value in meta if value],
        'related_items': related_items,
        'projects': project_rows,
        'type_label': NRFTW_ACTIVITY_TYPE_LABELS.get(gameplay.get('ActivityType'), ''),
        'image_url': _world_image_url(icon_category, record['id']) if icon_category else '',
        'search_text': ' '.join([
            display_name,
            str(presentation.get('internal_name') or ''),
            description,
        ]),
    }


NRFTW_SYSTEM_MEDIA_CATEGORIES = {
    'challenges': 'challenges',
    'cooking': 'cooking',
    'fire_pits': 'fire_pits',
    'gestures': 'gestures',
    'housing': 'housing',
    'readables_and_lore': 'readables_and_lore',
    'whispers': 'whispers',
}


def _present_system_record(domain, record, item_map, media_revision):
    gameplay = record.get('gameplay') or {}
    presentation = record.get('presentation') or {}
    name = _world_record_name(record)
    description = strip_tags(localized_text(presentation.get('description'))).strip()
    meta = []
    related_items = []
    objectives = []
    upgrade_levels = []
    if domain == 'map_points':
        position = gameplay.get('Position') or {}
        values = []
        for axis in ('X', 'Y', 'Z'):
            raw_value = (position.get(axis) or {}).get('RawValue')
            if isinstance(raw_value, int):
                values.append(f'{axis} {_format_decimal(raw_value / 65536)}')
        if values:
            meta.append(' · '.join(values))
    elif domain == 'housing':
        if isinstance(gameplay.get('BuyPrice'), int):
            meta.append(f"Buy for {gameplay['BuyPrice']:,} gold")
        if isinstance(gameplay.get('SellPrice'), int):
            meta.append(f"Sell for {gameplay['SellPrice']:,} gold")
    elif domain == 'upgrades':
        name = re.sub(r'\s+Upgrade Template$', '', name, flags=re.IGNORECASE)
        levels = gameplay.get('UpgradeLevels') or []
        meta.append(f'{len(levels)} upgrade levels')
        seen = set()
        for index, level in enumerate(levels, start=1):
            level_items = []
            for requirement in level.get('RequiredItems') or []:
                required = requirement.get('RequiredItem') or {}
                item_id = str((required.get('Id') or {}).get('Value') or '')
                count = safe_int(requirement.get('RequiredItemCount'), 0, 0)
                item_row = _present_world_item(
                    {'item_id': item_id, 'count': count}, item_map, media_revision,
                )
                level_items.append(item_row)
                if item_id not in seen:
                    seen.add(item_id)
                    related_items.append(item_row)
            raw_minutes = (level.get('MinutesToComplete') or {}).get('RawValue')
            minutes = raw_minutes / 65536 if isinstance(raw_minutes, int) else None
            upgrade_levels.append({
                'level': index,
                'gold': safe_int(level.get('GoldCost'), 0, 0),
                'minutes': minutes,
                'timer_label': (
                    'Instant' if minutes == 0
                    else f'{_format_decimal(minutes)} min' if minutes is not None
                    else ''
                ),
                'required_items': level_items,
            })
    elif domain == 'status_effects':
        duration = gameplay.get('Duration')
        if isinstance(duration, dict):
            raw_value = duration.get('RawValue')
            if isinstance(raw_value, int) and raw_value > 0:
                meta.append(f'{_format_decimal(raw_value / 65536)} seconds')
    elif domain == 'challenges':
        rewards_at = gameplay.get('RewardsAt')
        if isinstance(rewards_at, int):
            meta.append(f'Reward at {rewards_at}')
        name_key = str((presentation.get('name') or {}).get('key') or '')
        giver_match = re.search(r'\.npc\.([^.]+)\.', name_key, re.IGNORECASE)
        if giver_match:
            meta.append(f'From {_human_internal_name(giver_match.group(1))}')
        if 'randomized' in str(presentation.get('internal_name') or '').casefold():
            meta.append('Randomized objective')
        description, objective = _clean_objective_text(presentation.get('description'))
        objective = objective or _challenge_fallback_objective(
            presentation.get('internal_name')
        )
        if objective:
            objectives.append(objective)

    icon_category = NRFTW_SYSTEM_MEDIA_CATEGORIES.get(domain, '')
    return {
        'id': record['id'],
        'name': name,
        'description': description,
        'meta': meta,
        'related_items': related_items,
        'projects': [],
        'objectives': objectives,
        'upgrade_levels': upgrade_levels,
        'image_url': _world_image_url(icon_category, record['id']) if icon_category else '',
        'search_text': ' '.join((name, str(presentation.get('internal_name') or ''), description)),
    }


def _gathering_material_rows(nodes, item_map, media_revision):
    materials = {}
    for node in nodes:
        region = (node.get('region') or {}).get('canonical_region') or {}
        region_name = _player_region_name(_human_internal_name(
            region.get('internal_name') or ''
        )) if region else ''
        seen_items = set()
        for loot in node.get('loot') or []:
            for reference in loot.get('items') or []:
                item_id = str(reference.get('item_id') or '')
                if not valid_item_id(item_id) or item_id in seen_items:
                    continue
                seen_items.add(item_id)
                item = item_map.get(item_id)
                row = materials.setdefault(item_id, {
                    'id': item_id,
                    'name': item_name(item) if item else str(reference.get('item_name') or 'Material'),
                    'node_ids': set(),
                    'methods': set(),
                    'regions': set(),
                    'region_counts': {},
                    'durability_costs': set(),
                    'url': _item_url(item) if item else '',
                    'image_url': _image_url(item_id, media_revision) if item else '',
                })
                row['node_ids'].add(str(node.get('id') or ''))
                row['methods'].add(str(node.get('node_kind') or 'resource'))
                if region_name:
                    row['regions'].add(region_name)
                    row['region_counts'][region_name] = (
                        row['region_counts'].get(region_name, 0) + 1
                    )
                durability = node.get('tool_durability_damage_per_hit')
                if isinstance(durability, (int, float)) and durability > 0:
                    row['durability_costs'].add(durability)
    presented = []
    for row in materials.values():
        methods = sorted(
            value.replace('_', ' ').title() for value in row['methods']
        )
        regions = sorted(row['regions'])
        region_rows = [
            {'name': name, 'node_count': row['region_counts'][name]}
            for name in sorted(
                row['region_counts'],
                key=lambda value: (-row['region_counts'][value], value.casefold()),
            )
        ]
        node_count = len(row['node_ids'])
        durability_costs = sorted(row['durability_costs'])
        presented.append({
            'id': row['id'],
            'name': row['name'],
            'description': f"Found in {', '.join(regions)}." if regions else '',
            'meta': [
                f'{node_count:,} node' + ('' if node_count == 1 else 's'),
                ', '.join(methods),
            ],
            'node_count': node_count,
            'methods': methods,
            'regions': regions,
            'region_rows': region_rows,
            'durability_label': (
                f"{_format_decimal(durability_costs[0])} tool durability per hit"
                if len(durability_costs) == 1 else
                f"{_format_decimal(durability_costs[0])}–{_format_decimal(durability_costs[-1])} tool durability per hit"
                if durability_costs else ''
            ),
            'url': row['url'],
            'image_url': row['image_url'],
            'related_items': [],
            'projects': [],
            'search_text': ' '.join([row['name'], *methods, *regions]),
        })
    presented.sort(key=lambda row: (-row['node_count'], row['name'].casefold()))
    return presented


def _region_rows(regions, entities, gathering_nodes=None, item_map=None, media_revision=''):
    """Join exported map regions to the enemies that declare those regions."""
    grouped = {}
    for record in regions:
        code = (record.get('gameplay') or {}).get('GameplayBalanceRegion')
        if not isinstance(code, int):
            continue
        grouped.setdefault(code, []).append(record)
    entity_groups = {}
    for entity in entities:
        region_codes = (entity.get('gameplay') or {}).get('NativeRegions')
        if not isinstance(region_codes, list):
            continue
        for code in region_codes:
            if isinstance(code, int):
                entity_groups.setdefault(code, []).append(entity)
    gathering_by_region = {}
    for node in gathering_nodes or []:
        region_id = str((
            ((node.get('region') or {}).get('canonical_region') or {}).get('id')
            or ''
        ))
        if region_id:
            gathering_by_region.setdefault(region_id, []).append(node)

    rows = []
    for code, records in grouped.items():
        region_names = [_player_region_name(_world_record_name(record)) for record in records]
        subregions = sorted(set(region_names))
        linked = entity_groups.get(code, [])
        boss_by_name = {}
        enemy_names = set()
        for entity in linked:
            if entity.get('kind') == 'boss':
                presented = _present_entity(entity)
                boss_by_name.setdefault(presented['name'].casefold(), presented)
            else:
                enemy_names.add(_entity_name(entity))
        bosses = list(boss_by_name.values())
        enemies = [{'name': name} for name in enemy_names]
        bosses.sort(key=lambda row: (row['name'].casefold(), row['id']))
        enemies.sort(key=lambda row: row['name'].casefold())
        display = _region_display_name(region_names)
        region_node_ids = {str(record.get('id') or '') for record in records}
        region_nodes = [
            node
            for region_id in region_node_ids
            for node in gathering_by_region.get(region_id, [])
        ]
        materials = _gathering_material_rows(
            region_nodes, item_map or {}, media_revision,
        )
        rows.append({
            'id': str(code),
            'name': display,
            'description': '',
            'meta': [
                f'{len(subregions)} location' + ('' if len(subregions) == 1 else 's'),
                f'{len(bosses)} boss' + ('' if len(bosses) == 1 else 'es'),
                f'{len(enemies)} ' + ('enemy' if len(enemies) == 1 else 'enemies'),
                f'{len(region_nodes):,} gathering node' + ('' if len(region_nodes) == 1 else 's'),
            ],
            'subregions': subregions,
            'bosses': bosses,
            'enemies': enemies,
            'materials': materials,
            'related_items': [],
            'projects': [],
            'image_url': '',
            'search_text': ' '.join([display, *subregions, *(row['name'] for row in bosses), *(row['name'] for row in enemies)]),
        })
    rows.sort(key=lambda row: row['name'].casefold())
    return rows


def _player_region_name(value):
    name = re.sub(r'\s+[A-Z](?:\s+\d+)?$', '', str(value or '')).strip()
    if name.startswith('Infinite Dungeon'):
        return name.replace('Infinite Dungeon', 'Crucible', 1)
    return name


def _region_display_name(names):
    names = list(names)
    if not names:
        return 'Unknown region'

    def priority(name):
        lowered = name.casefold()
        details = (
            'boss', 'cave', 'checkpoint', 'entrance', 'interior', 'reward',
            'farm', 'sewer', 'ship prologue', 'tavern', 'temple',
            'waterfall', 'wolf den',
        )
        return (
            sum(word in lowered for word in details),
            len(name.split()),
            len(name),
        )
    return min(names, key=priority)


def _gameplay_facts(item):
    """Return only item-definition values with clear player-facing meaning."""
    gameplay = item.get('gameplay') or {}
    category = str(item.get('category') or '').lower()
    equipment_categories = {
        'weapon', 'shield', 'armor', 'armour', 'ring', 'trinket', 'quiver',
    }
    facts = []
    if category in equipment_categories:
        if category not in {'weapon', 'shield'}:
            if isinstance(gameplay.get('DropLevel'), int):
                facts.append({
                    'label': 'Base item level',
                    'value': gameplay['DropLevel'],
                })
            if isinstance(gameplay.get('BaseItemValue'), int):
                facts.append({
                    'label': 'Item value',
                    'value': gameplay['BaseItemValue'],
                })
        return facts

    if isinstance(gameplay.get('BaseItemValue'), int):
        facts.append({
            'label': 'Item value',
            'value': gameplay['BaseItemValue'],
        })
    stack_size = gameplay.get('MaxItemsInStack')
    if isinstance(stack_size, int) and stack_size > 1:
        facts.append({
            'label': 'Stack size',
            'value': 'Unlimited' if stack_size >= 999999999 else stack_size,
        })
    return facts


def _base_context(active_page):
    release = active_release()
    category_by_page = {
        'soulslike_wicked_items': 'items',
        'soulslike_wicked_weapons': 'weapons',
        'soulslike_wicked_armor': 'armor',
        'soulslike_wicked_rings': 'rings',
        'soulslike_wicked_quivers': 'quivers',
        'soulslike_wicked_runes': 'runes',
        'soulslike_wicked_gems': 'gems',
        'soulslike_wicked_bosses': 'bosses',
        'soulslike_wicked_world': 'world',
    }
    database_category = category_by_page.get(active_page, 'overview')
    database_categories = tuple({
        'key': key,
        'label': label,
        'href': _database_category_url(None if key == 'overview' else key),
    } for key, label in (
        ('overview', 'Overview'), ('items', 'Items'),
        ('weapons', 'Weapons'), ('armor', 'Armor'), ('rings', 'Rings'),
        ('quivers', 'Quivers'), ('runes', 'Runes'), ('gems', 'Gems'),
        ('bosses', 'Bosses'), ('world', 'World'),
    ))
    return {
        'active_page': active_page,
        'database_game': 'nrftw',
        'database_game_options': (
            {'key': 'elden_ring', 'label': 'Elden Ring'},
            {'key': 'err', 'label': 'Elden Ring Reforged'},
            {'key': 'nrftw', 'label': 'No Rest for the Wicked'},
            {'key': 'mortal_shell_2', 'label': 'Mortal Shell II'},
            {'key': 'remnant_2', 'label': 'Remnant 2'},
        ),
        'game_profile': get_soulslike_game('no_rest_for_the_wicked'),
        'release': release,
        'release_summary': release_summary(),
        'nrftw_database_url': _database_category_url(),
        'nrftw_database_category': database_category,
        'nrftw_database_category_url': _database_category_url(database_category),
        'database_categories': database_categories,
        'database_category_groups': database_category_groups(
            database_categories, database_category
        ),
        'database_category': database_category,
        'database_navigation_theme': 'nrftw',
    }


def _modifier_name(record):
    presentation = record.get('presentation') or {}
    localized_name = localized_text(presentation.get('name'))
    if localized_name:
        return localized_name
    description_key = str((presentation.get('description') or {}).get('key') or '')
    match = re.search(r'\.runes\.([^.]+)\.description$', description_key, re.IGNORECASE)
    if match:
        return _human_internal_name(match.group(1))
    return _human_internal_name(
        presentation.get('internal_name') or record.get('id') or 'Unknown'
    )


def _rune_description(record):
    """Return concise player-facing rune copy without socketing boilerplate."""
    presentation = record.get('presentation') or {}
    description = re.sub(
        r'\s+', ' ', strip_tags(localized_text(
            presentation.get('description')
        ))
    ).strip()
    if not description:
        return ''
    concise = re.sub(
        r'^Slot this Rune into a Utility Slot to gain the .+? Spell\.\s*',
        '', description, flags=re.IGNORECASE,
    ).strip()
    concise = re.sub(
        r'^Slot this Rune into an? .+? to gain the .+? Rune Attack\.\s*',
        '', concise, flags=re.IGNORECASE,
    ).strip()
    if concise:
        return concise
    return f'Grants the {_modifier_name(record)} spell.'


def _referenced_ids(value):
    """Collect canonical Quantum IDs from a bounded exported relationship."""
    identifiers = []
    if isinstance(value, dict):
        reference = value.get('Id')
        if isinstance(reference, dict) and isinstance(reference.get('Value'), int):
            identifiers.append(str(reference['Value']))
        for child in value.values():
            identifiers.extend(_referenced_ids(child))
    elif isinstance(value, list):
        for child in value:
            identifiers.extend(_referenced_ids(child))
    return identifiers


def _builder_crafting(item, item_map, revision, media_ids):
    gameplay = item.get('gameplay') or {}
    ingredients = []
    raw_ingredients = gameplay.get('CraftingIngredients')
    if not isinstance(raw_ingredients, list):
        raw_ingredients = []
    for ingredient in raw_ingredients:
        required = ((ingredient.get('RequiredItem') or {}).get('Id') or {}).get('Value')
        ingredient_id = str(required) if isinstance(required, int) else ''
        ingredient_item = item_map.get(ingredient_id)
        if not ingredient_item:
            continue
        ingredients.append({
            'id': ingredient_id,
            'name': item_name(ingredient_item),
            'quantity': safe_int(ingredient.get('RequiredItemCount'), 1, 1),
            'url': _item_url(ingredient_item),
            'image_url': _image_url(ingredient_id, revision, media_ids),
        })
    return {
        'craftable': bool(ingredients),
        'stations': list(item.get('crafting_stations') or []),
        'ingredients': ingredients,
    }


def _recipe_outputs(recipe, items, item_map, revision, media_ids):
    """Join a learned-recipe item to everything that recipe unlocks."""
    recipe_id = str(recipe.get('id') or '')
    outputs = []
    for candidate in items:
        reference = (((candidate.get('gameplay') or {})
                      .get('RequiredLearnedRecipe') or {}).get('Id') or {})
        required_id = reference.get('Value')
        if not isinstance(required_id, int) or str(required_id) != recipe_id:
            continue
        presented = _present_item(candidate, revision)
        outputs.append({
            **presented,
            'crafting': _builder_crafting(
                candidate, item_map, revision, media_ids,
            ),
        })
    outputs.sort(key=lambda row: (row['name'].casefold(), row['id']))
    return outputs


def _default_runes_for_item(
    item, canonical_runes, revision, media_ids, steam_build_id='', item_map=None,
):
    """Resolve baked weapon runes, plus build-pinned verified omissions."""
    runes_by_action = {}
    runes_by_id = {}
    for rune in canonical_runes:
        rune_id = str(rune.get('id') or '')
        if valid_item_id(rune_id):
            runes_by_id[rune_id] = rune
        for action_id in _referenced_ids((rune.get('gameplay') or {}).get('Actions')):
            runes_by_action.setdefault(action_id, rune)

    resolved = []
    action_ids = []
    gameplay = item.get('gameplay') or {}
    for field in ('BakedCompatibleActions', 'ExtractedCompatibleSpecials'):
        action_ids.extend(_referenced_ids(gameplay.get(field)))
    candidates = [runes_by_action.get(action_id) for action_id in action_ids]
    override_ids = NRFTW_BUILTIN_RUNE_OVERRIDES.get(
        str(steam_build_id or ''), {}
    ).get(str(item.get('id') or ''), ())
    candidates.extend(runes_by_id.get(rune_id) for rune_id in override_ids)

    for rune in candidates:
        rune_id = str((rune or {}).get('id') or '')
        if not rune or not valid_item_id(rune_id):
            continue
        if any(row['id'] == rune_id for row in resolved):
            continue
        rune_item = (item_map or {}).get(rune_id)
        resolved.append({
            'id': rune_id,
            'name': _modifier_name(rune),
            'description': _rune_description(rune),
            'url': _item_url(rune_item) if rune_item else '',
            'image_url': _image_url(rune_id, revision, media_ids),
        })
    return resolved


def _equipment_detail(
    item, item_map, calculator_config, canonical_runes, revision, media_ids,
    steam_build_id='',
):
    category = str(item.get('category') or '').lower()
    gameplay = item.get('gameplay') or {}
    detail = {
        'category': category,
        'requirements': equipment_requirements(calculator_config, item),
        'crafting': _builder_crafting(item, item_map, revision, media_ids),
        'drop_level': gameplay.get('DropLevel'),
        'item_value': gameplay.get('BaseItemValue'),
    }
    if category == 'weapon':
        detail['default_runes'] = _default_runes_for_item(
            item, canonical_runes, revision, media_ids, steam_build_id, item_map,
        )
        detail['rune_slots'] = [
            {
                'number': index + 1,
                'rune': (
                    detail['default_runes'][index]
                    if index < len(detail['default_runes']) else None
                ),
            }
            for index in range(NRFTW_WEAPON_RUNE_SLOTS)
        ]
    elif category == 'shield':
        shield_type = (item.get('item_types') or {}).get('ShieldType')
        detail['shield_class'] = NRFTW_SHIELD_TYPES.get(shield_type, 'Shield')
    return detail


def _weapon_stats_at_level(calculation, upgrade_level):
    level = next(
        (row for row in calculation.get('levels', [])
         if row.get('upgrade_level') == upgrade_level),
        None,
    )
    if not level:
        return {}
    return {
        str(stat.get('stat_type')): (stat.get('value') or {}).get('decimal')
        for stat in level.get('stats', [])
        if stat.get('stat_type') in STAT_LABELS
    }


def nrftw_builder(request):
    """Keep old NRFTW builder links on the shared SoulsLike planner."""
    return HttpResponsePermanentRedirect(
        f"{reverse('questlog_web_soulslike_builder')}?game=nrftw"
    )


def _nrftw_character_rules():
    systems = load_dataset('nrftw_systems') or {}
    stats = systems.get('character_stats') or {}
    hero = next(iter(stats.get('HeroStats') or []), {})
    expected = stats.get('ExpectedStats') or {}

    def points(curve):
        return [
            {
                'level': (row.get('time') or {}).get('decimal'),
                'value': (row.get('value') or {}).get('decimal'),
            }
            for row in ((curve or {}).get('Keys') or {}).get('keyframes') or []
        ]

    load_classes = []
    names = ('Light', 'Normal', 'Heavy', 'Overloaded')
    entries = ((stats.get('Equipment') or {}).get('WeightClassBalance') or {}).get('entries') or []
    for index, entry in enumerate(entries):
        value = entry.get('value') or {}
        threshold = (value.get('LoadRatioThreshold') or {}).get('decimal')
        stamina = (value.get('StaminaRecoveryMultiplier') or {}).get('decimal')
        load_classes.append({
            'name': names[index] if index < len(names) else f'Class {index + 1}',
            'threshold_percent': round(threshold * 100) if isinstance(threshold, (int, float)) else None,
            'stamina_percent': round(stamina * 100) if isinstance(stamina, (int, float)) else None,
        })
    hunger = stats.get('Hunger') or {}
    attribute_curve = ((stats.get('AttributeScaling') or {}).get('Keys') or {})
    attribute_keyframes = attribute_curve.get('keyframes') or []
    base_attribute = next((
        (row.get('value') or {}).get('decimal')
        for row in attribute_keyframes
        if (row.get('time') or {}).get('decimal') == 1
    ), 10)
    return {
        'release_level_cap': hero.get('ReleaseLevelCap'),
        'attribute_points_per_level': hero.get('AttributesPerLevel'),
        'base_attribute': base_attribute,
        'attributes': list(NRFTW_CHARACTER_ATTRIBUTES),
        'expected_health': points(expected.get('ExpectedHeroHealth')),
        'expected_damage': points(expected.get('ExpectedHeroDamage')),
        'base_hunger': (hunger.get('BaseHungerCapacity') or {}).get('decimal'),
        'max_hunger': (hunger.get('MaxUnlockedHungerCapacity') or {}).get('decimal'),
        'load_classes': load_classes,
    }


@require_GET
def api_nrftw_builder_catalog(request):
    """Return the minimal active-snapshot data needed by the build planner."""
    summary = release_summary()
    if not summary:
        return JsonResponse({'error': 'NRFTW data snapshot is unavailable'}, status=503)

    rarity_rules = _equipment_rarity_rules()
    items = _catalog_items()
    item_map = {row.get('id'): row for row in items}
    calculations = load_dataset('nrftw_calculations') or {}
    calculator_config = load_dataset('nrftw_calculator_config') or {}
    calculation_map = {
        row.get('item_id'): row for row in calculations.get('weapons', [])
    }
    calculated_ids = set(calculation_map)
    revision = _media_revision()
    media_ids = {
        record.get('item_id')
        for record in (load_dataset('nrftw_media') or {}).get('media', [])
        if isinstance(record, dict)
    }
    weapon_classes = _weapon_class_groups(items, revision, media_ids)
    modifiers = load_dataset('nrftw_modifiers') or {}
    canonical_runes = _canonical_runes(modifiers.get('runes', []))
    action_index = load_action_index() or {}
    actions_by_item = {}
    for action in action_index.get('actions') or []:
        for source in action.get('source_items') or []:
            source_id = str(source.get('item_id') or '')
            if valid_item_id(source_id):
                actions_by_item.setdefault(source_id, []).append(action)
    weapons = []
    shields = []
    quivers = []
    armor = []
    rings = []
    for item in items:
        category = str(item.get('category') or '').lower()
        gameplay = item.get('gameplay') or {}
        if category == 'weapon' and item.get('id') in calculated_ids:
            weapon = item.get('weapon') or {}
            first_level = next(
                (row for row in calculation_map[item['id']].get('levels', [])
                 if row.get('upgrade_level') == 1),
                {},
            )
            intrinsic_stats = {
                stat.get('stat_type'): (stat.get('value') or {}).get('decimal')
                for stat in first_level.get('stats', [])
            }
            default_runes = _default_runes_for_item(
                item,
                canonical_runes,
                revision,
                media_ids,
                summary.get('steam_build_id'),
                item_map,
            )
            weapons.append({
                'id': item['id'],
                'name': item_name(item),
                **_builder_rarity_fields(item),
                'weapon_class': weapon.get('class') or '',
                'weapon_class_id': (item.get('gameplay') or {}).get('Class'),
                'weapon_type': (item.get('item_types') or {}).get('WeaponType'),
                'hand_type': weapon.get('hand_type') or '',
                'damage_school': weapon.get('damage_school') or '',
                'weight': intrinsic_stats.get(4),
                'drop_level': gameplay.get('DropLevel'),
                'requirements': equipment_requirements(calculator_config, item),
                'description': strip_tags(localized_text(
                    (item.get('presentation') or {}).get('description')
                )).strip(),
                'crafting': _builder_crafting(
                    item, item_map, revision, media_ids,
                ),
                'default_runes': default_runes,
                'image_url': _image_url(item['id'], revision, media_ids),
            })
        elif category == 'shield':
            shield_type = (item.get('item_types') or {}).get('ShieldType')
            shields.append({
                'id': item['id'],
                'name': item_name(item),
                **_builder_rarity_fields(item),
                'shield_type': shield_type,
                'shield_class': NRFTW_SHIELD_TYPES.get(shield_type, 'Shield'),
                'drop_level': gameplay.get('DropLevel'),
                'requirements': equipment_requirements(calculator_config, item),
                'description': strip_tags(localized_text(
                    (item.get('presentation') or {}).get('description')
                )).strip(),
                'crafting': _builder_crafting(
                    item, item_map, revision, media_ids,
                ),
                'image_url': _image_url(item['id'], revision, media_ids),
            })
        elif category == 'quiver':
            quivers.append({
                'id': item['id'],
                'name': item_name(item),
                'quiver_type': (item.get('item_types') or {}).get('QuiverType'),
                'drop_level': gameplay.get('DropLevel'),
                'requirements': equipment_requirements(calculator_config, item),
                'description': strip_tags(localized_text(
                    (item.get('presentation') or {}).get('description')
                )).strip(),
                'crafting': _builder_crafting(
                    item, item_map, revision, media_ids,
                ),
                'image_url': _image_url(item['id'], revision, media_ids),
            })
        elif category in {'armor', 'armour'}:
            slot = _armor_slot(item)
            if slot in NRFTW_ARMOR_SLOTS:
                material_type = (item.get('item_types') or {}).get('MaterialType')
                armor.append({
                    'id': item['id'],
                    'name': item_name(item),
                    **_builder_rarity_fields(item),
                    'slot': slot,
                    'armor_class': NRFTW_ARMOR_WEIGHT_CLASSES.get(material_type, 'Unknown'),
                    'weight_class': NRFTW_ARMOR_WEIGHT_CLASSES.get(material_type, 'Unknown'),
                    'drop_level': gameplay.get('DropLevel'),
                    'description': strip_tags(localized_text(
                        (item.get('presentation') or {}).get('description')
                    )).strip(),
                    'crafting': _builder_crafting(
                        item, item_map, revision, media_ids,
                    ),
                    'image_url': _image_url(item['id'], revision, media_ids),
                })
        elif category in {'ring', 'trinket'}:
            rings.append({
                'id': item['id'],
                'name': item_name(item),
                'drop_level': gameplay.get('DropLevel'),
                'description': strip_tags(localized_text(
                    (item.get('presentation') or {}).get('description')
                )).strip(),
                'crafting': _builder_crafting(
                    item, item_map, revision, media_ids,
                ),
                'image_url': _image_url(item['id'], revision, media_ids),
            })

    runes = [
        {
            'id': str(rune.get('id')),
            'name': _modifier_name(rune),
            'description': _rune_description(rune),
            'image_url': _image_url(str(rune.get('id')), revision, media_ids),
            'utility': bool(rune.get('utility')),
            'compatible_weapon_classes': [
                int(value) for value in rune.get('compatible_weapon_classes', [])
                if isinstance(value, int)
            ],
            'compatible_weapon_class_names': [
                weapon_classes[value]['label']
                for value in rune.get('compatible_weapon_classes', [])
                if isinstance(value, int) and value in weapon_classes
            ],
            'actions': actions_by_item.get(str(rune.get('id')), []),
        }
        for rune in canonical_runes
        if valid_item_id(str(rune.get('id') or ''))
    ]
    world = load_dataset('nrftw_world') or {}
    elements = load_dataset('nrftw_elements') or {}
    echoes = [
        {
            'id': str(boon.get('id')),
            'name': _world_record_name(boon),
            'description': strip_tags(localized_text(
                (boon.get('presentation') or {}).get('description')
            )).strip(),
            'rarity': (boon.get('gameplay') or {}).get('Rarity'),
            'image_url': _world_image_url('boons', str(boon.get('id'))),
        }
        for boon in world.get('boons') or []
        if valid_item_id(str(boon.get('id') or ''))
    ]
    gem_effect_sources = _gem_effect_sources()
    gems = [
        _present_gem(
            gem, item_map, revision, media_ids, gem_effect_sources,
        )
        for gem in _gem_records()
        if valid_item_id(str(gem.get('id') or ''))
    ]
    weapons.sort(key=lambda row: (row['name'].casefold(), row['id']))
    shields.sort(key=lambda row: (row['name'].casefold(), row['id']))
    quivers.sort(key=lambda row: (row['name'].casefold(), row['id']))
    armor.sort(key=lambda row: (row['name'].casefold(), row['id']))
    rings.sort(key=lambda row: (row['name'].casefold(), row['id']))
    runes.sort(key=lambda row: (row['name'].casefold(), row['id']))
    gems.sort(key=lambda row: (row['name'].casefold(), row['id']))
    echoes.sort(key=lambda row: (row['name'].casefold(), row['id']))
    response = JsonResponse({
        'snapshot': {
            'release_id': summary['release_id'],
            'steam_build_id': summary['steam_build_id'],
            'release_label': summary['release_label'],
            'release_channel': summary['release_channel'],
            'calculation_profile': calculation_profile(calculator_config),
        },
        'weapons': weapons,
        'shields': shields,
        'quivers': quivers,
        'armor': armor,
        'rings': rings,
        'runes': runes,
        'gems': gems,
        'gem_support': {
            'catalog': True,
            'artwork': True,
            'automatic_socket_calculations': True,
        },
        'equipment_rarities': rarity_rules,
        'echoes': echoes,
        'damage_schools': elements.get('damage_schools') or [],
        'status_buildups': [
            {
                'type': row.get('type'),
                'name': str(row.get('name') or '').replace('_', ' ').title(),
                'threshold': (row.get('threshold') or {}).get('decimal'),
                'recovery_rate': ((row.get('accumulating_state') or {}).get('RecoveryRate') or {}).get('decimal'),
                'drain_delay': ((row.get('accumulating_state') or {}).get('DrainDelay') or {}).get('decimal'),
            }
            for row in elements.get('buildup_types') or []
        ],
        'character': _nrftw_character_rules(),
        'limitations': [
            'Character-scaled weapon damage awaits a verified requirement and scaling fixture.',
            'Unconditional gem stat modifiers are applied; conditional effects and rolled enchantments are shown separately.',
        ],
    })
    response['Cache-Control'] = 'no-cache'
    return response


@require_GET
def api_nrftw_weapon_progression(request, item_id):
    """Return intrinsic level progression for one stable weapon ID."""
    if not valid_item_id(item_id):
        return JsonResponse({'error': 'Weapon not found'}, status=404)
    item = next(
        (row for row in _catalog_items()
         if row.get('id') == item_id and row.get('category') == 'weapon'),
        None,
    )
    calculations = load_dataset('nrftw_calculations') or {}
    calculation = next(
        (row for row in calculations.get('weapons', [])
         if row.get('item_id') == item_id),
        None,
    )
    if not item or not calculation:
        return JsonResponse({'error': 'Weapon not found'}, status=404)
    levels = [
        {
            'upgrade_level': level,
            'stats': _weapon_stats_at_level(calculation, level),
        }
        for level in range(1, 31)
    ]
    response = JsonResponse({
        'item_id': item_id,
        'name': item_name(item),
        'model': calculation.get('model'),
        'levels': levels,
    })
    response['Cache-Control'] = 'public, max-age=300'
    return response


@ratelimit(key='ip', rate='120/m', block=True)
@require_http_methods(['POST'])
def api_nrftw_builder_calculate(request):
    """Evaluate the decoded, currently supported NRFTW builder layers."""
    try:
        raw = json.loads(request.body)
        build = _nrftw_build_payload(raw)
    except PublicInputError as exc:
        return JsonResponse({"error": exc.public_message}, status=400)
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid build payload."}, status=400)
    config = load_dataset('nrftw_calculator_config') or {}
    calculations = load_dataset('nrftw_calculations') or {}
    if not config or not calculations:
        return JsonResponse({'error': 'Calculator data is unavailable'}, status=503)
    items = _catalog_items()
    gem_infusions = _selected_gem_effects(build, items)
    result = calculate_build(
        config, calculations, items, build, gem_effects=gem_infusions,
    )
    result['gem_infusions'] = gem_infusions
    result.setdefault('coverage', {})['gem_effect_descriptions'] = True
    result['coverage']['deterministic_gem_effects'] = True
    result['coverage']['conditional_gem_effects'] = False
    target = raw.get('target') if isinstance(raw.get('target'), dict) else {}
    target_armor = safe_int(target.get('armor'), 0, 0, 10000)
    elements = load_dataset('nrftw_elements') or {}
    reduction = resistance_reduction(elements, target_armor)
    result['target'] = {
        'armor': target_armor,
        'damage_reduction': round(reduction, 6),
        'damage_taken_multiplier': round(1 - reduction, 6),
    }
    result['snapshot'] = build['snapshot']
    response = JsonResponse(result)
    response['Cache-Control'] = 'no-store'
    return response


def _build_status(release_id, archived_at=None):
    status = release_lifecycle(
        release_id, manually_archived=bool(archived_at)
    )
    return {
        'key': status,
        'label': status.title(),
    }


def _revision_status(index, total, manually_archived=False):
    """Apply the Current -> Outdated -> Archived revision lifecycle."""
    if manually_archived or index < max(0, total - 2):
        key = 'archived'
    elif index == total - 1:
        key = 'current'
    else:
        key = 'outdated'
    return {'key': key, 'label': key.title()}


def _revision_summary(payload, release_id):
    """Return the compact player-facing fields used by build history cards."""
    catalog = load_release_dataset(release_id, 'nrftw_items') or {}
    item_labels = {
        str(row.get('id')): item_name(row)
        for row in catalog.get('items') or []
        if valid_item_id(str(row.get('id') or ''))
    }
    sets = payload.get('sets') if isinstance(payload, dict) else []
    sets = sets if isinstance(sets, list) else []

    def weapon_set_label(index):
        selected = sets[index] if index < len(sets) else {}
        selected = selected if isinstance(selected, dict) else {}
        weapon = item_labels.get(str(selected.get('weapon') or ''), 'Empty')
        offhand = item_labels.get(str(selected.get('offhand') or ''), '')
        return f'{weapon} / {offhand}' if offhand else weapon

    character = payload.get('character') if isinstance(payload, dict) else {}
    character = character if isinstance(character, dict) else {}
    return {
        'level': safe_int(character.get('level'), 1, 1, 100),
        'class_name': 'Coming with 1.0',
        'weapon_set_1': weapon_set_label(0),
        'weapon_set_2': weapon_set_label(1),
    }


def _calculate_build_revision(payload, release_id):
    """Reproduce source-backed totals from one immutable data release."""
    config = load_release_dataset(release_id, 'nrftw_calculator_config') or {}
    calculations = load_release_dataset(release_id, 'nrftw_calculations') or {}
    catalog = load_release_dataset(release_id, 'nrftw_items') or {}
    if not config or not calculations or not catalog.get('items'):
        return {
            'available': False,
            'reason': 'Historical calculator data is unavailable',
        }
    items = catalog.get('items') or []
    modifiers = load_release_dataset(release_id, 'nrftw_modifiers') or {}
    systems = load_release_dataset(release_id, 'nrftw_systems') or {}
    gem_effects = _selected_gem_effects(
        payload, items, _gem_effect_sources(modifiers, systems),
    )
    result = calculate_build(
        config, calculations, items, payload, gem_effects=gem_effects,
    )
    result['available'] = True
    return result


def _insert_build_revision(
    db, build_id, revision_number, release_id, schema_version, name,
    description, payload_json, tag, is_public, created_at, reason='save',
):
    try:
        payload = json.loads(payload_json)
    except (TypeError, ValueError, json.JSONDecodeError):
        payload = {}
    profile = str(payload.get('calculation_profile') or 'unversioned')[:128]
    calculation = _calculate_build_revision(payload, release_id)
    calculation_json = json.dumps(
        calculation, separators=(',', ':'), ensure_ascii=False
    )
    db.execute(text("""
        INSERT INTO sl_build_revisions
            (build_id, revision_number, catalog_release_id,
             calculation_profile, schema_version, name, description,
             payload_json, calculation_json, playstyle_tag, is_public,
             change_reason, created_at)
        VALUES
            (:build_id, :revision, :release_id, :profile, :schema, :name,
             :description, :payload, :calculation, :tag, :public, :reason,
             :created_at)
    """), {
        'build_id': build_id,
        'revision': revision_number,
        'release_id': release_id,
        'profile': profile,
        'schema': schema_version,
        'name': name,
        'description': description or '',
        'payload': payload_json,
        'calculation': calculation_json,
        'tag': tag,
        'public': 1 if is_public else 0,
        'reason': str(reason or 'save')[:32],
        'created_at': created_at,
    })


def _next_build_revision(db, build_id):
    current = db.execute(text("""
        SELECT MAX(revision_number) FROM sl_build_revisions
        WHERE build_id=:build_id
    """), {'build_id': build_id}).scalar() or 0
    return int(current) + 1


def _historical_build_labels(payload, release_id):
    """Create a player-facing, stable comparison surface for one revision."""
    catalog = load_release_dataset(release_id, 'nrftw_items') or {}
    item_labels = {
        str(row.get('id')): item_name(row)
        for row in catalog.get('items') or []
        if valid_item_id(str(row.get('id') or ''))
    }
    modifiers = load_release_dataset(release_id, 'nrftw_modifiers') or {}
    rune_labels = {
        str(row.get('id')): _modifier_name(row)
        for row in modifiers.get('runes') or []
        if valid_item_id(str(row.get('id') or ''))
    }
    world = load_release_dataset(release_id, 'nrftw_world') or {}
    echo_labels = {
        str(row.get('id')): _world_record_name(row)
        for row in world.get('boons') or []
        if valid_item_id(str(row.get('id') or ''))
    }

    def label(mapping, value):
        value = str(value or '')
        return mapping.get(value, 'Unavailable item') if value else 'Empty'

    rows = {
        'mode': ('Build', 'Run type', str(payload.get('run_mode') or 'leveling').title()),
    }
    character = payload.get('character') or {}
    rows['character.level'] = (
        'Character', 'Level', character.get('level', 1),
    )
    for attribute, value in (character.get('attributes') or {}).items():
        rows[f'character.{attribute}'] = (
            'Character', str(attribute).replace('_', ' ').title(), value,
        )
    for index, selected in enumerate(payload.get('sets') or []):
        set_number = index + 1
        rows[f'set.{index}.weapon'] = (
            f'Set {set_number}', 'Weapon', label(item_labels, selected.get('weapon')),
        )
        rows[f'set.{index}.level'] = (
            f'Set {set_number}', 'Equipment level', selected.get('level', 1),
        )
        rows[f'set.{index}.offhand'] = (
            f'Set {set_number}', 'Off hand', label(item_labels, selected.get('offhand')),
        )
        for rune_index, rune_id in enumerate(selected.get('runes') or []):
            rows[f'set.{index}.rune.{rune_index}'] = (
                f'Set {set_number}', f'Combat rune {rune_index + 1}',
                label(rune_labels, rune_id),
            )
    armor_levels = payload.get('armor_levels') or {}
    for slot, item_id in (payload.get('armor') or {}).items():
        title = str(slot).replace('_', ' ').title()
        rows[f'armor.{slot}'] = ('Armor', title, label(item_labels, item_id))
        rows[f'armor.{slot}.level'] = (
            'Armor', f'{title} level', armor_levels.get(slot, 1),
        )
    for index, item_id in enumerate(payload.get('rings') or []):
        rows[f'ring.{index}'] = (
            'Rings', f'Ring {index + 1}', label(item_labels, item_id),
        )
        raw_rolls = payload.get('ring_rolls') or []
        ring_rolls = (
            raw_rolls[index]
            if index < len(raw_rolls) and isinstance(raw_rolls[index], list)
            else []
        )
        for roll_index, roll in enumerate(ring_rolls):
            if not isinstance(roll, dict):
                continue
            stat = str(roll.get('stat') or '').replace('_', ' ').title()
            try:
                interval = round(float(roll.get('interval') or 0) * 100)
            except (TypeError, ValueError):
                interval = 0
            rows[f'ring.{index}.roll.{roll_index}'] = (
                'Rings', f'Ring {index + 1} effect {roll_index + 1}',
                f'{stat} ({interval}% roll)',
            )
    for index, rune_id in enumerate(payload.get('utility') or []):
        rows[f'utility.{index}'] = (
            'Utility runes', f'Utility rune {index + 1}',
            label(rune_labels, rune_id),
        )
    for target, rarity in (payload.get('rarities') or {}).items():
        rows[f'rarity.{target}'] = (
            'Equipment quality', target.replace('_', ' ').title(),
            str(rarity or 'common').title(),
        )
    for target, gem_ids in (payload.get('gems') or {}).items():
        target_label = target.replace('_', ' ').title()
        for index, gem_id in enumerate(gem_ids or []):
            rows[f'gem.{target}.{index}'] = (
                'Gem infusions', f'{target_label} gem {index + 1}',
                label(item_labels, gem_id),
            )
    for index, echo_id in enumerate(payload.get('echoes') or []):
        rows[f'echo.{index}'] = (
            'Crucible Echoes', f'Echo {index + 1}', label(echo_labels, echo_id),
        )
    return rows


def _compare_build_payloads(before, before_release, after, after_release):
    old = _historical_build_labels(before, before_release)
    new = _historical_build_labels(after, after_release)
    changes = []
    for key in sorted(set(old) | set(new)):
        old_row = old.get(key)
        new_row = new.get(key)
        old_value = old_row[2] if old_row else 'Empty'
        new_value = new_row[2] if new_row else 'Empty'
        if old_value == new_value:
            continue
        section, label = (new_row or old_row)[:2]
        changes.append({
            'section': section,
            'label': label,
            'before': old_value,
            'after': new_value,
        })
    return changes


def _calculation_comparison_labels(result):
    if not isinstance(result, dict) or result.get('available') is False:
        return {}
    rows = {}
    for name, value in (result.get('character') or {}).items():
        rows[f'character.{name}'] = (
            'Calculated character stats', str(name).replace('_', ' ').title(), value,
        )
    for weapon in result.get('weapons') or []:
        set_number = weapon.get('set') or 1
        for stat_type, value in (weapon.get('intrinsic') or {}).items():
            label = STAT_LABELS.get(safe_int(stat_type, -1), f'Stat {stat_type}')
            rows[f'weapon.{set_number}.{stat_type}'] = (
                f'Set {set_number} calculated weapon stats', label, value,
            )
        if weapon.get('character_scaled_damage') is not None:
            rows[f'weapon.{set_number}.scaled'] = (
                f'Set {set_number} calculated weapon stats',
                'Character-scaled damage', weapon['character_scaled_damage'],
            )
    for offhand in result.get('offhands') or []:
        set_number = offhand.get('set') or 1
        for name, value in (offhand.get('intrinsic') or {}).items():
            rows[f'offhand.{set_number}.{name}'] = (
                f'Set {set_number} calculated off-hand stats',
                str(name).replace('_', ' ').title(), value,
            )
    for name, value in (result.get('armor_totals') or {}).items():
        rows[f'armor.{name}'] = (
            'Calculated armor totals', str(name).replace('_', ' ').title(), value,
        )
    for name, value in (result.get('ring_totals') or {}).items():
        rows[f'rings.{name}'] = (
            'Calculated ring totals', str(name).replace('_', ' ').title(), value,
        )
    load = result.get('load') or {}
    for name in ('known_weight', 'capacity', 'name', 'ratio', 'stamina_recovery_multiplier'):
        if name in load:
            rows[f'load.{name}'] = (
                'Calculated equipment load',
                str(name).replace('_', ' ').title(), load[name],
            )
    return rows


def _compare_calculation_results(before, after):
    old = _calculation_comparison_labels(before)
    new = _calculation_comparison_labels(after)
    changes = []
    for key in sorted(set(old) | set(new)):
        old_row = old.get(key)
        new_row = new.get(key)
        old_value = old_row[2] if old_row else 'Unavailable'
        new_value = new_row[2] if new_row else 'Unavailable'
        if old_value == new_value:
            continue
        section, label = (new_row or old_row)[:2]
        changes.append({
            'section': section,
            'label': label,
            'before': old_value,
            'after': new_value,
        })
    return changes


def _nrftw_build_payload(raw_payload):
    """Validate and normalize one version-pinned NRFTW builder payload."""
    if not isinstance(raw_payload, dict):
        raise PublicInputError('Invalid build payload')
    summary = release_summary()
    if not summary:
        raise PublicInputError('NRFTW data snapshot is unavailable')

    items = _catalog_items()
    weapon_ids = {
        row['id'] for row in items
        if row.get('category') == 'weapon' and valid_item_id(row.get('id'))
    }
    shield_ids = {
        row['id'] for row in items
        if row.get('category') == 'shield' and valid_item_id(row.get('id'))
    }
    quiver_ids = {
        row['id'] for row in items
        if row.get('category') == 'quiver' and valid_item_id(row.get('id'))
    }
    offhand_ids = shield_ids | quiver_ids
    armor_ids = {slot: set() for slot in NRFTW_ARMOR_SLOTS}
    ring_ids = set()
    for row in items:
        category = str(row.get('category') or '').lower()
        if not valid_item_id(row.get('id')):
            continue
        if category in {'armor', 'armour'}:
            slot = _armor_slot(row)
            if slot in armor_ids:
                armor_ids[slot].add(row['id'])
        elif category in {'ring', 'trinket'}:
            ring_ids.add(row['id'])
    modifiers = load_dataset('nrftw_modifiers') or {}
    rune_utility = {
        str(row.get('id')): bool(row.get('utility'))
        for row in modifiers.get('runes', [])
        if valid_item_id(str(row.get('id') or ''))
    }
    echo_ids = {
        str(row.get('id'))
        for row in (load_dataset('nrftw_world') or {}).get('boons', [])
        if valid_item_id(str(row.get('id') or ''))
    }

    raw_sets = raw_payload.get('sets')
    if not isinstance(raw_sets, list):
        raw_sets = []
    sets = []
    for index in range(3):
        source = raw_sets[index] if index < len(raw_sets) and isinstance(raw_sets[index], dict) else {}
        weapon = str(source.get('weapon') or '')
        offhand = str(source.get('offhand') or '')
        raw_runes = source.get('runes') if isinstance(source.get('runes'), list) else []
        sets.append({
            'weapon': weapon if weapon in weapon_ids else '',
            'level': safe_int(source.get('level'), 1, 1, 30),
            'offhand': offhand if offhand in offhand_ids else '',
            'runes': [
                rune_id if rune_id in rune_utility and not rune_utility[rune_id] else ''
                for rune_id in (
                    str(raw_runes[position] or '') if position < len(raw_runes) else ''
                    for position in range(4)
                )
            ],
        })

    raw_utility = raw_payload.get('utility')
    if not isinstance(raw_utility, list):
        raw_utility = []
    utility = [
        rune_id if rune_utility.get(rune_id) is True else ''
        for rune_id in (
            str(raw_utility[position] or '') if position < len(raw_utility) else ''
            for position in range(4)
        )
    ]
    raw_armor = raw_payload.get('armor')
    if not isinstance(raw_armor, dict):
        raw_armor = {}
    armor = {
        slot: value if value in armor_ids[slot] else ''
        for slot in NRFTW_ARMOR_SLOTS
        for value in (str(raw_armor.get(slot) or ''),)
    }
    raw_armor_levels = raw_payload.get('armor_levels')
    if not isinstance(raw_armor_levels, dict):
        raw_armor_levels = {}
    armor_levels = {
        slot: safe_int(raw_armor_levels.get(slot), 1, 1, 30)
        for slot in NRFTW_ARMOR_SLOTS
    }
    raw_rings = raw_payload.get('rings')
    if not isinstance(raw_rings, list):
        raw_rings = []
    rings = [
        value if value in ring_ids else ''
        for value in (
            str(raw_rings[position] or '') if position < len(raw_rings) else ''
            for position in range(3)
        )
    ]
    raw_ring_rolls = raw_payload.get('ring_rolls')
    if not isinstance(raw_ring_rolls, list):
        raw_ring_rolls = []
    ring_rolls = []
    for index in range(3):
        source = (
            raw_ring_rolls[index]
            if index < len(raw_ring_rolls)
            and isinstance(raw_ring_rolls[index], list)
            else []
        )
        selected = []
        for row in source:
            if not isinstance(row, dict):
                continue
            stat = str(row.get('stat') or '')
            if stat not in NRFTW_RING_ROLL_STATS:
                continue
            if any(value['stat'] == stat for value in selected):
                continue
            try:
                interval = float(row.get('interval') or 0)
            except (TypeError, ValueError):
                interval = 0.0
            selected.append({
                'stat': stat,
                'interval': round(max(0.0, min(1.0, interval)), 6),
            })
            if len(selected) >= 2:
                break
        ring_rolls.append(selected if rings[index] else [])
    equipment_by_id = {
        str(row.get('id')): row for row in items
        if valid_item_id(str(row.get('id') or ''))
    }
    raw_rarities = raw_payload.get('rarities')
    if not isinstance(raw_rarities, dict):
        raw_rarities = {}
    rarities = {}
    for target in NRFTW_GEM_BUILD_TARGETS:
        if target.startswith('weapon_'):
            equipped_id = sets[int(target[-1])]['weapon']
        elif target.startswith('shield_'):
            offhand_id = sets[int(target[-1])]['offhand']
            equipped_id = offhand_id if offhand_id in shield_ids else ''
        else:
            equipped_id = armor.get(target.replace('armor_', ''), '')
        item = equipment_by_id.get(equipped_id)
        rarities[target] = _equipment_rarity(
            item, raw_rarities.get(target),
        ) if item else 'common'
    gem_items = {
        row['id']: row for row in items
        if valid_item_id(row.get('id')) and _is_gem_item(row)
    }
    gem_sources = _gem_effect_sources()
    gem_contexts = {
        gem_id: {
            effect['context_id']
            for effect in _gem_effects(item, gem_sources)
        }
        for gem_id, item in gem_items.items()
    }
    raw_gems = raw_payload.get('gems')
    if not isinstance(raw_gems, dict):
        raw_gems = {}
    rarity_rules = _equipment_rarity_rules()
    gems = {}
    for target, context_id in NRFTW_GEM_BUILD_TARGETS.items():
        source = raw_gems.get(target)
        if not isinstance(source, list):
            source = []
        capacity = _gem_socket_capacity(rarities[target], rarity_rules)
        selected = []
        for index in range(4):
            gem_id = str(source[index] or '') if index < len(source) else ''
            selected.append(
                gem_id
                if index < capacity
                and context_id in gem_contexts.get(gem_id, set())
                else ''
            )
        if target.startswith('weapon_'):
            equipped = bool(sets[int(target[-1])]['weapon'])
        elif target.startswith('shield_'):
            equipped = sets[int(target[-1])]['offhand'] in shield_ids
        else:
            equipped = bool(armor.get(target.replace('armor_', '')))
        gems[target] = selected if equipped else ['', '', '', '']
    character_rules = _nrftw_character_rules()
    raw_character = raw_payload.get('character')
    if not isinstance(raw_character, dict):
        raw_character = {}
    level_cap = safe_int(
        character_rules.get('release_level_cap'), 30, 1, 100
    )
    points_per_level = safe_int(
        character_rules.get('attribute_points_per_level'), 3, 1, 20
    )
    base_attribute = safe_int(
        character_rules.get('base_attribute'), 10, 1, 100
    )
    character_level = safe_int(
        raw_character.get('level'), level_cap, 1, level_cap
    )
    raw_attributes = raw_character.get('attributes')
    if not isinstance(raw_attributes, dict):
        raw_attributes = {}
    character_attributes = {
        attribute: safe_int(
            raw_attributes.get(attribute), base_attribute,
            base_attribute, 100,
        )
        for attribute in NRFTW_CHARACTER_ATTRIBUTES
    }
    spent_points = sum(
        value - base_attribute for value in character_attributes.values()
    )
    available_points = (character_level - 1) * points_per_level
    if spent_points > available_points:
        raise PublicInputError(
            f'Character attributes use {spent_points} points; '
            f'level {character_level} allows {available_points}'
        )
    run_mode = str(raw_payload.get('run_mode') or 'leveling')
    if run_mode not in {'leveling', 'crucible'}:
        run_mode = 'leveling'
    raw_echoes = raw_payload.get('echoes')
    if not isinstance(raw_echoes, list):
        raw_echoes = []
    echoes = []
    for value in raw_echoes:
        echo_id = str(value or '')
        if echo_id in echo_ids and echo_id not in echoes:
            echoes.append(echo_id)
        if len(echoes) >= 20:
            break
    return {
        'schema': NRFTW_BUILD_SCHEMA_VERSION,
        'snapshot': summary['release_id'],
        'calculation_profile': calculation_profile(
            load_dataset('nrftw_calculator_config') or {}
        )['id'],
        'sets': sets,
        'utility': utility,
        'armor': armor,
        'armor_levels': armor_levels,
        'rings': rings,
        'ring_rolls': ring_rolls,
        'rarities': rarities,
        'gems': gems,
        'character': {
            'level': character_level,
            'attributes': character_attributes,
        },
        'run_mode': run_mode,
        'echoes': echoes if run_mode == 'crucible' else [],
    }


@web_verified_required
@ratelimit(key='user', rate='50/h', block=True)
@require_http_methods(['GET', 'POST'])
def api_nrftw_builds(request):
    """List or save account-owned NRFTW builds in the generic build store."""
    uid = request.web_user.id
    if request.method == 'GET':
        with get_db_session() as db:
            archived_column = db.execute(text("""
                SELECT COUNT(*) FROM information_schema.COLUMNS
                WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='sl_builds_v2'
                  AND COLUMN_NAME='archived_at'
            """)).scalar() or 0
            revisions_table = db.execute(text("""
                SELECT COUNT(*) FROM information_schema.TABLES
                WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='sl_build_revisions'
            """)).scalar() or 0
            archived_select = (
                'archived_at' if archived_column else 'NULL AS archived_at'
            )
            revision_select = (
                '(SELECT COUNT(*) FROM sl_build_revisions r '
                'WHERE r.build_id=sl_builds_v2.id) AS revision_count'
                if revisions_table else '1 AS revision_count'
            )
            rows = db.execute(text(f"""
                SELECT id, name, playstyle_tag, is_public, share_token,
                       catalog_release_id, created_at, updated_at,
                       {archived_select}, {revision_select}
                FROM sl_builds_v2
                WHERE user_id=:uid AND game_key=:game
                ORDER BY updated_at DESC LIMIT 50
            """), {'uid': uid, 'game': NRFTW_BUILD_GAME_KEY}).mappings().all()
        builds = []
        for source in rows:
            row = dict(source)
            row['status'] = _build_status(
                row['catalog_release_id'], row.get('archived_at')
            )
            row['manually_archived'] = bool(row.get('archived_at'))
            row['revision_count'] = max(1, int(row.get('revision_count') or 0))
            builds.append(row)
        return JsonResponse({'builds': builds})

    try:
        data = json.loads(request.body)
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    name = sanitize_text(str(data.get('name') or '')[:200])
    if not name:
        return JsonResponse({'error': 'Build name required'}, status=400)
    description = sanitize_text(str(data.get('description') or '')[:1000])
    tag = str(data.get('playstyle_tag') or 'pve')
    if tag not in NRFTW_BUILD_TAGS:
        tag = 'pve'
    try:
        payload = _nrftw_build_payload(data.get('payload'))
    except PublicInputError as exc:
        return JsonResponse({"error": exc.public_message}, status=400)
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid build payload."}, status=400)
    payload_json = json.dumps(payload, separators=(',', ':'), ensure_ascii=False)
    build_id = safe_int(data.get('build_id'), None, 1)
    device_local_import = data.get('device_local_import') is True
    if device_local_import and build_id:
        return JsonResponse(
            {'error': 'A device-local import cannot update an account build'},
            status=400,
        )
    now = int(time.time())

    with get_db_session() as db:
        existing = None
        if build_id:
            existing = db.execute(text("""
                SELECT id, share_token, name, description, payload_json,
                       catalog_release_id, schema_version, playstyle_tag,
                       is_public, created_at, archived_at
                FROM sl_builds_v2
                WHERE id=:id AND user_id=:uid AND game_key=:game
                FOR UPDATE
            """), {'id': build_id, 'uid': uid, 'game': NRFTW_BUILD_GAME_KEY}).mappings().first()
            if not existing:
                return JsonResponse({'error': 'Build not found'}, status=404)
            conflict = db.execute(text("""
                SELECT id FROM sl_builds_v2
                WHERE user_id=:uid AND game_key=:game AND name=:name AND id<>:id
                LIMIT 1
            """), {'uid': uid, 'game': NRFTW_BUILD_GAME_KEY, 'name': name, 'id': build_id}).first()
            if conflict:
                return JsonResponse({'error': 'Another build already uses that name'}, status=409)
        elif device_local_import:
            existing = None
        else:
            existing = db.execute(text("""
                SELECT id, share_token, name, description, payload_json,
                       catalog_release_id, schema_version, playstyle_tag,
                       is_public, created_at, archived_at
                FROM sl_builds_v2
                WHERE user_id=:uid AND game_key=:game AND name=:name
                LIMIT 1 FOR UPDATE
            """), {'uid': uid, 'game': NRFTW_BUILD_GAME_KEY, 'name': name}).mappings().first()

        if existing:
            changed = any((
                existing['name'] != name,
                (existing['description'] or '') != description,
                existing['payload_json'] != payload_json,
                (existing['playstyle_tag'] or 'pve') != tag,
                bool(existing['is_public']) != bool(data.get('is_public')),
            ))
            if not changed:
                revision = max(1, _next_build_revision(db, existing['id']) - 1)
                return JsonResponse({
                    'ok': True,
                    'build_id': existing['id'],
                    'share_token': existing['share_token'],
                    'updated': True,
                    'renamed': False,
                    'revision': revision,
                    'status': _build_status(
                        existing['catalog_release_id'], existing['archived_at']
                    ),
                })
            next_revision = _next_build_revision(db, existing['id'])
            if next_revision == 1:
                _insert_build_revision(
                    db, existing['id'], 1, existing['catalog_release_id'],
                    existing['schema_version'], existing['name'],
                    existing['description'], existing['payload_json'],
                    existing['playstyle_tag'], existing['is_public'],
                    existing['created_at'], reason='imported',
                )
                next_revision = 2
            db.execute(text("""
                UPDATE sl_builds_v2
                SET name=:name, description=:description, payload_json=:payload,
                    catalog_release_id=:release_id, schema_version=:schema,
                    playstyle_tag=:tag, is_public=:public, updated_at=:now
                WHERE id=:id AND user_id=:uid AND game_key=:game
            """), {
                'name': name, 'description': description, 'payload': payload_json,
                'release_id': payload['snapshot'], 'schema': NRFTW_BUILD_SCHEMA_VERSION,
                'tag': tag, 'public': 1 if data.get('is_public') else 0,
                'now': now, 'id': existing['id'], 'uid': uid,
                'game': NRFTW_BUILD_GAME_KEY,
            })
            _insert_build_revision(
                db, existing['id'], next_revision, payload['snapshot'],
                NRFTW_BUILD_SCHEMA_VERSION, name, description, payload_json,
                tag, bool(data.get('is_public')), now,
                reason=(
                    'patch_update'
                    if existing['catalog_release_id'] != payload['snapshot']
                    else 'save'
                ),
            )
            advance_active_run_build_segments(
                db,
                user_id=uid,
                game_key=NRFTW_BUILD_GAME_KEY,
                build_id=existing['id'],
                build_version=next_revision,
                payload_json=payload_json,
                captured_at=now,
            )
            db.commit()
            return JsonResponse({
                'ok': True,
                'build_id': existing['id'],
                'share_token': existing['share_token'],
                'updated': True,
                'renamed': existing['name'] != name,
                'revision': next_revision,
                'status': _build_status(
                    payload['snapshot'], existing['archived_at']
                ),
            })

        count = db.execute(text("""
            SELECT COUNT(*) FROM sl_builds_v2
            WHERE user_id=:uid AND game_key=:game
        """), {'uid': uid, 'game': NRFTW_BUILD_GAME_KEY}).scalar() or 0
        if count >= 50:
            return JsonResponse({'error': 'Build limit reached (50 max)'}, status=429)
        if device_local_import:
            original_name = name
            suffix = 1
            while db.execute(text("""
                SELECT 1 FROM sl_builds_v2
                WHERE user_id=:uid AND game_key=:game AND name=:name LIMIT 1
            """), {
                'uid': uid, 'game': NRFTW_BUILD_GAME_KEY, 'name': name,
            }).first():
                suffix += 1
                label = f' (device {suffix})'
                name = original_name[:max(1, 200 - len(label))] + label
        token = secrets.token_urlsafe(10)
        db.execute(text("""
            INSERT INTO sl_builds_v2
                (user_id, game_key, catalog_release_id, schema_version,
                 name, description, payload_json, playstyle_tag, is_public,
                 share_token, upvotes, created_at, updated_at)
            VALUES
                (:uid, :game, :release_id, :schema, :name, :description,
                 :payload, :tag, :public, :token, 0, :now, :now)
        """), {
            'uid': uid, 'game': NRFTW_BUILD_GAME_KEY,
            'release_id': payload['snapshot'], 'schema': NRFTW_BUILD_SCHEMA_VERSION,
            'name': name, 'description': description, 'payload': payload_json,
            'tag': tag,
            'public': 0 if device_local_import else (1 if data.get('is_public') else 0),
            'token': token, 'now': now,
        })
        new_id = db.execute(text('SELECT LAST_INSERT_ID()')).scalar()
        _insert_build_revision(
            db, new_id, 1, payload['snapshot'], NRFTW_BUILD_SCHEMA_VERSION,
            name, description, payload_json, tag,
            False if device_local_import else bool(data.get('is_public')), now,
        )
        db.commit()
    return JsonResponse({
        'ok': True, 'build_id': new_id, 'share_token': token,
        'revision': 1, 'status': _build_status(payload['snapshot']),
    })


@require_GET
def api_nrftw_build_detail(request, share_token):
    """Return a public NRFTW build or an account owner's private build."""
    token = str(share_token or '')[:100]
    uid = request.session.get('web_user_id', -1)
    with get_db_session() as db:
        row = db.execute(text("""
            SELECT b.id, b.user_id, b.name, b.description, b.payload_json,
                   b.playstyle_tag, b.is_public, b.share_token,
                   b.catalog_release_id, b.schema_version, b.upvotes,
                   b.archived_at,
                   (SELECT COUNT(*) FROM sl_build_revisions r
                    WHERE r.build_id=b.id) AS revision_count,
                   u.username, u.avatar_url
            FROM sl_builds_v2 b
            JOIN web_users u ON u.id=b.user_id
            WHERE b.game_key=:game AND b.share_token=:token
              AND (b.is_public=1 OR b.user_id=:uid)
            LIMIT 1
        """), {'game': NRFTW_BUILD_GAME_KEY, 'token': token, 'uid': uid}).mappings().first()
    if not row:
        return JsonResponse({'error': 'Build not found or private'}, status=404)
    try:
        payload = json.loads(row['payload_json'])
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'error': 'Stored build is invalid'}, status=500)
    return JsonResponse({
        'id': row['id'], 'name': row['name'], 'description': row['description'] or '',
        'payload': payload, 'tag': row['playstyle_tag'],
        'is_public': bool(row['is_public']), 'share_token': row['share_token'],
        'snapshot': row['catalog_release_id'], 'schema': row['schema_version'],
        'upvotes': row['upvotes'] or 0, 'author': row['username'],
        'author_avatar': row['avatar_url'] or '', 'owned': row['user_id'] == uid,
        'status': _build_status(row['catalog_release_id'], row['archived_at']),
        'revision_count': max(1, int(row['revision_count'] or 0)),
    })


@require_GET
def api_nrftw_build_revisions(request, share_token):
    """List immutable revisions and optionally compare two of them."""
    token = str(share_token or '')[:100]
    uid = request.session.get('web_user_id', -1)
    with get_db_session() as db:
        build = db.execute(text("""
            SELECT id, user_id, name, description, payload_json,
                   playstyle_tag, is_public, catalog_release_id,
                   schema_version, created_at, archived_at
            FROM sl_builds_v2
            WHERE game_key=:game AND share_token=:token
              AND (is_public=1 OR user_id=:uid)
            LIMIT 1
        """), {
            'game': NRFTW_BUILD_GAME_KEY, 'token': token, 'uid': uid,
        }).mappings().first()
        if not build:
            return JsonResponse({'error': 'Build not found or private'}, status=404)
        revisions = db.execute(text("""
            SELECT revision_number, catalog_release_id, calculation_profile,
                   schema_version, name, description, payload_json,
                   calculation_json,
                   playstyle_tag, is_public, change_reason, created_at
            FROM sl_build_revisions
            WHERE build_id=:build_id
            ORDER BY revision_number ASC
        """), {'build_id': build['id']}).mappings().all()

    if not revisions:
        try:
            legacy_payload = json.loads(build['payload_json'])
        except (TypeError, ValueError, json.JSONDecodeError):
            legacy_payload = {}
        revisions = [{
            'revision_number': 1,
            'catalog_release_id': build['catalog_release_id'],
            'calculation_profile': legacy_payload.get(
                'calculation_profile', 'unversioned'
            ),
            'schema_version': build['schema_version'],
            'name': build['name'],
            'description': build['description'],
            'payload_json': build['payload_json'],
            'calculation_json': json.dumps(_calculate_build_revision(
                legacy_payload, build['catalog_release_id'],
            ), separators=(',', ':'), ensure_ascii=False),
            'playstyle_tag': build['playstyle_tag'],
            'is_public': build['is_public'],
            'change_reason': 'legacy',
            'created_at': build['created_at'],
        }]

    release_metadata = {
        str(row.get('release_id')): row for row in installed_releases()
    }
    presented = []
    for index, row in enumerate(revisions):
        release_id = str(row['catalog_release_id'] or '')
        try:
            revision_payload = json.loads(row['payload_json'])
        except (TypeError, ValueError, json.JSONDecodeError):
            revision_payload = {}
        metadata = release_metadata.get(release_id) or {}
        steam_build_id = str(metadata.get('steam_build_id') or '')
        if not steam_build_id:
            prefix = release_id.split('-', 1)[0]
            steam_build_id = prefix if prefix.isdigit() else ''
        release_channel = str(metadata.get('release_channel') or '')
        release_label = str(metadata.get('release_label') or '').replace(
            'snapshot', ''
        ).strip()
        if release_channel == 'early_access':
            patch_label = f'Early Access build {steam_build_id}'
        elif release_label and steam_build_id:
            patch_label = f'{release_label} · Steam build {steam_build_id}'
        elif steam_build_id:
            patch_label = f'Steam build {steam_build_id}'
        else:
            patch_label = 'Pinned game build'
        presented.append({
            'revision': row['revision_number'],
            'steam_build_id': steam_build_id,
            'patch_label': patch_label,
            'calculator_pinned': bool(row['calculation_profile']),
            'name': row['name'],
            'description': row['description'] or '',
            'summary': _revision_summary(revision_payload, release_id),
            'tag': row['playstyle_tag'],
            'reason': row['change_reason'],
            'created_at': row['created_at'],
            'status': _revision_status(
                index, len(revisions), bool(build['archived_at'])
            ),
        })
    response = {
        'build_id': build['id'],
        'owned': build['user_id'] == uid,
        'status': _build_status(
            build['catalog_release_id'], build['archived_at']
        ),
        'revisions': presented,
    }
    from_revision = safe_int(request.GET.get('from'), 0, 1)
    to_revision = safe_int(request.GET.get('to'), 0, 1)
    if from_revision and to_revision:
        by_number = {row['revision_number']: row for row in revisions}
        before = by_number.get(from_revision)
        after = by_number.get(to_revision)
        if not before or not after:
            return JsonResponse({'error': 'Build revision not found'}, status=404)
        try:
            before_payload = json.loads(before['payload_json'])
            after_payload = json.loads(after['payload_json'])
            before_calculation = json.loads(before['calculation_json'])
            after_calculation = json.loads(after['calculation_json'])
        except (TypeError, ValueError, json.JSONDecodeError):
            return JsonResponse({'error': 'Stored build revision is invalid'}, status=500)
        build_changes = _compare_build_payloads(
            before_payload, before['catalog_release_id'],
            after_payload, after['catalog_release_id'],
        )
        calculation_changes = _compare_calculation_results(
            before_calculation, after_calculation,
        )
        response['comparison'] = {
            'from': from_revision,
            'to': to_revision,
            'changes': [*build_changes, *calculation_changes],
            'build_changes': build_changes,
            'calculation_changes': calculation_changes,
        }
    return JsonResponse(response)


@web_verified_required
@ratelimit(key='user', rate='50/h', block=True)
@require_http_methods(['POST'])
def api_nrftw_build_archive(request, build_id):
    """Archive or restore a build without changing any stored revision."""
    build_id = safe_int(build_id, 0, 1)
    if not build_id:
        return JsonResponse({'error': 'Invalid build id'}, status=400)
    try:
        data = json.loads(request.body or b'{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    archived = bool(data.get('archived', True))
    archived_at = int(time.time()) if archived else None
    with get_db_session() as db:
        row = db.execute(text("""
            SELECT id, catalog_release_id FROM sl_builds_v2
            WHERE id=:id AND user_id=:uid AND game_key=:game
        """), {
            'id': build_id, 'uid': request.web_user.id,
            'game': NRFTW_BUILD_GAME_KEY,
        }).mappings().first()
        if not row:
            return JsonResponse({'error': 'Build not found'}, status=404)
        db.execute(text("""
            UPDATE sl_builds_v2 SET archived_at=:archived_at, updated_at=:now
            WHERE id=:id AND user_id=:uid AND game_key=:game
        """), {
            'archived_at': archived_at, 'now': int(time.time()),
            'id': build_id, 'uid': request.web_user.id,
            'game': NRFTW_BUILD_GAME_KEY,
        })
        db.commit()
    return JsonResponse({
        'ok': True,
        'status': _build_status(row['catalog_release_id'], archived_at),
    })


@web_verified_required
@ratelimit(key='user', rate='50/h', block=True)
@require_http_methods(['DELETE'])
def api_nrftw_build_delete(request, build_id):
    """Delete one account-owned NRFTW build by stable numeric ID."""
    build_id = safe_int(build_id, 0, 1)
    if not build_id:
        return JsonResponse({'error': 'Invalid build id'}, status=400)
    with get_db_session() as db:
        owned = db.execute(text("""
            SELECT id FROM sl_builds_v2
            WHERE id=:id AND user_id=:uid AND game_key=:game
        """), {
            'id': build_id,
            'uid': request.web_user.id,
            'game': NRFTW_BUILD_GAME_KEY,
        }).first()
        if not owned:
            return JsonResponse({'error': 'Build not found'}, status=404)
        db.execute(text("""
            DELETE FROM sl_build_revisions WHERE build_id=:id
        """), {'id': build_id})
        result = db.execute(text("""
            DELETE FROM sl_builds_v2
            WHERE id=:id AND user_id=:uid AND game_key=:game
        """), {
            'id': build_id,
            'uid': request.web_user.id,
            'game': NRFTW_BUILD_GAME_KEY,
        })
        db.commit()
    return JsonResponse({'ok': True})


@ensure_csrf_cookie
@add_web_user_context
def soulslike_wicked(request):
    """Player-facing NRFTW product home; data browsing lives in Game Database."""
    context = _base_context('soulslike_wicked')
    context['web_user'] = request.web_user
    return render(request, 'questlog_web/soulslike_wicked.html', context)


def nrftw_database_overview_data():
    """Build the existing NRFTW catalog overview for the shared database."""
    items = _catalog_items()
    category_counts = Counter(
        str(item.get('category') or 'unknown').lower() for item in items
    )
    counts = [
        {
            'key': category,
            'label': _category_label(category),
            'count': category_counts.get(category, 0),
            'url': _database_category_url('items', item_type=category),
        }
        for category in CATEGORY_ORDER
        if category_counts.get(category)
    ]
    media_revision = _media_revision()
    featured = []
    seen = set()
    for item in items:
        category = str(item.get('category') or 'unknown').lower()
        if category in seen or category in {'unknown', 'custom'}:
            continue
        featured.append(_present_item(item, media_revision))
        seen.add(category)
        if len(featured) == 6:
            break
    return {
        'nrftw_category_counts': counts,
        'nrftw_featured_items': featured,
        'nrftw_release_summary': release_summary(),
    }


@require_GET
def nrftw_database_legacy_redirect(request, category, domain=''):
    """Keep old public links working while making Game Database canonical."""
    pairs = [('game', 'nrftw'), ('category', category)]
    if category == 'items' and request.GET.get('category'):
        pairs.append(('item_type', request.GET['category']))
    if domain:
        pairs.append(('domain', domain))
    for key in request.GET:
        if key in {'game', 'category', 'item_type', 'domain'}:
            continue
        pairs.extend((key, value) for value in request.GET.getlist(key))
    return HttpResponsePermanentRedirect(
        f'{NRFTW_DATABASE_PATH}?{urlencode(pairs)}'
    )


@require_GET
def nrftw_database_item_legacy_redirect(request, item_slug):
    """Retire the standalone item path in favor of its database-owned URL."""
    target = f'/soulslike/database/no-rest-for-the-wicked/items/{item_slug}/'
    if request.GET:
        target = f'{target}?{request.GET.urlencode()}'
    return HttpResponsePermanentRedirect(target)


@require_GET
def nrftw_database_boss_legacy_redirect(request, boss_slug):
    """Retire the standalone boss path in favor of its database-owned URL."""
    target = f'/soulslike/database/no-rest-for-the-wicked/bosses/{boss_slug}/'
    if request.GET:
        target = f'{target}?{request.GET.urlencode()}'
    return HttpResponsePermanentRedirect(target)


@ensure_csrf_cookie
@add_web_user_context
def nrftw_items(request):
    """Search validated snapshot records without exposing imported prose."""
    context = _base_context('soulslike_wicked_items')
    context['web_user'] = request.web_user
    query = request.GET.get('q', '').strip()[:100]
    category = request.GET.get('item_type', '').strip().lower()[:32]
    if not category and not request.path.startswith(NRFTW_DATABASE_PATH):
        category = request.GET.get('category', '').strip().lower()[:32]
    if category and category not in CATEGORY_ORDER:
        category = ''

    rows = []
    media_revision = _media_revision()
    for item in _catalog_items():
        item_category = str(item.get('category') or 'unknown').lower()
        name = item_name(item)
        internal = str((item.get('presentation') or {}).get('internal_name') or '')
        if category and item_category != category:
            continue
        if query and query.casefold() not in f'{name} {internal} {item["id"]}'.casefold():
            continue
        rows.append(_present_item(item, media_revision))
    rows.sort(key=lambda row: (row['name'].casefold(), row['id']))

    paginator = Paginator(rows, 48)
    page = paginator.get_page(request.GET.get('page', 1))
    context.update({
        'page_obj': page,
        'query': query,
        'selected_category': category,
        'categories': [
            {'key': value, 'label': _category_label(value)}
            for value in CATEGORY_ORDER
        ],
        'result_count': paginator.count,
    })
    return render(request, 'questlog_web/nrftw_items.html', context)


def _item_id_from_slug(item_slug):
    item_id = item_slug.rsplit('-', 1)[-1]
    return item_id if valid_item_id(item_id) else None


@ensure_csrf_cookie
@add_web_user_context
def nrftw_item_detail(request, item_slug):
    """Show one item using its stable unsigned 64-bit string ID."""
    item_id = _item_id_from_slug(item_slug)
    if not item_id:
        raise Http404('NRFTW item not found')
    items = _catalog_items()
    item_map = {row.get('id'): row for row in items}
    item = item_map.get(item_id)
    modifiers = load_dataset('nrftw_modifiers') or {}
    canonical_runes = _canonical_runes(modifiers.get('runes', []))
    orphan_rune = next((
        row for row in canonical_runes
        if item_id in (row.get('_alias_ids') or [str(row.get('id') or '')])
    ), None)
    orphan_gem = next((
        row for row in _gem_records()
        if str(row.get('id') or '') == item_id
    ), None)
    if not item and orphan_rune:
        item = {
            'id': item_id, 'category': 'rune',
            'presentation': orphan_rune.get('presentation') or {
                'internal_name': _modifier_name(orphan_rune),
            },
        }
    if not item and orphan_gem:
        item = {
            **orphan_gem, 'id': item_id, 'category': 'gem',
        }
    if not item:
        raise Http404('NRFTW item not found')
    canonical = _item_url(item)
    if request.path != canonical:
        return HttpResponsePermanentRedirect(canonical)

    context = _base_context('soulslike_wicked_items')
    context['web_user'] = request.web_user
    revision = _media_revision()
    media_ids = {
        record.get('item_id')
        for record in (load_dataset('nrftw_media') or {}).get('media', [])
        if isinstance(record, dict)
    }
    context['item'] = _present_item(item, revision)
    context['item_back_link'] = _item_back_link(item)
    context['gameplay_facts'] = _gameplay_facts(item)

    gem = next(
        (row for row in _gem_records() if str(row.get('id') or '') == item_id),
        None,
    )
    if gem or _is_gem_item(item):
        gem = gem or item
        context['item_back_link'] = _item_back_link(item, is_gem=True)
        context['gem_detail'] = _present_gem(
            gem, item_map, revision, media_ids, _gem_effect_sources(),
        )

    release = context.get('release') or {}
    context['equipment_detail'] = _equipment_detail(
        item,
        item_map,
        load_dataset('nrftw_calculator_config') or {},
        canonical_runes,
        revision,
        media_ids,
        release.get('steam_build_id'),
    )
    if str(item.get('category') or '').lower() == 'recipe':
        context['recipe_outputs'] = _recipe_outputs(
            item, items, item_map, revision, media_ids,
        )
    rune = next(
        (row for row in canonical_runes if item_id in (row.get('_alias_ids') or [])),
        None,
    )
    if rune:
        context['item_back_link'] = _item_back_link(item, is_rune=True)
        context['rune_detail'] = _present_rune(
            rune,
            item_map,
            revision,
            _weapon_class_groups(items, revision, media_ids),
        )

    calculations = load_dataset('nrftw_calculations') or {}
    weapon_calc = next(
        (row for row in calculations.get('weapons', []) if row.get('item_id') == item_id),
        None,
    )
    if weapon_calc:
        selected_levels = []
        for level in weapon_calc.get('levels', []):
            if level.get('upgrade_level') not in {1, 10, 20, 30}:
                continue
            stats = {
                STAT_LABELS.get(stat.get('stat_type'), str(stat.get('stat_type'))):
                (stat.get('value') or {}).get('decimal')
                for stat in level.get('stats', [])
                if stat.get('stat_type') in STAT_LABELS
            }
            selected_levels.append({
                'level': level['upgrade_level'],
                'stats': stats,
            })
        context['weapon_calculation'] = {
            'model': weapon_calc.get('model'),
            'weapon_type': weapon_calc.get('weapon_type'),
            'levels': selected_levels,
        }
    return render(request, 'questlog_web/nrftw_item_detail.html', context)


@ensure_csrf_cookie
@add_web_user_context
def nrftw_weapons(request):
    """List intrinsic weapon values joined by stable item ID."""
    context = _base_context('soulslike_wicked_weapons')
    context['web_user'] = request.web_user
    query = request.GET.get('q', '').strip()[:100]
    selected_type = slugify(request.GET.get('type', '').strip())[:80]
    item_map = {item['id']: item for item in _catalog_items()}
    calculations = load_dataset('nrftw_calculations') or {}
    media_revision = _media_revision()
    weapons = []
    for calculation in calculations.get('weapons', []):
        item = item_map.get(calculation.get('item_id'))
        if not item:
            continue
        presented = _present_item(item, media_revision)
        weapon_class = str((item.get('weapon') or {}).get('class') or 'unknown')
        presented['filter_type'] = slugify(weapon_class)
        if selected_type and presented['filter_type'] != selected_type:
            continue
        if query and query.casefold() not in presented['name'].casefold():
            continue
        levels = {row.get('upgrade_level'): row for row in calculation.get('levels', [])}

        def stat_value(level, stat_type):
            for stat in (levels.get(level) or {}).get('stats', []):
                if stat.get('stat_type') == stat_type:
                    return (stat.get('value') or {}).get('decimal')
            return None

        presented.update({
            'weapon_type': calculation.get('weapon_type'),
            'damage_1': stat_value(1, 0),
            'damage_30': stat_value(30, 0),
            'weight': stat_value(1, 4),
            'stamina_cost': stat_value(1, 2),
        })
        weapons.append(presented)
    weapons.sort(key=lambda row: (row['name'].casefold(), row['id']))
    weapon_types = sorted({
        (slugify(str((item.get('weapon') or {}).get('class') or 'unknown')),
         str((item.get('weapon') or {}).get('class') or 'unknown').replace('_', ' ').title())
        for item in item_map.values() if item.get('category') == 'weapon'
    }, key=lambda row: row[1].casefold())
    paginator = Paginator(weapons, 40)
    context.update({
        'page_obj': paginator.get_page(request.GET.get('page', 1)),
        'query': query,
        'result_count': paginator.count,
        'selected_type': selected_type,
        'filter_types': weapon_types,
    })
    return render(request, 'questlog_web/nrftw_weapons.html', context)


def _nrftw_equipment_page(request, catalog_kind):
    """Render an icon-first equipment index from the active release."""
    settings = {
        'armor': {
            'title': 'Armor', 'active_page': 'soulslike_wicked_armor',
            'categories': {'armor', 'armour'},
            'empty': 'Armor was not included in this build export.',
        },
        'rings': {
            'title': 'Rings', 'active_page': 'soulslike_wicked_rings',
            'categories': {'ring', 'trinket'},
            'empty': 'Rings were not included in this build export.',
        },
        'quivers': {
            'title': 'Quivers', 'active_page': 'soulslike_wicked_quivers',
            'categories': {'quiver'},
            'empty': 'Quivers were not included in this build export.',
        },
        'runes': {
            'title': 'Runes', 'active_page': 'soulslike_wicked_runes',
            'categories': set(), 'empty': 'No runes matched your search.',
        },
        'gems': {
            'title': 'Gems', 'active_page': 'soulslike_wicked_gems',
            'categories': set(), 'empty': 'No gems matched your search.',
        },
    }[catalog_kind]
    context = _base_context(settings['active_page'])
    context['web_user'] = request.web_user
    query = request.GET.get('q', '').strip()[:100]
    selected_type = slugify(request.GET.get('type', '').strip())[:80]
    media_revision = _media_revision()
    items = _catalog_items()
    item_map = {item['id']: item for item in items}
    rows = []

    if catalog_kind == 'runes':
        modifiers = load_dataset('nrftw_modifiers') or {}
        weapon_classes = _weapon_class_groups(items, media_revision)
        rows = [
            _present_rune(rune, item_map, media_revision, weapon_classes)
            for rune in _canonical_runes(modifiers.get('runes', []))
            if valid_item_id(str(rune.get('id') or ''))
        ]
        for row in rows:
            row['filter_types'] = (
                ['utility'] if row['utility'] else [
                    slugify(group['label'])
                    for group in row.get('compatible_classes') or []
                ] or ['equipment']
            )
        context['duplicate_records_collapsed'] = (
            len(modifiers.get('runes', [])) - len(rows)
        )
    elif catalog_kind == 'gems':
        effect_sources = _gem_effect_sources()
        rows = [
            _present_gem(
                gem, item_map, media_revision,
                effect_sources=effect_sources,
            )
            for gem in _gem_records()
            if valid_item_id(str(gem.get('id') or ''))
        ]
    else:
        for item in items:
            category = str(item.get('category') or '').lower()
            if category not in settings['categories']:
                continue
            presented = _present_item(item, media_revision)
            if catalog_kind == 'armor':
                armor = item.get('armor') or {}
                presented['slot'] = _armor_slot(item).replace('_', ' ').title()
                material_type = (item.get('item_types') or {}).get('MaterialType')
                presented['armor_class'] = NRFTW_ARMOR_WEIGHT_CLASSES.get(
                    material_type, 'Unknown',
                )
                presented['filter_types'] = [slugify(presented['armor_class'])]
            elif catalog_kind == 'quivers':
                presented['quiver_type'] = (item.get('item_types') or {}).get('QuiverType')
                presented['filter_types'] = [str(presented['quiver_type'] or 'unknown')]
            elif catalog_kind == 'rings':
                presented['filter_types'] = ['ring']
            rows.append(presented)

    if query:
        rows = [row for row in rows if query.casefold() in row['name'].casefold()]
    filter_choices = sorted({
        value
        for row in rows
        for value in row.get('filter_types') or []
    })
    if selected_type:
        rows = [row for row in rows if selected_type in (row.get('filter_types') or [])]
    rows.sort(key=lambda row: (row['name'].casefold(), row['id']))
    paginator = Paginator(rows, 40)
    context.update({
        'catalog_kind': catalog_kind,
        'catalog_title': settings['title'],
        'empty_message': settings['empty'],
        'page_obj': paginator.get_page(request.GET.get('page', 1)),
        'query': query,
        'result_count': paginator.count,
        'selected_type': selected_type,
        'filter_types': [
            {'value': value, 'label': value.replace('-', ' ').title()}
            for value in filter_choices
        ],
    })
    return render(request, 'questlog_web/nrftw_equipment.html', context)


@ensure_csrf_cookie
@add_web_user_context
def nrftw_armor(request):
    return _nrftw_equipment_page(request, 'armor')


@ensure_csrf_cookie
@add_web_user_context
def nrftw_rings(request):
    return _nrftw_equipment_page(request, 'rings')


@ensure_csrf_cookie
@add_web_user_context
def nrftw_quivers(request):
    return _nrftw_equipment_page(request, 'quivers')


@ensure_csrf_cookie
@add_web_user_context
def nrftw_runes(request):
    return _nrftw_equipment_page(request, 'runes')


@ensure_csrf_cookie
@add_web_user_context
def nrftw_gems(request):
    return _nrftw_equipment_page(request, 'gems')


@ensure_csrf_cookie
@add_web_user_context
def nrftw_world(request, domain=''):
    """Browse player-facing world, realm, and character systems."""
    world = load_dataset('nrftw_world') or {}
    systems = load_dataset('nrftw_systems') or {}
    gathering = load_dataset('nrftw_gathering') or {}
    world_summary = world.get('summary') or {}
    systems_summary = systems.get('summary') or {}
    gathering_summary = gathering.get('summary') or {}
    domains = []
    for key, settings in NRFTW_WORLD_DOMAINS.items():
        if key not in NRFTW_WORLD_PUBLIC_KEYS:
            continue
        title, description, icon, source, dataset_key, group = settings
        payload = (
            systems if source == 'systems'
            else gathering if source == 'gathering'
            else world
        )
        summary = (
            systems_summary if source == 'systems'
            else gathering_summary if source == 'gathering'
            else world_summary
        )
        raw_count = (
            sum(bool((row.get('presentation') or {}).get('name')) for row in payload.get(dataset_key) or [])
            if key == 'challenges'
            else len({
                (row.get('gameplay') or {}).get('GameplayBalanceRegion')
                for row in payload.get(dataset_key) or []
                if isinstance((row.get('gameplay') or {}).get('GameplayBalanceRegion'), int)
            })
            if key == 'regions'
            else summary.get(dataset_key, len(payload.get(dataset_key) or []))
        )
        if key == 'activities':
            raw_count = len({
                _world_record_name(row).casefold()
                for row in world.get('activities') or []
                if (row.get('gameplay') or {}).get('ActivityType') == 60
                and localized_text((row.get('presentation') or {}).get('name'))
            })
        elif key == 'world_events':
            raw_count = len({
                _world_record_name(row).casefold()
                for row in world.get('activities') or []
                if (row.get('gameplay') or {}).get('ActivityType') in {40, 90}
                and localized_text((row.get('presentation') or {}).get('name'))
            })
        elif key == 'challenges':
            raw_count = len({
                _world_record_name(row).casefold()
                for row in systems.get('challenges') or []
                if localized_text((row.get('presentation') or {}).get('name'))
            })
        count_suffix = {
            'regions': 'regions', 'gathering': 'nodes', 'challenges': 'challenge types',
            'town_projects': 'project tracks', 'activities': 'bounties',
            'world_events': 'event types', 'upgrades': 'upgrade paths',
        }.get(key, 'entries')
        domains.append({
            'key': key,
            'slug': key.replace('_', '-'),
            'title': title,
            'description': description,
            'purpose': description,
            'icon': icon,
            'source': source,
            'dataset_key': dataset_key,
            'group': group,
            'count': raw_count,
            'count_label': f'{raw_count:,} {count_suffix}',
            'url': _database_category_url(
                'world', domain=key.replace('_', '-'),
            ),
        })
    domain_key = str(domain or '').replace('-', '_')
    if domain_key and domain_key not in NRFTW_WORLD_DOMAINS:
        raise Http404('NRFTW world category not found')
    if domain_key and domain_key not in NRFTW_WORLD_PUBLIC_KEYS:
        return HttpResponsePermanentRedirect(_database_category_url('world'))

    context = _base_context('soulslike_wicked_world')
    context['web_user'] = request.web_user
    context['domains'] = domains
    context['world_summary'] = {
        **world_summary, **systems_summary, **gathering_summary,
    }
    context['gathering_node_count'] = gathering_summary.get('nodes', 0)
    context['world_sections'] = [
        {
            'key': 'explore', 'title': 'Explore the world',
            'description': 'Decide where to go and what you can find there.',
            'domains': [row for row in domains if row['group'] == 'explore'],
        },
        {
            'key': 'progress', 'title': 'Track progression',
            'description': 'Plan Realm upgrades and see repeatable objectives without duplicate definitions.',
            'domains': [row for row in domains if row['group'] == 'progress'],
        },
        {
            'key': 'build', 'title': 'Build and prepare',
            'description': 'Compare permanent upgrades, temporary Crucible choices, and supporting systems.',
            'domains': [row for row in domains if row['group'] == 'build'],
        },
    ]
    entity_rows = (load_dataset('nrftw_entities') or {}).get('entities') or []
    boss_groups = _boss_groups([row for row in entity_rows if row.get('kind') == 'boss'])
    context['world_quick_actions'] = [
        {
            'title': 'Explore by region', 'description': 'Bosses, enemies, locations, and materials together.',
            'count_label': next((row['count_label'] for row in domains if row['key'] == 'regions'), ''),
            'icon': 'fa-map-location-dot',
            'url': _database_category_url('world', domain='regions'),
        },
        {
            'title': 'Prepare for a boss', 'description': 'Compare combat profiles, regions, and actual drops.',
            'count_label': f'{len(boss_groups):,} encounters',
            'icon': 'fa-skull', 'url': _database_category_url('bosses'),
        },
        {
            'title': 'Find materials', 'description': 'Search by material, gathering method, or region.',
            'count_label': f"{gathering_summary.get('nodes', 0):,} placed nodes",
            'icon': 'fa-pickaxe',
            'url': _database_category_url('world', domain='gathering'),
        },
    ]
    context['active_domain'] = domain_key
    context['active_domain_info'] = next(
        (row for row in domains if row['key'] == domain_key), None,
    )
    context['query'] = request.GET.get('q', '').strip()[:100]
    context['selected_filter'] = request.GET.get('filter', '').strip()[:50]
    if domain_key:
        info = context['active_domain_info']
        payload = (
            systems if info['source'] == 'systems'
            else gathering if info['source'] == 'gathering'
            else world
        )
        item_map = {item['id']: item for item in _catalog_items()}
        media_revision = _media_revision()
        activity_map = {
            str(row.get('id')): row for row in world.get('activities') or []
        }
        if domain_key == 'regions':
            rows = _region_rows(
                systems.get('map_regions') or [],
                entity_rows,
                gathering.get('nodes') or [],
                item_map,
                media_revision,
            )
        elif domain_key == 'gathering':
            rows = _gathering_material_rows(
                gathering.get('nodes') or [], item_map, media_revision,
            )
            context['filter_label'] = 'Gathering method'
            context['filter_options'] = sorted({
                method for row in rows for method in row.get('methods') or []
            })
            if context['selected_filter']:
                rows = [
                    row for row in rows
                    if context['selected_filter'] in (row.get('methods') or [])
                ]
        elif info['source'] == 'systems':
            source_records = payload.get(info['dataset_key']) or []
            if domain_key == 'challenges':
                source_records = [
                    row for row in source_records
                    if (row.get('presentation') or {}).get('name')
                ]
            rows = [
                _present_system_record(domain_key, record, item_map, media_revision)
                for record in source_records
            ]
            if domain_key == 'challenges':
                rows = _collapse_player_variants(rows, 'objective variants')
        else:
            source_records = payload.get(info['dataset_key']) or []
            if domain_key == 'activities':
                source_records = [
                    row for row in source_records
                    if (row.get('gameplay') or {}).get('ActivityType') == 60
                    and localized_text((row.get('presentation') or {}).get('name'))
                ]
            elif domain_key == 'world_events':
                source_records = [
                    row for row in source_records
                    if (row.get('gameplay') or {}).get('ActivityType') in {40, 90}
                    and localized_text((row.get('presentation') or {}).get('name'))
                ]
            rows = [
                _present_world_record(
                    domain_key, record, item_map, media_revision, activity_map,
                )
                for record in source_records
            ]
            if domain_key == 'activities':
                rows = _collapse_player_variants(rows, 'rotating variants')
            if domain_key == 'town_projects':
                rows.sort(key=lambda row: row['name'].casefold())
        if context['query']:
            needle = context['query'].casefold()
            rows = [row for row in rows if needle in row['search_text'].casefold()]
        paginator = Paginator(rows, 36)
        context['page_obj'] = paginator.get_page(request.GET.get('page', 1))
        context['result_count'] = paginator.count
    return render(request, 'questlog_web/nrftw_world.html', context)


@ensure_csrf_cookie
@add_web_user_context
def nrftw_bosses(request):
    """Browse player-facing encounters while preserving internal variants."""
    context = _base_context('soulslike_wicked_bosses')
    context['web_user'] = request.web_user
    query = request.GET.get('q', '').strip()[:100]
    entities = (load_dataset('nrftw_entities') or {}).get('entities', [])
    all_bosses = [row for row in entities if row.get('kind') == 'boss']
    bosses = _boss_groups(all_bosses)
    if query:
        bosses = [
            boss for boss in bosses
            if query.casefold() in boss['search_text'].casefold()
        ]
    paginator = Paginator(bosses, 36)
    page_obj = paginator.get_page(request.GET.get('page', 1))
    context.update({
        'bosses': page_obj,
        'page_obj': page_obj,
        'query': query,
        'result_count': paginator.count,
        'entity_count': len(entities),
        'variant_count': len(all_bosses),
    })
    return render(request, 'questlog_web/nrftw_bosses.html', context)


@ensure_csrf_cookie
@add_web_user_context
def nrftw_boss_detail(request, boss_slug):
    """Show the currently decoded fields for one stable boss variant."""
    entity_id = _item_id_from_slug(boss_slug)
    if not entity_id:
        raise Http404('NRFTW boss not found')
    entity_payload = load_dataset('nrftw_entities') or {}
    entities = entity_payload.get('entities', [])
    entity = next(
        (row for row in entities if row.get('id') == entity_id and row.get('kind') == 'boss'),
        None,
    )
    if not entity:
        raise Http404('NRFTW boss not found')
    canonical = _entity_url(entity)
    if request.path != canonical:
        return HttpResponsePermanentRedirect(canonical)
    context = _base_context('soulslike_wicked_bosses')
    context['web_user'] = request.web_user
    boss = _present_entity(entity)
    item_map = {item['id']: item for item in _catalog_items()}
    media_revision = _media_revision()
    requested_level = safe_int(
        request.GET.get('level'), default=15, min_val=1, max_val=100,
    )
    systems = load_dataset('nrftw_systems') or {}
    modifier_names = {
        str(row.get('id')): str((row.get('presentation') or {}).get('internal_name') or '')
        for row in systems.get('status_modifiers') or []
    }
    boss['combat'] = _present_combat_profile(
        entity, requested_level, modifier_names,
    )
    boss['affix_count'] = len(boss['combat']['affixes'])
    region_names = {}
    for region in systems.get('map_regions') or []:
        code = (region.get('gameplay') or {}).get('GameplayBalanceRegion')
        if isinstance(code, int):
            name = _player_region_name(_world_record_name(region))
            region_names.setdefault(code, [])
            if name not in region_names[code]:
                region_names[code].append(name)
    boss['regions'] = sorted({
        _region_display_name(region_names.get(code, set()))
        for code in boss.get('region_codes') or []
        if region_names.get(code)
    })
    boss['resolved_loot_tables'] = _present_resolved_loot(
        entity,
        entity_payload.get('loot_tables') or {},
        item_map,
        media_revision,
    )
    boss['drop_row_count'] = sum(
        row['row_count'] for row in boss['resolved_loot_tables']
    )
    boss['drops'] = [
        presented for drop in (entity.get('drops') or [])
        for presented in (_present_drop(drop, item_map, media_revision),)
        if presented
    ]
    variants = [
        row for row in _boss_groups(entities)
        if row['name'].casefold() == boss['name'].casefold()
    ]
    context['boss'] = boss
    context['encounter'] = variants[0] if variants else boss
    context['variants'] = context['encounter'].get('variants', [boss])
    return render(request, 'questlog_web/nrftw_boss_detail.html', context)
