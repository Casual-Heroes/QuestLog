# QuestLog Web - template renderers (GET only, return render())

import json
import logging
import math
import random
import re
import time
import unicodedata
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote, urlencode, urlparse

from django.shortcuts import render, redirect
from django.http import FileResponse, Http404, HttpResponse, JsonResponse
from django.views.decorators.csrf import ensure_csrf_cookie, csrf_exempt
from django.views.decorators.http import require_GET, require_http_methods
from django.conf import settings as django_settings
from django.core.cache import cache
from django_ratelimit.decorators import ratelimit
from sqlalchemy import or_, and_, text, bindparam, func
from sqlalchemy.exc import SQLAlchemyError

from .models import (
    WebCreatorProfile, PlatformType, WebLFGGroup, WebLFGMember,
    WebServerPoll, WebServerPollOption, WebServerPollVote,
    WebFluxerLfgGroup, WebFluxerLfgConfig, WebFluxerGuildSettings,
    WebCommunity, WebCommunityMember, WebFluxerRssFeed, WebFluxerRssArticle, WebFluxerRaffle, WebFluxerRaffleEntry,
    WebFluxerLfgGame, WebFluxerLfgMember,
    WebFluxerFoundGame, WebFluxerGameSearchConfig,
    WebTestimonial,
)
from app.db import get_db_session
from app.utils.secure_http import steam_api_get
from .helpers import (
    web_login_required, web_verified_required, api_login_required, require_verified, add_web_user_context, safe_int, EXCLUDED_USER_IDS,
    fluxer_login_required, create_notification, sanitize_text, get_web_user,
    _is_valid_giphy_url, community_creation_access, get_client_ip,
    public_game_label,
)
from .fluxer_webhooks import queue_lfg_embed_edit_for_group as _queue_lfg_embed_edit
from .community_identity import (
    dedupe_community_rows,
    logical_community_count,
    logical_community_key,
)
from .lfg_service import (
    LFGError,
    join_group as join_canonical_lfg,
    leave_group as leave_canonical_lfg,
    remove_member as remove_canonical_lfg_member,
    set_co_leaders as set_canonical_lfg_co_leaders,
    transition_group as transition_canonical_lfg,
    hide_group_activity_posts,
    update_group as update_canonical_lfg,
    update_member as update_canonical_lfg_member,
)
from .soulslike_boss_catalog import supplemental_bosses
from .listener_credentials import (
    consume_issued_api_key,
    hash_listener_secret,
    remember_issued_api_key,
)
from .lfg_delivery import (
    read_webhook_secret,
    store_webhook_secret,
    validate_community_webhook_url,
)
from .soulslike_build_history import (
    HISTORY_TABLE as SL_BUILD_HISTORY_TABLE,
    canonical_snapshot as _canonical_sl_build_snapshot,
    compare_snapshots as _compare_sl_build_snapshots,
    present_history as _present_sl_build_history,
    prune_history as _prune_sl_build_history,
    record_snapshot as _record_sl_build_snapshot,
    snapshot_from_row as _sl_build_snapshot_from_row,
    snapshot_summaries as _sl_build_snapshot_summaries,
)
from .soulslike_run_snapshots import advance_active_run_build_segments
from .soulslike_intelligence import owned_run_trends
from .soulslike_physick_contracts import (
    ERR_DETERMINISTIC_PHYSICK_OVERLAYS,
)
from .er_err_site_release import item_icon_url, map_kind_icon_url, map_payload, public_asset

logger = logging.getLogger(__name__)


def _er_err_icon(game, category, name, fallback=""):
    return item_icon_url(game, category, name) or fallback or ""


_LISTENER_OAUTH_STATE_RE = re.compile(r'^[A-Za-z0-9_-]{43,128}$')


_ERR_BUILDER_REGULATION_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'err_builder_regulation_v2_3_5_3.json'
)
_ERR_CLASS_LOADOUT_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'err_class_starting_loadouts_v2_3_5_0.json'
)
_ERR_SUPPLEMENTAL_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'err_supplemental_v2_3_5_0.json'
)
_VANILLA_CLASS_LOADOUT_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'vanilla_class_starting_loadouts_v1_17_1.json'
)
_ERR_ENKINDLING_DETERMINISTIC_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'err_enkindling_deterministic_v2_3_4_0.json'
)
_ERR_TALISMAN_DETERMINISTIC_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'err_talisman_deterministic_v2_3_4_0.json'
)
_ERR_TALISMAN_EFFECT_TEXT_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'err_talisman_effect_text_v2_2_9_5.json'
)
_ERR_BINDING_RUNE_DETERMINISTIC_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'err_binding_rune_deterministic_v2_3_4_0.json'
)
_ERR_FORTUNE_DETERMINISTIC_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'err_fortune_deterministic_v2_3_4_0.json'
)
_VANILLA_BUILDER_REGULATION_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'vanilla_builder_regulation_v1_17.json'
)
_SOULSLIKE_AOW_REGULATION_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'soulslike_aow_regulation.json'
)
_AOW_DESCRIPTION_FALLBACKS = {
    'the poison flower blooms twice': (
        'Leap with a scarlet-rot stinger, then strike. Hitting a target already '
        'affected by poison or rot consumes the ailment for a powerful burst.'
    ),
}

# The letter shown to a player is derived from the exact regulation coefficient,
# never from the presentation catalog. Reforged deliberately uses a finer grade
# ladder than vanilla Elden Ring (including + and - grades).
_VANILLA_SCALING_TIERS = (
    (1.75, 'S'), (1.40, 'A'), (0.90, 'B'),
    (0.60, 'C'), (0.25, 'D'), (0.01, 'E'),
)
_ERR_SCALING_TIERS = (
    (3.00, 'S+'), (2.25, 'S'), (2.16, 'A+'), (1.89, 'A'),
    (1.80, 'A-'), (1.71, 'B+'), (1.44, 'B'), (1.35, 'B-'),
    (1.26, 'C+'), (0.99, 'C'), (0.90, 'C-'), (0.81, 'D+'),
    (0.54, 'D'), (0.45, 'D-'), (0.22, 'E'), (0.01, 'F'),
)
_SCALING_STATS = ('str', 'dex', 'int', 'fai', 'arc')


def _round_display_regulation_values(value, digits=6):
    """Remove binary float noise from player-facing deterministic exports."""
    if isinstance(value, dict):
        return {
            key: _round_display_regulation_values(item, digits)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_round_display_regulation_values(item, digits) for item in value]
    if isinstance(value, float):
        return round(value, digits)
    return value


def _scaling_tiers(game):
    return _ERR_SCALING_TIERS if game == 'err' else _VANILLA_SCALING_TIERS


def _scaling_grade(value, game):
    """Map an exact regulation coefficient to the game's displayed grade."""
    try:
        coefficient = float(value or 0)
    except (TypeError, ValueError):
        coefficient = 0
    for threshold, grade in _scaling_tiers(game):
        if coefficient >= threshold:
            return grade
    return '-'


def _variant_scaling_at_level(regulation, variant, game, upgrade_level=0):
    """Return exact reinforced coefficients and their factual display grades."""
    base = variant.get('scaling') or {}
    reinforce = regulation.get('reinforce', {}).get(
        str(variant.get('reinforce_type_id')), {}
    )
    levels = reinforce.get('levels') or []
    max_level = int(variant.get('max_upgrade', reinforce.get('max_level', 0)) or 0)
    level = max(0, min(int(upgrade_level or 0), max_level))
    if levels:
        level = min(level, len(levels) - 1)
        multipliers = levels[level].get('scaling') or {}
    else:
        multipliers = {}
    values = {
        stat: round(float(base.get(stat, 0) or 0) * float(multipliers.get(stat, 1) or 0), 6)
        for stat in _SCALING_STATS
    }
    return {
        'upgrade_level': level,
        'values': values,
        'grades': {stat: _scaling_grade(value, game) for stat, value in values.items()},
    }


def _scaling_tiers_payload(game):
    return [
        {'minimum': threshold, 'grade': grade}
        for threshold, grade in _scaling_tiers(game)
    ]


_VANILLA_PVE_PVP_ATTACK_TALISMANS = {
    'Magic Scorpion Charm': 1,
    'Fire Scorpion Charm': 2,
    'Lightning Scorpion Charm': 3,
    'Sacred Scorpion Charm': 4,
}

_VANILLA_CRYSTAL_TEAR_MODIFIERS = {
    'Crimsonspill Crystal Tear': {
        'source_speffect_id': 3500,
        'duration_seconds': 180,
        'modifiers': {'hp': 1.10},
    },
    'Greenspill Crystal Tear': {
        'source_speffect_id': 3501,
        'duration_seconds': 180,
        'modifiers': {'stamina': 1.15},
    },
    'Winged Crystal Tear': {
        'source_speffect_id': 511012,
        'duration_seconds': 180,
        'modifiers': {'eqload': 4.5},
    },
    'Strength-knot Crystal Tear': {
        'source_speffect_id': 3515,
        'duration_seconds': 180,
        'modifiers': {'statFlat': {'strength': 10}},
    },
    'Dexterity-knot Crystal Tear': {
        'source_speffect_id': 3516,
        'duration_seconds': 180,
        'modifiers': {'statFlat': {'dexterity': 10}},
    },
    'Intelligence-knot Crystal Tear': {
        'source_speffect_id': 3517,
        'duration_seconds': 180,
        'modifiers': {'statFlat': {'intelligence': 10}},
    },
    'Faith-knot Crystal Tear': {
        'source_speffect_id': 3518,
        'duration_seconds': 180,
        'modifiers': {'statFlat': {'faith': 10}},
    },
    'Flame-Shrouding Cracked Tear': {
        'source_speffect_id': 511028,
        'duration_seconds': 180,
        'modifiers': {
            'attackPve': {'2': 1.20},
            'attackPvp': {'2': 1.125},
        },
    },
    'Magic-Shrouding Cracked Tear': {
        'source_speffect_id': 511029,
        'duration_seconds': 180,
        'modifiers': {
            'attackPve': {'1': 1.20},
            'attackPvp': {'1': 1.125},
        },
    },
    'Lightning-Shrouding Cracked Tear': {
        'source_speffect_id': 511030,
        'duration_seconds': 180,
        'modifiers': {
            'attackPve': {'3': 1.20},
            'attackPvp': {'3': 1.125},
        },
    },
    'Holy-Shrouding Cracked Tear': {
        'source_speffect_id': 511031,
        'duration_seconds': 180,
        'modifiers': {
            'attackPve': {'4': 1.20},
            'attackPvp': {'4': 1.125},
        },
    },
    'Bloodsucking Cracked Tear': {
        'source_speffect_id': 20511050,
        'duration_seconds': 180,
        'modifiers': {
            'attackPve': {
                '0': 1.20, '1': 1.20, '2': 1.20, '3': 1.20, '4': 1.20,
            },
            'attackPvp': {
                '0': 1.125, '1': 1.125, '2': 1.125,
                '3': 1.125, '4': 1.125,
            },
        },
    },
}

# Player-facing tear rows that require a stable name join or a chained-effect
# duration. These values are version-specific and were read from each release's
# own EquipParamGoods -> SpEffectParam chain. They intentionally do not cross
# the ER/ERR boundary.
_ER_CRYSTAL_TEAR_EXACT_OVERLAYS = {
    'Cerulean Crystal Tear': {
        'regulation_id': 11004, 'source_speffect_id': 3506,
        'duration_seconds': 0.0,
    },
    'Crimson Crystal Tear': {
        'regulation_id': 11002, 'source_speffect_id': 3505,
        'duration_seconds': 0.0,
    },
    'Crimson Bubbletear': {
        'regulation_id': 11007, 'source_speffect_id': 3512,
        'duration_seconds': 180.0,
    },
    'Crimsonwhorl Bubbletear': {
        'regulation_id': 11020, 'source_speffect_id': 3580,
        'duration_seconds': 15.0,
    },
    'Deflecting Hardtear': {
        'regulation_id': 2011070, 'source_speffect_id': 102000,
        'duration_seconds': 300.0,
    },
    'Leaden Hardtear': {
        'regulation_id': 11018, 'source_speffect_id': 3519,
        'duration_seconds': 10.0,
    },
    'Opaline Bubbletear': {
        'regulation_id': 11008, 'source_speffect_id': 3507,
        'duration_seconds': 180.0,
    },
    'Opaline Hardtear': {
        'regulation_id': 11011, 'source_speffect_id': 511011,
        'duration_seconds': 180.0,
    },
    'Speckled Hardtear': {
        'regulation_id': 11006, 'source_speffect_id': 3603,
        'duration_seconds': 180.0,
    },
    'Thorny Cracked Tear': {
        'regulation_id': 11013, 'source_speffect_id': 3550,
        'duration_seconds': 180.0,
    },
}

_ERR_CRYSTAL_TEAR_NAME_ALIASES = {
    'Viridianburst Crystal Tear': 'Greenburst Crystal Tear',
    'Viridianspill Crystal Tear': 'Greenspill Crystal Tear',
    'Windy Cracked Tear': 'Windy Crystal Tear',
}

_ERR_CRYSTAL_TEAR_EXACT_OVERLAYS = {
    'Arcane-knot Crystal Tear': {
        'regulation_id': 11034, 'source_speffect_id': 3514,
        'duration_seconds': 540.0,
        'modifiers': {'statFlat': {'arcane': 8}},
        'regulation_effects': ['+8 Arcane'], 'calculation_ready': True,
    },
    'Ceruleanspill Crystal Tear': {
        'regulation_id': 11033, 'source_speffect_id': 3502,
        'duration_seconds': 180.0, 'modifiers': {'fp': 1.14},
        'regulation_effects': ['FP x1.14'], 'calculation_ready': True,
    },
    'Cerulean Crystal Tear': {
        'regulation_id': 11004, 'source_speffect_id': 3506,
        'duration_seconds': 0.0,
    },
    'Crimson Crystal Tear': {
        'regulation_id': 11002, 'source_speffect_id': 3505,
        'duration_seconds': 0.0,
    },
    'Crimson Bubbletear': {
        'regulation_id': 11007, 'source_speffect_id': 3512,
        'duration_seconds': 180.0,
    },
    'Crimsonwhorl Crystal Tear': {
        'regulation_id': 11020, 'source_speffect_id': 3580,
        'duration_seconds': 15.0,
    },
    'Deflecting Hardtear': {
        'regulation_id': 2011070, 'source_speffect_id': 102000,
        'duration_seconds': 180.0,
    },
    'Leaden Hardtear': {
        'regulation_id': 11018, 'source_speffect_id': 3519,
        'duration_seconds': 10.0,
    },
    'Opaline Bubbletear': {
        'regulation_id': 11008, 'source_speffect_id': 3507,
        'duration_seconds': 60.0,
    },
    'Opaline Hardtear': {
        'regulation_id': 11011, 'source_speffect_id': 511011,
        'duration_seconds': 180.0,
    },
    'Speckled Hardtear': {
        'regulation_id': 11006, 'source_speffect_id': 3603,
        'duration_seconds': 180.0,
    },
    'Thorny Cracked Tear': {
        'regulation_id': 11013, 'source_speffect_id': 3550,
        'duration_seconds': 180.0,
    },
    'Viridian Hidden Tear': {
        'regulation_id': 11032, 'source_speffect_id': 511032,
        'duration_seconds': 30.0, 'modifiers': {},
        'regulation_effects': ['Stamina Cost x0.65'],
        'calculation_ready': False,
    },
}
_ERR_CRYSTAL_TEAR_EXACT_OVERLAYS.update(deepcopy(
    ERR_DETERMINISTIC_PHYSICK_OVERLAYS
))

_ERR_CRYSTAL_TEAR_EFFECT_CORRECTIONS = {
    'Cerulean Hidden Tear': (
        'x0.35 FP Cost of sorceries, incantations, and skills.'
    ),
    'Crimson Bubbletear': (
        'Restores 20% Max HP + 400 HP once when HP falls below 21%.'
    ),
    'Crimsonburst Crystal Tear': (
        'Restores 0.54% Max HP + 3 HP every 2 seconds.'
    ),
    'Leaden Hardtear': (
        'Prevents push, minimal, small, and medium hit-stagger reactions.'
    ),
    'Opaline Bubbletear': (
        'Reduces damage from the next hit to 5%.'
    ),
    'Stonebarb Cracked Tear': (
        'x1.12 Poise Damage and x1.24 Stamina Damage dealt.'
    ),
    'Viridian Hidden Tear': (
        'x0.65 Stamina Cost of melee attacks and spells.'
    ),
    'Winged Crystal Tear': 'x1.1 Equip Load.',
}


@lru_cache(maxsize=1)
def _err_builder_regulation():
    """Load ERR regulation values plus the deterministic Enkindling contract.

    Enkindling is packaged with the immutable calculation bundle so the desktop
    app can calculate saved/local builds on a first offline launch. The live
    Enkindling endpoint remains the source for descriptions and AoW eligibility.
    """
    with _ERR_BUILDER_REGULATION_PATH.open(encoding='utf-8') as source:
        regulation = json.load(source)
    with _ERR_CLASS_LOADOUT_PATH.open(encoding='utf-8') as source:
        class_handoff = json.load(source)
    with _ERR_SUPPLEMENTAL_PATH.open(encoding='utf-8') as source:
        supplemental = json.load(source)
    # The 2.3.5.3 release audit leaves named acquisition, class, and
    # map-placement tables unchanged, so
    # the independently audited 2.3.5.0 supplemental evidence carries forward.
    if supplemental.get('regulation_version') not in {
        regulation.get('regulation_version'), '2.3.5.0',
    }:
        raise RuntimeError('ERR supplemental data does not match the builder')
    class_overrides = {
        int(class_id): name
        for class_id, name in class_handoff['class_name_overrides'].items()
    }
    class_loadouts = {
        int(value['regulation_id']): value
        for value in class_handoff['classes']
    }
    for value in regulation.get('classes', []):
        regulation_id = int(value['regulation_id'])
        if regulation_id in class_overrides:
            value['name'] = class_overrides[regulation_id]
        if regulation_id in class_loadouts:
            loadout = class_loadouts[regulation_id]
            value.update({
                'class_key': loadout['class_key'],
                'starting_equipment': loadout['starting_equipment'],
                'starting_items': loadout['starting_items'],
                'starting_spells': loadout.get('starting_spells', []),
            })
        selection = supplemental.get('class_selection', {}).get(
            str(regulation_id)
        )
        if selection:
            value['selection_menu'] = selection
    regulation['class_catalog_source'] = class_handoff['source']
    with _ERR_ENKINDLING_DETERMINISTIC_PATH.open(encoding='utf-8') as source:
        regulation['enkindling'] = json.load(source)
    regulation['scaling_tiers'] = _scaling_tiers_payload('err')
    with _ERR_TALISMAN_DETERMINISTIC_PATH.open(encoding='utf-8') as source:
        talisman_contract = json.load(source)
    with _ERR_BINDING_RUNE_DETERMINISTIC_PATH.open(encoding='utf-8') as source:
        regulation['binding_rune_calculation_contract'] = json.load(source)
    with _ERR_FORTUNE_DETERMINISTIC_PATH.open(encoding='utf-8') as source:
        regulation['fortune_calculation_contract'] = json.load(source)
    regulation['talisman_calculation_contract'] = talisman_contract
    for name, modifiers in talisman_contract['talismans'].items():
        if name in regulation.get('talismans', {}):
            regulation['talismans'][name]['modifiers'] = modifiers
    return regulation


@lru_cache(maxsize=1)
def _vanilla_builder_regulation():
    """Load deterministic sheet values verified against Vanilla regulation.bin.

    The raw export includes some attack rates whose activation depends on
    combat state or move type. Those are useful factual source values, but they
    must not be presented as permanent sheet AR. Only effects determined by the
    saved build itself are exposed to the website and desktop app.
    """
    with _VANILLA_BUILDER_REGULATION_PATH.open(encoding='utf-8') as source:
        regulation = json.load(source)
    regulation['regulation_version'] = '1.17.1'
    regulation['source_release'] = 'Elden Ring 1.17.1 calculation snapshot'
    regulation['scaling_tiers'] = _scaling_tiers_payload('elden_ring')
    with _VANILLA_CLASS_LOADOUT_PATH.open(encoding='utf-8') as source:
        class_handoff = json.load(source)
    class_loadouts = {
        int(value['regulation_id']): value
        for value in class_handoff['classes']
    }
    for value in regulation.get('classes', []):
        loadout = class_loadouts.get(int(value['regulation_id']))
        if loadout:
            value.update({
                'class_key': loadout['class_key'],
                'starting_equipment': loadout['starting_equipment'],
                'starting_items': loadout['starting_items'],
            })
    regulation['class_catalog_source'] = class_handoff['source']

    deterministic_keys = {
        'statFlat', 'hp', 'fp', 'stamina', 'eqload',
    }
    for name, talisman in regulation.get('talismans', {}).items():
        raw_modifiers = talisman.get('modifiers') or {}
        modifiers = {
            key: deepcopy(raw_modifiers[key])
            for key in deterministic_keys
            if key in raw_modifiers
        }
        damage_type = _VANILLA_PVE_PVP_ATTACK_TALISMANS.get(name)
        if damage_type is not None:
            modifiers['attackPve'] = {str(damage_type): 1.12}
            modifiers['attackPvp'] = {str(damage_type): 1.08}
        elif name == 'Blue Dancer Charm':
            modifiers['physicalEquipScaling'] = 'vanilla_blue_dancer'
        elif name == "Bull-Goat's Talisman":
            # toughnessDamageCutRate=0.75: effective poise is base / 0.75.
            modifiers['poiseMult'] = 1 / 0.75
        talisman['modifiers'] = modifiers

    regulation_tears = regulation.setdefault('crystal_tears', {})
    for name, fallback in _VANILLA_CRYSTAL_TEAR_MODIFIERS.items():
        regulation_tears.setdefault(name, deepcopy(fallback))
    regulation['calculation_scope'] = (
        'deterministic_build_state_only'
    )
    return regulation


@lru_cache(maxsize=1)
def _soulslike_aow_regulation():
    """Exact EquipParamGem compatibility and SwordArtsParam FP costs."""
    with _SOULSLIKE_AOW_REGULATION_PATH.open(encoding='utf-8') as source:
        return json.load(source)


def _normalize_aow_name(name):
    value = unicodedata.normalize('NFKC', str(name or '')).strip()
    if value.casefold().startswith('ash of war:'):
        value = value.split(':', 1)[1].strip()
    return value.casefold().replace('\u2019', "'")


def _aow_regulation_entries(game):
    game_key = 'err' if game == 'err' else 'elden_ring'
    ashes = _soulslike_aow_regulation()['games'][game_key]['ashes']
    return {_normalize_aow_name(name): (name, values) for name, values in ashes.items()}


def _weapon_aow_regulation_entries(game):
    game_key = 'err' if game == 'err' else 'elden_ring'
    rules = _soulslike_aow_regulation()['games'][game_key]['weapon_rules']
    entries = {_builder_name_key(name): values for name, values in rules.items()}
    if game == 'err' and _builder_name_key('Erdsteel Dagger') in entries:
        entries[_builder_name_key('Brass Dagger')] = entries[
            _builder_name_key('Erdsteel Dagger')
        ]
    return entries


def _weapon_aow_types(weapon_type):
    """Map composite ERR catalog types to exact EquipParamGem categories."""
    if weapon_type == 'Dual Catalyst':
        return ['Glintstone Staff', 'Sacred Seal']
    return [weapon_type] if weapon_type else []


def _with_aow_regulation(item, regulation):
    """Overlay exact compatibility/costs without replacing editorial text."""
    values = regulation or {}
    if values:
        compatible = list(values.get('compatible_weapon_types') or [])
    else:
        compatible = [
            value.strip() for value in str(item.get('compatible') or '').split(',')
            if value.strip()
        ]
    item.update({
        'regulation_id': values.get('regulation_id'),
        'sword_arts_id': values.get('sword_arts_id'),
        'affinity_id': values.get('affinity_id'),
        'affinity': values.get('affinity', item.get('affinity') or 'Standard'),
        'allowed_affinities': list(values.get('allowed_affinities') or []),
        # ERR exposes every actual Enkindled EquipParamGem variant. Each row
        # carries its regulation rarity, affix SpEffects, affinity, and exact
        # weapon-category flags. Vanilla returns an empty list.
        'enkindling_variants': deepcopy(
            values.get('enkindling_variants') or []
        ),
        'compatible_weapon_types': compatible,
        # Kept for older desktop/web clients while the structured list becomes
        # the canonical compatibility contract.
        'compatible': ','.join(compatible),
        'compatibility_label': ', '.join(compatible),
        'fp_cost': values.get('fp_cost', item.get('fp_cost')),
        'fp_costs': list(values.get('fp_costs') or []),
        'stamina_cost': values.get('stamina_cost'),
        'stamina_costs': list(values.get('stamina_costs') or []),
        'stamina_cost_note': (
            'Action-dependent; the regulation does not store one Ash of War stamina cost.'
        ),
        'regulation_verified': bool(values),
    })
    return item


def _builder_name_key(value):
    """Normalize public/Paramdex punctuation without changing stored names."""
    value = unicodedata.normalize('NFKD', value or '')
    return ''.join(
        character for character in value
        if not unicodedata.combining(character)
    ).casefold().replace('’', "'").strip()


@lru_cache(maxsize=1)
def _err_regulation_armor_by_name():
    return {
        _builder_name_key(name): values
        for name, values in _err_builder_regulation().get('armor', {}).items()
    }


@lru_cache(maxsize=1)
def _vanilla_regulation_armor_by_name():
    return {
        _builder_name_key(name): values
        for name, values in _vanilla_builder_regulation().get('armor', {}).items()
    }


def _current_err_armor(name):
    key = _builder_name_key(name)
    # The shared ER catalog calls this piece simply "Gauntlets" while Paramdex
    # and the current ERR regulation identify it as "Chain Gauntlets".
    if key == 'gauntlets':
        key = 'chain gauntlets'
    current = _err_regulation_armor_by_name().get(key)
    return _round_display_regulation_values(current) if current else None


def _current_vanilla_armor(name):
    key = _builder_name_key(name)
    if key == 'gauntlets':
        key = 'chain gauntlets'
    return _vanilla_regulation_armor_by_name().get(key)


@lru_cache(maxsize=1)
def _err_regulation_talismans_by_name():
    return {
        _builder_name_key(name): values
        for name, values in _err_builder_regulation().get('talismans', {}).items()
    }


@lru_cache(maxsize=1)
def _vanilla_regulation_talismans_by_name():
    return {
        _builder_name_key(name): values
        for name, values in _vanilla_builder_regulation().get(
            'talismans', {}
        ).items()
    }


def _current_err_talisman(name):
    return _err_regulation_talismans_by_name().get(_builder_name_key(name))


@lru_cache(maxsize=1)
def _err_talisman_effect_text_by_name():
    """Return original, factual ERR effect summaries keyed by normalized name."""
    with _ERR_TALISMAN_EFFECT_TEXT_PATH.open(encoding='utf-8') as source:
        effect_contract = json.load(source)
    return {
        _builder_name_key(name): effect
        for name, effect in effect_contract.get('effects', {}).items()
    }


def _current_err_talisman_effect_text(name):
    return _err_talisman_effect_text_by_name().get(_builder_name_key(name), '')


def _current_vanilla_talisman(name):
    return _vanilla_regulation_talismans_by_name().get(
        _builder_name_key(name)
    )


@lru_cache(maxsize=1)
def _err_regulation_weapons_by_name():
    weapons = {
        _builder_name_key(name): values
        for name, values in _err_builder_regulation().get('weapons', {}).items()
    }
    # Compatibility for builds saved before the 2.3.5.0 FMG correction. This
    # is not an inventory-scanner alias; newly emitted data uses only the exact
    # current display name.
    if _builder_name_key('Erdsteel Dagger') in weapons:
        weapons[_builder_name_key('Brass Dagger')] = weapons[
            _builder_name_key('Erdsteel Dagger')
        ]
    return weapons


def _current_err_weapon_variants(name):
    return _err_regulation_weapons_by_name().get(_builder_name_key(name))


@lru_cache(maxsize=1)
def _vanilla_regulation_weapons_by_name():
    return {
        _builder_name_key(name): values
        for name, values in _vanilla_builder_regulation().get(
            'weapons', {}
        ).items()
    }


def _current_vanilla_weapon_variants(name):
    return _vanilla_regulation_weapons_by_name().get(
        _builder_name_key(name)
    )


_BUILD_COLLECTION_TYPES = {
    'weapon', 'aow', 'armor', 'talisman', 'spell', 'spirit_ash',
    'crystal_tear', 'fortune', 'minor_fortune', 'curio', 'binding_rune',
}


def _sl_spell_ids(raw_spells):
    """Normalize browser and desktop spell payloads to unique catalog IDs."""
    if not isinstance(raw_spells, list):
        return []
    spell_ids = []
    for raw in raw_spells:
        value = raw.get('id') if isinstance(raw, dict) else raw
        spell_id = safe_int(value, None, 1)
        if spell_id and spell_id not in spell_ids:
            spell_ids.append(spell_id)
        if len(spell_ids) >= 20:
            break
    return spell_ids


def _sl_spell_ids_for_save(data, existing=None, preserve_empty=False):
    """Preserve spells when an older client omits the field on an update."""
    if 'spells' in data:
        supplied = _sl_spell_ids(data.get('spells'))
        if supplied or not preserve_empty or data.get('replace_spells') is True:
            return supplied
    if existing is not None:
        return _sl_spell_ids(_safe_json_loads(existing.get('spells'), []))
    return []


def _normalize_build_collection_items(raw_items):
    """Sanitize and de-duplicate build checklist items without changing history."""
    normalized = []
    positions_by_id = {}
    positions_by_name = {}
    if not isinstance(raw_items, list):
        return normalized
    for raw in raw_items[:200]:
        if not isinstance(raw, dict):
            continue
        item_type = str(raw.get('item_type') or '')[:16]
        if item_type not in _BUILD_COLLECTION_TYPES:
            continue
        item_id = safe_int(raw.get('item_id'), None)
        raw_name = raw.get('item_name')
        if raw_name is None:
            continue
        item_name = sanitize_text(str(raw_name)[:200])
        location_hint = sanitize_text(str(raw.get('location_hint') or '')[:300])
        if not item_name:
            continue
        id_key = (item_type, item_id) if item_id else None
        name_key = (item_type, _builder_name_key(item_name))
        position = (
            positions_by_id.get(id_key) if id_key else None
        )
        if position is None:
            position = positions_by_name.get(name_key)
        if position is not None:
            # Prefer the catalog-backed copy when an older name-only client and
            # the current builder both supplied the same manifest item.
            if not normalized[position].get('item_id') and item_id:
                normalized[position]['item_id'] = item_id
                positions_by_id[id_key] = position
            continue
        position = len(normalized)
        if id_key:
            positions_by_id[id_key] = position
        positions_by_name[name_key] = position
        normalized.append({
            'item_type': item_type,
            'item_id': item_id,
            'item_name': item_name,
            'location_hint': location_hint,
        })
    return normalized


def _lookup_collection_catalog(db, table, ids, extra_columns=''):
    clean_ids = []
    for value in ids:
        item_id = safe_int(value, None)
        if item_id and item_id not in clean_ids:
            clean_ids.append(item_id)
    if not clean_ids:
        return {}
    suffix = f", {extra_columns}" if extra_columns else ''
    rows = db.execute(
        text(f"SELECT id, name{suffix} FROM {table} WHERE id IN :ids").bindparams(
            bindparam('ids', expanding=True)
        ),
        {'ids': clean_ids},
    ).fetchall()
    return {int(row[0]): row for row in rows}


def _build_collection_items_from_payload(db, data, game):
    """Return every collectable currently selected by a browser/app build save."""
    supplied = _normalize_build_collection_items(data.get('collection_items'))
    if supplied:
        return supplied

    items = []
    weapon_slots = ('rh1', 'rh2', 'rh3', 'lh1', 'lh2', 'lh3')
    weapon_rows = _lookup_collection_catalog(
        db, 'sl_weapons', [data.get(f'{slot}_weapon_id') for slot in weapon_slots],
        'special_ability',
    )
    for slot in weapon_slots:
        weapon_id = safe_int(data.get(f'{slot}_weapon_id'), None)
        weapon = weapon_rows.get(weapon_id)
        if weapon:
            items.append({
                'item_type': 'weapon', 'item_id': weapon_id,
                'item_name': weapon[1], 'location_hint': '',
            })
        aow_name = sanitize_text(str(data.get(f'{slot}_aow_name') or '')[:200])
        built_in_skill = str(weapon[2] or '') if weapon and len(weapon) > 2 else ''
        if aow_name and aow_name not in {
            'No Skill', 'Stamp (Upward Cut)', 'Kick', 'Quickstep', 'Parry',
            built_in_skill,
        }:
            items.append({
                'item_type': 'aow', 'item_id': None,
                'item_name': aow_name, 'location_hint': '',
            })

    armor_fields = ('helm_id', 'chest_id', 'gauntlet_id', 'leg_id')
    armor_rows = _lookup_collection_catalog(
        db, 'sl_armor', [data.get(field) for field in armor_fields]
    )
    for field in armor_fields:
        armor_id = safe_int(data.get(field), None)
        armor = armor_rows.get(armor_id)
        if armor:
            items.append({
                'item_type': 'armor', 'item_id': armor_id,
                'item_name': armor[1], 'location_hint': '',
            })

    talisman_fields = (
        'talisman_1_id', 'talisman_2_id', 'talisman_3_id', 'talisman_4_id',
    )
    talisman_rows = _lookup_collection_catalog(
        db, 'sl_talismans', [data.get(field) for field in talisman_fields]
    )
    for field in talisman_fields:
        talisman_id = safe_int(data.get(field), None)
        talisman = talisman_rows.get(talisman_id)
        if talisman:
            items.append({
                'item_type': 'talisman', 'item_id': talisman_id,
                'item_name': talisman[1], 'location_hint': '',
            })

    raw_spells = data.get('spells')
    if isinstance(raw_spells, list):
        vanilla_ids = [
            value for value in raw_spells
            if 0 < safe_int(value, 0) < 10000
        ]
        err_ids = [safe_int(value, 0) - 10000 for value in raw_spells if safe_int(value, 0) >= 10000]
        spell_rows = _lookup_collection_catalog(db, 'sl_spells', vanilla_ids)
        err_spell_rows = _lookup_collection_catalog(db, 'sl_err_spells', err_ids)
        for value in raw_spells:
            spell_id = safe_int(value, None)
            row = err_spell_rows.get(spell_id - 10000) if spell_id and spell_id >= 10000 else spell_rows.get(spell_id)
            if row:
                items.append({
                    'item_type': 'spell', 'item_id': spell_id,
                    'item_name': row[1], 'location_hint': '',
                })

    for item_type, key, hint in (
        ('spirit_ash', 'spirit_ash_name', ''),
        ('crystal_tear', 'tear_1_name', 'Tear 1'),
        ('crystal_tear', 'tear_2_name', 'Tear 2'),
        ('fortune', 'fortune_name', 'Main Fortune'),
        ('minor_fortune', 'minor_fortune_name', 'Minor Fortune'),
    ):
        item_name = sanitize_text(str(data.get(key) or '')[:200])
        if item_name and (game == 'err' or item_type not in {'fortune', 'minor_fortune'}):
            items.append({
                'item_type': item_type, 'item_id': None,
                'item_name': item_name, 'location_hint': hint,
            })

    if game == 'err':
        curios = data.get('curio_selections')
        if isinstance(curios, dict):
            for name, state in curios.items():
                if state == 'active' or (isinstance(state, dict) and state.get('active')):
                    items.append({
                        'item_type': 'curio', 'item_id': None,
                        'item_name': name, 'location_hint': '',
                    })
        runes = data.get('rune_inventory')
        if isinstance(runes, list):
            for rune in runes:
                if isinstance(rune, dict) and safe_int(rune.get('copies'), 0) > 0:
                    items.append({
                        'item_type': 'binding_rune', 'item_id': None,
                        'item_name': rune.get('name'), 'location_hint': '',
                    })

    return _normalize_build_collection_items(items)


def _sync_linked_run_collection_items(
    db, build_id, user_id, game, build_name, desired,
    collected_talisman_ids=None,
):
    """Add build items to linked runs without deleting or uncollecting history."""
    desired = _normalize_build_collection_items(desired)
    collected_talisman_ids = {
        safe_int(value, None) for value in (collected_talisman_ids or [])
    }
    collected_talisman_ids.discard(None)
    game_mode = 'err' if game == 'err' else 'vanilla'
    sessions = db.execute(text(
        "SELECT id FROM sl_collection_sessions "
        "WHERE user_id=:uid AND ended_at IS NULL AND game_mode=:mode "
        "AND (build_id=:bid OR (build_id IS NULL AND build_name=:name))"
    ), {
        'uid': user_id,
        'mode': game_mode,
        'bid': build_id,
        'name': build_name,
    }).fetchall()

    summary = {
        'runs': len(sessions), 'added': 0, 'removed': 0,
        'updated': 0, 'preserved': 0,
    }
    now = int(time.time())
    for session in sessions:
        session_id = session[0]
        existing = db.execute(text(
            "SELECT id, item_type, item_id, item_name, is_collected "
            "FROM sl_collection_item_status WHERE session_id=:sid"
        ), {'sid': session_id}).fetchall()
        # Older saves could append the same item more than once. Collapse those
        # rows before matching the current build, retaining a collected row
        # whenever either copy has already been collected.
        unique_existing = []
        by_existing_id = {}
        by_existing_name = {}
        duplicate_ids = []
        for candidate in existing:
            candidate_id = safe_int(candidate[2], None)
            id_key = (
                (candidate[1], candidate_id) if candidate_id else None
            )
            name_key = (
                candidate[1], _builder_name_key(candidate[3])
            ) if candidate[3] else None
            prior = (
                by_existing_id.get(id_key) if id_key else None
            ) or (
                by_existing_name.get(name_key) if name_key else None
            )
            if prior:
                keep, drop = (
                    (candidate, prior) if candidate[4] and not prior[4]
                    else (prior, candidate)
                )
                duplicate_ids.append(drop[0])
                if drop is prior:
                    unique_existing = [
                        keep if row[0] == prior[0] else row
                        for row in unique_existing
                    ]
                if id_key:
                    by_existing_id[id_key] = keep
                if name_key:
                    by_existing_name[name_key] = keep
                prior_id = safe_int(prior[2], None)
                if prior_id:
                    by_existing_id[(prior[1], prior_id)] = keep
                if prior[3]:
                    by_existing_name[
                        (prior[1], _builder_name_key(prior[3]))
                    ] = keep
                continue
            unique_existing.append(candidate)
            if id_key:
                by_existing_id[id_key] = candidate
            if name_key:
                by_existing_name[name_key] = candidate
        if duplicate_ids:
            db.execute(
                text(
                    "DELETE FROM sl_collection_item_status "
                    "WHERE session_id=:sid AND id IN :ids"
                ).bindparams(bindparam('ids', expanding=True)),
                {'sid': session_id, 'ids': duplicate_ids},
            )
            summary['duplicates_removed'] = (
                summary.get('duplicates_removed', 0) + len(duplicate_ids)
            )
        existing = unique_existing
        by_item_id = {
            (row[1], int(row[2])): row
            for row in existing if safe_int(row[2], None)
        }
        by_name = {
            (row[1], _builder_name_key(row[3])): row
            for row in existing if row[3]
        }

        for item in desired:
            item_type = item['item_type']
            item_id = item.get('item_id')
            item_name = item['item_name']
            row = (
                by_item_id.get((item_type, item_id)) if item_id else None
            ) or by_name.get(
                (item_type, _builder_name_key(item_name))
            )
            should_collect = (
                item_type == 'talisman' and item_id in collected_talisman_ids
            )
            if row:
                db.execute(text(
                    "UPDATE sl_collection_item_status SET "
                    "item_id=:item_id, item_name=:name, location_hint=:hint, "
                    "collected_at=CASE WHEN :was_collected=0 AND :collected=1 THEN :now ELSE collected_at END, "
                    "collection_method=CASE WHEN :was_collected=0 AND :collected=1 THEN 'build_sync' ELSE collection_method END, "
                    "is_collected=CASE WHEN :was_collected=1 OR :collected=1 THEN 1 ELSE 0 END "
                    "WHERE id=:row_id"
                ), {
                    'row_id': row[0],
                    'item_id': item_id or 0,
                    'name': item_name,
                    'hint': item.get('location_hint') or '',
                    'collected': 1 if should_collect else 0,
                    'was_collected': 1 if row[4] else 0,
                    'now': now,
                })
                summary['updated'] += 1
                if row[4]:
                    summary['preserved'] += 1
                continue

            db.execute(text(
                "INSERT INTO sl_collection_item_status "
                "(session_id, item_type, item_id, item_name, location_hint, "
                "is_collected, collected_at, collection_method) "
                "VALUES (:sid, :item_type, :item_id, :name, :hint, "
                ":collected, :collected_at, :method)"
            ), {
                'sid': session_id,
                'item_type': item_type,
                'item_id': item_id or 0,
                'name': item_name,
                'hint': item.get('location_hint') or '',
                'collected': 1 if should_collect else 0,
                'collected_at': now if should_collect else None,
                'method': 'build_sync' if should_collect else None,
            })
            summary['added'] += 1

    return summary


def _rename_linked_active_runs(
    db, build_id, user_id, game, old_name, new_name,
):
    """Rename linked runs that still use the build's previous name.

    A journey can be given its own title from the tracker.  Once that happens,
    saving the linked build must not replace the custom journey title.
    """
    game_mode = 'err' if game == 'err' else 'vanilla'
    result = db.execute(text(
        "UPDATE sl_collection_sessions SET "
        "build_id=COALESCE(build_id, :bid), build_name=:new_name "
        "WHERE user_id=:uid AND ended_at IS NULL AND game_mode=:mode "
        "AND build_name=:old_name "
        "AND (build_id=:bid OR build_id IS NULL)"
    ), {
        'bid': build_id,
        'uid': user_id,
        'mode': game_mode,
        'old_name': old_name,
        'new_name': new_name,
    })
    return max(0, int(result.rowcount or 0))


def _sync_linked_active_run_visibility(
    db, build_id, user_id, game, is_public,
):
    """Keep active journeys aligned with Share With QuestLog."""
    game_mode = 'err' if game == 'err' else 'vanilla'
    result = db.execute(text(
        "UPDATE sl_collection_sessions SET is_public=:is_public "
        "WHERE user_id=:uid AND build_id=:bid AND ended_at IS NULL "
        "AND game='elden_ring' AND game_mode=:mode "
        "AND COALESCE(is_archived, 0) != 2"
    ), {
        'bid': build_id,
        'uid': user_id,
        'mode': game_mode,
        'is_public': 1 if is_public else 0,
    })
    return max(0, int(result.rowcount or 0))


def _sync_linked_run_build_items(
    db, build_id, user_id, game, build_name, data,
    collected_talisman_ids=None,
):
    desired = _build_collection_items_from_payload(db, data, game)
    return _sync_linked_run_collection_items(
        db, build_id, user_id, game, build_name, desired,
        collected_talisman_ids=collected_talisman_ids,
    )


def _sync_linked_run_talismans(
    db, build_id, user_id, game, build_name, talisman_ids,
    collected_talisman_ids=None,
):
    """Compatibility wrapper; talisman synchronization is now additive."""
    rows = _lookup_collection_catalog(db, 'sl_talismans', talisman_ids)
    desired = [
        {
            'item_type': 'talisman', 'item_id': item_id,
            'item_name': row[1], 'location_hint': '',
        }
        for item_id, row in rows.items()
    ]
    return _sync_linked_run_collection_items(
        db, build_id, user_id, game, build_name, desired,
        collected_talisman_ids=collected_talisman_ids,
    )


_ERR_WEAPON_AFFINITY_RE = re.compile(
    r"(?:Added the|replaced with the)\s+"
    r"([A-Za-z]+(?:\s+and\s+[A-Za-z]+)*)\s+affinity effects?",
    re.IGNORECASE,
)


def _err_weapon_affinities(change_text, skill_affinity=None):
    """Extract factual ERR affinity names without returning the source prose."""
    affinities = []
    match = _ERR_WEAPON_AFFINITY_RE.search(change_text or '')
    if match:
        affinities.extend(
            name.strip().title()
            for name in re.split(r'\s+and\s+', match.group(1), flags=re.IGNORECASE)
            if name.strip()
        )
    if skill_affinity and skill_affinity not in affinities:
        affinities.append(skill_affinity)
    return affinities


# The original ERR AR import associated several affinity rows with the wrong
# reinforcement profile. All other imported weapon fields match the regulation
# data, so normalize only the profile returned by the API rather than rewriting
# the database. Fated is weapon-specific; its correct profile is currently held
# by that weapon's mis-associated Soporific row.
_ERR_REINFORCE_TYPE_BY_AFFINITY = {
    'Fell': 10500,
    'Bolt': 11300,
    'Soporific': 11400,
    'Frenzied': 11500,
    'Magma': 11600,
    'Rotten': 11700,
    'Cursed': 11800,
    'Night': 11900,
    'Gravitational': 12000,
    'Blessed': 12100,
    'Bestial': 12200,
}

# sl_reinforce_types currently has empty max_scaling_mult JSON for ERR. These
# Max-upgrade values come from the local ERR 2.3.2.2 ReinforceParamWeapon
# extraction and match the Thomas Clark calculator data. Profiles not listed
# here use the regulation default multiplier of 1.0 for every attribute.
_ERR_MAX_SCALING_BY_REINFORCE_TYPE = {
    10100: {'str': 1.2, 'dex': 0.65, 'int': 1.0, 'fai': 1.0, 'arc': 1.0},
    10200: {'str': 0.65, 'dex': 1.2, 'int': 1.0, 'fai': 1.0, 'arc': 1.0},
    10300: {'str': 1.1, 'dex': 1.1, 'int': 1.0, 'fai': 1.0, 'arc': 1.0},
    10400: {'str': 0.65, 'dex': 0.5, 'int': 1.0, 'fai': 1.0, 'arc': 1.0},
    10500: {'str': 0.5, 'dex': 0.5, 'int': 1.0, 'fai': 1.0, 'arc': 1.0},
    10600: {'str': 0.5, 'dex': 0.65, 'int': 1.0, 'fai': 1.0, 'arc': 1.0},
    10700: {'str': 0.5, 'dex': 0.5, 'int': 1.0, 'fai': 1.0, 'arc': 1.0},
    10800: {'str': 0.5, 'dex': 0.5, 'int': 1.0, 'fai': 1.0, 'arc': 1.0},
    10900: {'str': 0.5, 'dex': 0.5, 'int': 1.0, 'fai': 1.0, 'arc': 1.0},
    11000: {'str': 0.625, 'dex': 0.625, 'int': 1.0, 'fai': 1.0, 'arc': 1.0},
    11100: {'str': 0.625, 'dex': 0.625, 'int': 1.0, 'fai': 1.0, 'arc': 1.0},
    11200: {'str': 0.5, 'dex': 0.5, 'int': 1.0, 'fai': 1.0, 'arc': 1.0},
    11300: {'str': 0.5, 'dex': 0.5, 'int': 1.0, 'fai': 1.0, 'arc': 1.0},
    11400: {'str': 0.25, 'dex': 0.25, 'int': 0.75, 'fai': 0.75, 'arc': 1.0},
    11500: {'str': 0.5, 'dex': 0.5, 'int': 0.5, 'fai': 0.5, 'arc': 1.0},
    11600: {'str': 0.5, 'dex': 0.5, 'int': 1.0, 'fai': 1.0, 'arc': 1.0},
    11700: {'str': 0.55, 'dex': 0.6, 'int': 0.85, 'fai': 0.85, 'arc': 1.0},
    11800: {'str': 0.375, 'dex': 0.375, 'int': 0.62499994, 'fai': 0.62499994, 'arc': 1.0},
    11900: {'str': 0.5, 'dex': 0.65, 'int': 1.0, 'fai': 1.0, 'arc': 1.0},
    12000: {'str': 0.6, 'dex': 0.55, 'int': 0.85, 'fai': 0.85, 'arc': 1.0},
    12100: {'str': 0.65, 'dex': 0.5, 'int': 1.0, 'fai': 1.0, 'arc': 1.0},
    12200: {'str': 0.85, 'dex': 0.85, 'int': 0.85, 'fai': 0.85, 'arc': 1.0},
}


def _effective_err_reinforce_type(affinity, stored_type, fated_type=None):
    """Return the ERR regulation reinforcement profile for an affinity row."""
    if affinity == 'Fated' and fated_type is not None:
        return fated_type
    return _ERR_REINFORCE_TYPE_BY_AFFINITY.get(affinity, stored_type)


@ensure_csrf_cookie
@add_web_user_context
def home(request):
    """Product Home for guests and members; My QuestLog stays separate."""
    from .landing_context import (
        build_landing_game_capabilities,
        build_landing_game_capabilities_json,
        build_landing_planned_games,
        build_landing_journey_showcases,
    )

    journey_showcases = build_landing_journey_showcases()

    context = {
        'web_user': request.web_user,
        'active_page': 'home',
        'landing_journey_showcase': journey_showcases['elden_ring_reforged'],
        'landing_game_capabilities': build_landing_game_capabilities(),
        'landing_game_capabilities_json': (
            build_landing_game_capabilities_json()
        ),
        'landing_planned_games': build_landing_planned_games(),
    }
    return render(request, 'questlog_web/landing.html', context)


@add_web_user_context
def community_guidelines(request):
    """QuestLog Network community guidelines page."""
    return render(request, 'questlog_web/community_guidelines.html', {
        'web_user': request.web_user,
        'active_page': 'community_guidelines',
    })


# =============================================================================
# MY QUESTLOG VIEW
# =============================================================================

def _questlog_game_destination(game_name):
    """Return the most useful QuestLog destination for a game name."""
    name = (game_name or '').strip().lower()
    if not name:
        return 'generic'
    if 'final fantasy xiv' in name or name in {'ffxiv', 'final fantasy 14'}:
        return 'ffxiv'
    soulslike_names = (
        'elden ring', 'nightreign', 'dark souls', "demon's souls", 'demons souls',
        'bloodborne', 'sekiro', 'lies of p', 'lords of the fallen', 'nioh',
        'no rest for the wicked', 'nrftw', 'mortal shell',
    )
    if any(value in name for value in soulslike_names):
        return 'soulslike'
    survival_names = (
        'palworld', 'enshrouded', 'minecraft', 'valheim', 'ark:', 'ark survival',
        'rust', '7 days to die', 'sons of the forest', 'the forest', 'grounded',
        'conan exiles', 'v rising', 'raft', 'dayz', 'project zomboid', 'soulmask',
        'once human', 'voyagers of nera', 'smalland', 'icarus', 'terraria',
    )
    if any(value in name for value in survival_names):
        return 'survival'
    return 'generic'


def _steam_library_cover(steam_app_id):
    """Return the trusted vertical Steam artwork URL for a known app ID."""
    from .game_artwork import steam_portrait_url
    return steam_portrait_url(steam_app_id)


def _questlog_destination_card(game):
    """Build one homepage destination card around a game the member plays."""
    game_name = (game or {}).get('name') or 'Your game'
    destination = (game or {}).get('destination') or _questlog_game_destination(game_name)
    identity = {
        'igdb_id': game.get('igdb_id'),
        'steam_app_id': game.get('steam_app_id'),
        'cover_url': game.get('cover_url') or '',
    }
    if 'mortal shell' in game_name.strip().lower():
        return {
            **identity,
            'destination': 'soulslike',
            'game_name': game_name,
            'eyebrow': 'Journey, build, and game tools',
            'title': 'Mortal Shell II',
            'description': 'Resume a Journey or start one from a Mortal Shell II build.',
            'href': '/soulslike/mortal-shell-2/',
            'action': 'Open Mortal Shell II',
            'button_label': 'Open Mortal Shell II',
            'icon': 'skull',
        }
    if destination == 'soulslike':
        return {
            **identity,
            'destination': destination,
            'game_name': game_name,
            'eyebrow': 'Track the journey',
            'title': f'{game_name} tools',
            'description': 'Continue a run, update a build, track progress, or find other players.',
            'href': '/soulslike/',
            'action': 'Open SoulsLike tools',
            'button_label': f'Continue {game_name}',
            'icon': 'skull',
        }
    if destination == 'ffxiv':
        return {
            **identity,
            'destination': destination,
            'game_name': game_name,
            'eyebrow': 'Tools and community',
            'title': 'Final Fantasy XIV',
            'description': 'Open collection, progression, FC recruiting, guide, and community tools.',
            'href': '/ffxiv/tools/',
            'action': 'Open FFXIV tools',
            'button_label': 'Open Final Fantasy XIV',
            'icon': 'toolbox',
        }
    if destination == 'survival':
        return {
            **identity,
            'destination': destination,
            'game_name': game_name,
            'eyebrow': 'Servers and players',
            'title': game_name,
            'description': 'Check hosted servers, find players, and open available survival tools.',
            'href': '/survival/',
            'action': 'Open survival tools',
            'button_label': f'Open {game_name}',
            'icon': 'server',
        }
    return {
        **identity,
        'destination': destination,
        'game_name': game_name,
        'eyebrow': 'Game support',
        'title': game_name,
        'description': 'See the tools, posts, players, and community context QuestLog has for this game.',
        'href': f"/discover/games/?{urlencode({'lane': 'all', 'q': game_name})}",
        'action': 'See QuestLog support',
        'button_label': f'Open {game_name}',
        'icon': 'gamepad',
    }


def _recent_member_game_cards(web_user, limit=4):
    """Return true Steam recency, never favorites or library edit order."""
    from django.core.cache import cache
    from .game_artwork import igdb_preferred_portrait_url

    games = []
    source = ''
    steam_id = str(getattr(web_user, 'steam_id', '') or '').strip()
    if steam_id:
        steam_library = cache.get(f'steamquest_library_{steam_id}') or []
        steam_recent = sorted(
            (
                game for game in steam_library
                if int(game.get('last_played') or 0) > 0
            ),
            key=lambda game: int(game.get('last_played') or 0),
            reverse=True,
        )[:limit]
        games = [{
            'id': None,
            'igdb_id': None,
            'steam_app_id': game.get('app_id'),
            'name': str(game.get('name') or '').strip(),
            'cover_url': igdb_preferred_portrait_url(
                game.get('name'), '', game.get('app_id'),
            ),
            'status': 'recently_played',
            'last_played': int(game.get('last_played') or 0),
            'destination': _questlog_game_destination(game.get('name')),
        } for game in steam_recent if str(game.get('name') or '').strip()]
        if games:
            source = 'steam'

    current_game = str(getattr(web_user, 'current_game', '') or '').strip()
    if not games and current_game:
        app_id = getattr(web_user, 'current_game_appid', None)
        games = [{
            'id': None,
            'igdb_id': None,
            'steam_app_id': app_id,
            'name': current_game,
            'cover_url': igdb_preferred_portrait_url(
                current_game, '', app_id,
            ),
            'status': 'playing',
            'destination': _questlog_game_destination(current_game),
        }]
        source = 'current_game'

    for game in games:
        game['href'] = _questlog_destination_card(game)['href']
    return games, source


def _build_member_home_state(web_user):
    """Build the signed-in homepage's next-action state from durable web data."""
    state = {
        'stage': 'start',
        'game_count': 0,
        'community_count': 0,
        'active_group': None,
        'active_run': None,
        'other_active_runs': [],
        'active_run_count': 0,
        'journey_count': 0,
        'build_count': 0,
        'latest_build': None,
        'focus_game': '',
        'play_together_game': '',
        'find_players_href': '/gamers/',
        'focus_destination': 'generic',
        'recent_games': [],
        'recent_games_source': '',
        'recent_games_needs_sync': False,
        'personalized_destinations': [],
        'games_ready': False,
        'people_ready': False,
        'profile_ready': False,
        'is_creator': False,
        'home_mode': 'start',
        'game_member_count': 0,
        'play_together_count': 0,
        'completed_steps': 0,
    }
    if not web_user:
        return state

    try:
        from .models import WebUserGame, WebUser
        user_id = web_user.id
        with get_db_session() as db:
            available_soulslike_tables = {
                row[0]
                for row in db.execute(text("""
                    SELECT TABLE_NAME
                    FROM information_schema.TABLES
                    WHERE TABLE_SCHEMA = DATABASE()
                      AND TABLE_NAME IN (
                          'sl_collection_sessions',
                          'sl_er_builds',
                          'sl_err_builds',
                          'sl_builds_v2',
                          'ms2_builds',
                          'r2_builds',
                          'cd_builds',
                          'sl_user_preferences'
                      )
                """)).fetchall()
            }
            game_count = db.query(WebUserGame).filter(
                WebUserGame.web_user_id == user_id,
            ).count()
            focus_game_row = db.query(WebUserGame).filter(
                WebUserGame.web_user_id == user_id,
                WebUserGame.status.in_(['playing', 'play_together']),
            ).order_by(
                WebUserGame.is_favorite.desc(),
                WebUserGame.updated_at.desc(),
            ).first()
            creator_profile = db.query(WebCreatorProfile).filter(
                WebCreatorProfile.user_id == user_id,
            ).first()
            member_community_rows = db.query(WebCommunity).join(
                WebCommunityMember,
                WebCommunityMember.community_id == WebCommunity.id,
            ).filter(
                WebCommunityMember.user_id == user_id,
                WebCommunity.is_active == True,
                WebCommunity.is_banned == False,
            ).all()
            community_count = logical_community_count(member_community_rows)
            active_group_row = db.query(WebLFGGroup).outerjoin(
                WebLFGMember,
                WebLFGMember.group_id == WebLFGGroup.id,
            ).filter(
                or_(
                    WebLFGGroup.creator_id == user_id,
                    and_(
                        WebLFGMember.user_id == user_id,
                        WebLFGMember.status.in_(['joined', 'confirmed']),
                    ),
                ),
                WebLFGGroup.status.in_(['open', 'full', 'started']),
            ).order_by(
                WebLFGGroup.scheduled_time.asc(),
                WebLFGGroup.updated_at.desc(),
            ).first()
            focus_game = web_user.current_game or (
                focus_game_row.name if focus_game_row else ''
            )
            game_member_count = 0
            play_together_count = 0
            if focus_game:
                normalized_focus = focus_game.strip().lower()
                public_game_members = db.query(WebUserGame.web_user_id).join(
                    WebUser, WebUser.id == WebUserGame.web_user_id,
                ).filter(
                    func.lower(WebUserGame.name) == normalized_focus,
                    WebUserGame.web_user_id != user_id,
                    WebUserGame.status.in_(['playing', 'played', 'backlog', 'play_together']),
                    WebUser.is_banned == False,
                    WebUser.is_disabled == False,
                    WebUser.is_hidden == False,
                    WebUser.email_verified == True,
                    WebUser.allow_discovery == True,
                    ~WebUser.id.in_(EXCLUDED_USER_IDS),
                )
                game_member_count = public_game_members.distinct().count()
                play_together_count = public_game_members.filter(
                    WebUserGame.status == 'play_together',
                ).distinct().count()

        active_run = None
        other_active_runs = []
        active_run_count = 0
        journey_count = 0
        latest_build = None
        if 'sl_collection_sessions' in available_soulslike_tables:
            with get_db_session() as db:
                active_run_count = db.execute(text("""
                    SELECT COUNT(*)
                    FROM sl_collection_sessions
                    WHERE user_id=:uid AND ended_at IS NULL
                """), {'uid': user_id}).scalar() or 0
                journey_count = db.execute(text("""
                    SELECT COUNT(*)
                    FROM sl_collection_sessions
                    WHERE user_id=:uid AND COALESCE(is_archived, 0) != 2
                """), {'uid': user_id}).scalar() or 0
                row = None
                if 'sl_user_preferences' in available_soulslike_tables:
                    row = db.execute(text("""
                        SELECT s.session_token, s.build_name, s.game_mode,
                               s.death_count, s.game, s.build_id,
                               COALESCE(s.session_start_ts, s.started_at)
                        FROM sl_user_preferences pref
                        JOIN sl_collection_sessions s
                          ON s.session_token
                             = pref.featured_run_token
                               COLLATE utf8mb4_general_ci
                         AND s.user_id=pref.user_id
                        WHERE pref.user_id=:uid
                          AND s.ended_at IS NULL
                        LIMIT 1
                    """), {'uid': user_id}).fetchone()
                if not row:
                    row = db.execute(text("""
                        SELECT session_token, build_name, game_mode,
                               death_count, game, build_id,
                               COALESCE(session_start_ts, started_at)
                        FROM sl_collection_sessions
                        WHERE user_id=:uid AND ended_at IS NULL
                          AND COALESCE(is_archived, 0) != 2
                        ORDER BY COALESCE(session_start_ts, started_at) DESC
                        LIMIT 1
                    """), {'uid': user_id}).fetchone()
                if row:
                    from .journey_state import SOURCE_SOULSLIKE, load_journey_state
                    from .game_artwork import igdb_preferred_portrait_url
                    from .soulslike_games import journey_builder_key, journey_game_label
                    journey_state = load_journey_state(
                        db,
                        source_type=SOURCE_SOULSLIKE,
                        source_id=row[0],
                        owner_user_id=user_id,
                        is_owner=True,
                    )
                    active_game_label = journey_game_label(row[4], row[2])
                    active_run = {
                        'token': row[0],
                        'build_name': row[1] or 'Active SoulsLike Run',
                        'game_mode': row[2] or 'vanilla',
                        'deaths': row[3] or 0,
                        'game': row[4] or 'elden_ring',
                        'game_label': active_game_label,
                        'cover_url': igdb_preferred_portrait_url(
                            active_game_label,
                        ),
                        'builder_key': journey_builder_key(row[4], row[2]),
                        'current_objective': journey_state.get('current_goal'),
                        'up_next': journey_state.get('next_action'),
                        'objective_type': journey_state.get('current_objective_type'),
                        'quest_queue_count': len(journey_state.get('quest_queue') or []),
                        'last_updated': journey_state.get('updated_at'),
                        'started_at': row[6],
                        'has_linked_build': bool(row[5]),
                        'linked_build_name': '',
                    }
                    if row[5]:
                        from .views_soulslike import _owned_journey_build_choices
                        compatible_builds = _owned_journey_build_choices(
                            db,
                            user_id=user_id,
                            game=row[4] or 'elden_ring',
                            game_mode=row[2] or 'vanilla',
                        )
                        linked_build = next((
                            build for build in compatible_builds
                            if int(build.get('id') or 0) == int(row[5])
                        ), None)
                        if linked_build:
                            active_run['linked_build_name'] = linked_build['name']
                    activity_candidates = (
                        journey_state.get('updated_at'), row[6],
                    )
                    activity_timestamp = max(
                        (int(value or 0) for value in activity_candidates),
                        default=0,
                    )
                    active_run['last_activity_label'] = (
                        time.strftime(
                            '%b %d, %Y', time.localtime(activity_timestamp),
                        ).replace(' 0', ' ')
                        if activity_timestamp else ''
                    )
                    other_rows = db.execute(text("""
                        SELECT session_token, build_name, game_mode, game,
                               COALESCE(session_start_ts, started_at)
                        FROM sl_collection_sessions
                        WHERE user_id=:uid AND ended_at IS NULL
                          AND COALESCE(is_archived, 0) != 2
                          AND session_token != :featured_token
                        ORDER BY COALESCE(session_start_ts, started_at) DESC
                        LIMIT 3
                    """), {
                        'uid': user_id,
                        'featured_token': row[0],
                    }).fetchall()
                    for other_row in other_rows:
                        other_state = load_journey_state(
                            db,
                            source_type=SOURCE_SOULSLIKE,
                            source_id=other_row[0],
                            owner_user_id=user_id,
                            is_owner=True,
                        )
                        other_active_runs.append({
                            'token': other_row[0],
                            'name': other_row[1] or 'Active Journey',
                            'game_label': journey_game_label(
                                other_row[3], other_row[2],
                            ),
                            'current_objective': other_state.get('current_goal'),
                        })
        else:
            journey_count = 0

        if {'sl_er_builds', 'sl_err_builds'} <= available_soulslike_tables:
            with get_db_session() as db:
                row = db.execute(text("""
                    SELECT id, name, total_level, share_token, game_mode
                    FROM (
                        SELECT id, name, total_level, share_token, 'vanilla' AS game_mode, updated_at
                        FROM sl_er_builds WHERE user_id=:uid
                        UNION ALL
                        SELECT id, name, total_level, share_token, 'err' AS game_mode, updated_at
                        FROM sl_err_builds WHERE user_id=:uid
                    ) builds
                    ORDER BY updated_at DESC
                    LIMIT 1
                """), {'uid': user_id}).fetchone()
                if row:
                    latest_build = {
                        'id': row[0],
                        'name': row[1],
                        'level': row[2],
                        'share_token': row[3],
                        'game_mode': row[4],
                    }

        build_tables = {
            'sl_er_builds', 'sl_err_builds', 'sl_builds_v2', 'ms2_builds',
            'r2_builds', 'cd_builds',
        } & available_soulslike_tables
        build_count = 0
        if build_tables:
            with get_db_session() as db:
                for table_name in sorted(build_tables):
                    try:
                        build_count += int(db.execute(text(
                            f"SELECT COUNT(*) FROM {table_name} WHERE user_id=:uid"
                        ), {'uid': user_id}).scalar() or 0)
                    except SQLAlchemyError:
                        logger.warning(
                            'My QuestLog build count unavailable for %s',
                            table_name,
                            exc_info=True,
                        )

        recent_games, recent_games_source = _recent_member_game_cards(web_user)
        if not recent_games and active_run:
            from .game_artwork import igdb_preferred_portrait_url
            active_game_label = active_run.get('game_label') or 'Current game'
            active_app_id = (
                1245620
                if active_run.get('builder_key') in {'elden_ring', 'err'}
                else None
            )
            recent_games = [{
                'id': None,
                'igdb_id': None,
                'steam_app_id': active_app_id,
                'name': active_game_label,
                'cover_url': igdb_preferred_portrait_url(
                    active_game_label, '', active_app_id,
                ),
                'status': 'journey',
                'destination': _questlog_game_destination(active_game_label),
                'href': f"/soulslike/runs/{active_run['token']}/",
            }]
            recent_games_source = 'journey'
        recent_games_needs_sync = bool(web_user.steam_id) and (
            recent_games_source != 'steam'
        )
        personalized_destinations = []
        seen_destinations = set()
        for game in recent_games:
            destination_key = game['destination']
            if destination_key == 'generic':
                destination_key = f"generic:{game['name'].strip().lower()}"
            if destination_key in seen_destinations:
                continue
            seen_destinations.add(destination_key)
            personalized_destinations.append(_questlog_destination_card(game))
            if len(personalized_destinations) >= 3:
                break
        games_ready = bool(game_count or focus_game)
        play_together_game = (
            active_run.get('game_label') if active_run else focus_game
        ) or ''
        find_players_href = '/gamers/'
        if play_together_game:
            find_players_href = (
                f"/gamers/?game={quote(play_together_game)}#by-game"
            )
        people_ready = bool(
            community_count
            or active_group_row
            or web_user.primary_community_id
        )
        profile_ready = bool(
            web_user.avatar_url
            and web_user.bio
            and (games_ready or (web_user.favorite_games or '[]') != '[]')
        )

        if not games_ready:
            stage = 'start'
        elif not people_ready:
            stage = 'connect'
        else:
            stage = 'continue'

        if active_run:
            home_mode = 'journey'
        elif active_group_row:
            home_mode = 'group'
        elif creator_profile and web_user.is_live:
            home_mode = 'creator_live'
        elif creator_profile:
            home_mode = 'creator'
        elif games_ready:
            home_mode = 'continue'
        else:
            home_mode = 'start'

        return {
            'stage': stage,
            'game_count': game_count,
            'community_count': community_count,
            'active_group': {
                'title': active_group_row.title,
                'game_name': active_group_row.game_name,
                'share_token': active_group_row.share_token,
                'current_size': active_group_row.current_size,
                'group_size': active_group_row.group_size,
                'scheduled_time': active_group_row.scheduled_time,
            } if active_group_row else None,
            'active_run': active_run,
            'other_active_runs': other_active_runs,
            'active_run_count': active_run_count,
            'journey_count': journey_count,
            'build_count': build_count,
            'latest_build': latest_build,
            'focus_game': focus_game,
            'play_together_game': play_together_game,
            'find_players_href': find_players_href,
            'focus_destination': _questlog_game_destination(focus_game),
            'recent_games': recent_games,
            'recent_games_source': recent_games_source,
            'recent_games_needs_sync': recent_games_needs_sync,
            'personalized_destinations': personalized_destinations,
            'games_ready': games_ready,
            'people_ready': people_ready,
            'profile_ready': profile_ready,
            'is_creator': bool(creator_profile),
            'home_mode': home_mode,
            'game_member_count': game_member_count,
            'play_together_count': play_together_count,
            'completed_steps': sum((games_ready, people_ready, profile_ready)),
        }
    except Exception as e:
        logger.warning('discover member home state failed for user %s: %s', web_user.id, e)
        return state


def _rotating_member_candidates(members, limit=3, rng=None):
    """Rotate equally relevant suggestions without weakening match quality."""
    rng = rng or random.SystemRandom()
    score_buckets = {}
    for member in members:
        score_buckets.setdefault(member.get('recommendation_score', 0), []).append(member)
    rotated = []
    for score in sorted(score_buckets, reverse=True):
        bucket = score_buckets[score]
        rng.shuffle(bucket)
        rotated.extend(bucket)
    return rotated[:limit]


def _build_member_people_state(web_user):
    """Return privacy-aware people and community context for the member homepage."""
    state = {
        'featured_gamers': [],
        'matched_gamers': [],
        'discovery_gamers': [],
        'suggestion_mode': 'empty',
        'newcomers': [],
        'self_preview': None,
    }
    if not web_user:
        return state

    try:
        from .models import WebUser, WebUserGame, WebFollow, WebUserBlock

        current_uid = web_user.id
        with get_db_session() as db:
            blocked_ids = set()
            for block in db.query(WebUserBlock).filter(
                or_(
                    WebUserBlock.blocker_id == current_uid,
                    WebUserBlock.blocked_id == current_uid,
                )
            ).all():
                blocked_ids.add(
                    block.blocker_id
                    if block.blocked_id == current_uid
                    else block.blocked_id
                )

            following_ids = {
                row[0]
                for row in db.query(WebFollow.following_id).filter(
                    WebFollow.follower_id == current_uid,
                ).all()
            }
            excluded_ids = (
                set(EXCLUDED_USER_IDS)
                | blocked_ids
                | following_ids
                | {current_uid}
            )
            eligible = db.query(WebUser).filter(
                WebUser.is_banned == False,
                WebUser.is_disabled == False,
                WebUser.is_hidden == False,
                WebUser.email_verified == True,
                WebUser.allow_discovery == True,
                ~WebUser.id.in_(excluded_ids),
            )
            candidate_users = eligible.order_by(
                WebUser.last_login_at.desc(),
                WebUser.updated_at.desc(),
            ).limit(80).all()
            recent_newcomer_pool = eligible.order_by(
                WebUser.created_at.desc()
            ).limit(24).all()
            newcomer_users = recent_newcomer_pool[:4]

            all_users = []
            seen_user_ids = set()
            for user in candidate_users + newcomer_users:
                if user.id not in seen_user_ids:
                    all_users.append(user)
                    seen_user_ids.add(user.id)
            user_ids = [user.id for user in all_users]
            context_user_ids = list(dict.fromkeys(user_ids + [current_uid]))

            library_rows = []
            community_rows = []
            friend_counts = {}
            if context_user_ids:
                library_rows = db.query(WebUserGame).filter(
                    WebUserGame.web_user_id.in_(context_user_ids),
                ).order_by(
                    WebUserGame.is_favorite.desc(),
                    WebUserGame.updated_at.desc(),
                ).all()
                community_rows = db.query(
                    WebCommunityMember.user_id,
                    WebCommunity,
                ).join(
                    WebCommunity,
                    WebCommunity.id == WebCommunityMember.community_id,
                ).filter(
                    WebCommunityMember.user_id.in_(context_user_ids),
                    WebCommunity.is_active == True,
                    WebCommunity.is_banned == False,
                    WebCommunity.network_status == 'approved',
                ).all()
                if user_ids:
                    mutual_rows = db.execute(text("""
                        SELECT outgoing.follower_id, COUNT(*) AS friend_count
                        FROM web_follows outgoing
                        JOIN web_follows incoming
                          ON incoming.follower_id = outgoing.following_id
                         AND incoming.following_id = outgoing.follower_id
                        WHERE outgoing.follower_id IN :user_ids
                        GROUP BY outgoing.follower_id
                    """).bindparams(bindparam('user_ids', expanding=True)), {
                        'user_ids': user_ids,
                    }).fetchall()
                    friend_counts = {row[0]: row[1] for row in mutual_rows}

            libraries = {}
            current_library_names = set()
            for game in library_rows:
                normalized_name = (game.name or '').strip().lower()
                if game.web_user_id == current_uid:
                    if normalized_name:
                        current_library_names.add(normalized_name)
                libraries.setdefault(game.web_user_id, []).append(game)

            communities = {}
            community_rows_by_user = {}
            for user_id, community in community_rows:
                community_rows_by_user.setdefault(user_id, []).append(community)
            for user_id, rows in community_rows_by_user.items():
                communities[user_id] = [{
                    'id': community.id,
                    'name': community.name,
                    'icon_url': community.icon_url or '',
                    'platform': (
                        community.platform.value
                        if hasattr(community.platform, 'value')
                        else str(community.platform)
                    ),
                } for community in dedupe_community_rows(rows)]
            current_community_names = {
                item['name'].strip().lower()
                for item in communities.get(current_uid, [])
                if item.get('name')
            }

            def parse_json_list(raw_value):
                if not raw_value:
                    return []
                try:
                    value = json.loads(raw_value)
                    return value if isinstance(value, list) else []
                except (TypeError, ValueError):
                    return []

            def public_games_for(user, own_profile=False):
                from .game_artwork import normalize_game_artwork_url
                favorite_games = parse_json_list(user.favorite_games)
                games = []
                for game in favorite_games:
                    if isinstance(game, dict) and game.get('name'):
                        games.append({
                            'name': game['name'],
                            'cover_url': normalize_game_artwork_url(
                                game.get('cover_url'),
                                game.get('steam_app_id') or game.get('steam_id'),
                            ),
                        })
                    elif isinstance(game, str) and game.strip():
                        games.append({'name': game.strip(), 'cover_url': ''})
                if not games and (own_profile or user.share_steam_library):
                    games = [{
                        'name': game.name,
                        'cover_url': normalize_game_artwork_url(
                            game.cover_url,
                            game.steam_app_id,
                        ),
                    } for game in libraries.get(user.id, [])]
                return games[:3]

            def serialize_member(user, own_profile=False):
                user_library = libraries.get(user.id, [])
                visible_library_names = set()
                if own_profile or user.share_steam_library:
                    visible_library_names = {
                        (game.name or '').strip().lower()
                        for game in user_library
                        if game.name
                    }
                favorite_names = {
                    game['name'].strip().lower()
                    for game in public_games_for(user, own_profile=own_profile)
                    if game.get('name')
                }
                visible_game_names = visible_library_names | favorite_names
                common_game_names = sorted(
                    visible_game_names & current_library_names
                )
                playstyle = parse_json_list(user.playstyle)
                if not playstyle and user.playstyle:
                    playstyle = [user.playstyle]
                current_playstyle = parse_json_list(web_user.playstyle)
                if not current_playstyle and web_user.playstyle:
                    current_playstyle = [web_user.playstyle]
                normalized_current_playstyle = {
                    str(value).strip().lower()
                    for value in current_playstyle
                    if str(value).strip()
                }
                matching_playstyle = [
                    str(value).strip()
                    for value in playstyle
                    if str(value).strip().lower() in normalized_current_playstyle
                ]
                platforms = parse_json_list(user.gaming_platforms)
                current_platforms = {
                    str(value).strip().lower()
                    for value in parse_json_list(web_user.gaming_platforms)
                    if str(value).strip()
                }
                matching_platforms = [
                    str(value).strip()
                    for value in platforms
                    if str(value).strip().lower() in current_platforms
                ]
                interests = parse_json_list(user.favorite_genres)
                current_interests = {
                    str(value).strip().lower()
                    for value in parse_json_list(web_user.favorite_genres)
                    if str(value).strip()
                }
                matching_interests = [
                    str(value).strip()
                    for value in interests
                    if str(value).strip().lower() in current_interests
                ]
                member_communities = communities.get(user.id, [])
                shared_communities = [
                    item['name']
                    for item in member_communities
                    if item.get('name', '').strip().lower() in current_community_names
                ]
                current_game_match = bool(
                    user.show_playing_status
                    and user.current_game
                    and user.current_game.strip().lower() in current_library_names
                )
                reasons = []
                if common_game_names:
                    count = len(common_game_names)
                    reasons.append(
                        f"{count} game{'s' if count != 1 else ''} in common"
                    )
                if shared_communities:
                    reasons.append(f"Both in {shared_communities[0]}")
                if matching_playstyle:
                    reasons.append(f"{matching_playstyle[0]} playstyle")
                if matching_interests:
                    reasons.append(f"Both like {matching_interests[0]}")
                if matching_platforms:
                    reasons.append(f"Both play on {matching_platforms[0]}")
                if current_game_match:
                    reasons.append(f"Playing {user.current_game}")
                if user.is_live:
                    reasons.insert(0, 'Live now')
                recommendation_score = (
                    len(common_game_names) * 20
                    + len(shared_communities) * 12
                    + len(matching_playstyle) * 6
                    + len(matching_interests) * 5
                    + len(matching_platforms) * 4
                    + (15 if current_game_match else 0)
                    + (8 if user.is_live else 0)
                )
                return {
                    'id': user.id,
                    'username': user.username,
                    'display_name': user.display_name or user.username,
                    'avatar_url': user.avatar_url or user.steam_avatar or '',
                    'banner_url': user.banner_url or '',
                    'bio': (user.bio or '')[:180],
                    'level': user.web_level or 1,
                    'legacy_score': user.legacy_score or 0,
                    'follower_count': user.follower_count or 0,
                    'following_count': user.following_count or 0,
                    'friend_count': friend_counts.get(user.id, 0),
                    'post_count': user.post_count or 0,
                    'common_games': len(common_game_names),
                    'common_game_names': common_game_names[:3],
                    'top_games': public_games_for(user, own_profile=own_profile),
                    'communities': member_communities[:3],
                    'community_count': len(member_communities),
                    'shared_communities': shared_communities[:2],
                    'playstyle': playstyle[:3],
                    'matching_playstyle': matching_playstyle[:2],
                    'platforms': platforms[:4],
                    'matching_platforms': matching_platforms[:2],
                    'matching_interests': matching_interests[:2],
                    'current_game': (
                        user.current_game
                        if user.show_playing_status and user.current_game
                        else ''
                    ),
                    'is_live': bool(user.is_live),
                    'live_url': user.live_url or '',
                    'joined_label': (
                        time.strftime('%b %Y', time.gmtime(user.created_at))
                        if user.created_at else ''
                    ),
                    'is_following': user.id in following_ids,
                    'recommendation_reasons': reasons[:3],
                    'recommendation_score': recommendation_score,
                }

            ranked_members = [serialize_member(user) for user in candidate_users]
            ranked_members.sort(
                key=lambda member: member['recommendation_score'],
                reverse=True,
            )
            matched = [
                member for member in ranked_members
                if member['recommendation_score'] > 0
            ]
            discovery = [
                member for member in ranked_members
                if member['recommendation_score'] == 0
            ]
            state['matched_gamers'] = _rotating_member_candidates(matched)
            state['discovery_gamers'] = _rotating_member_candidates(discovery)
            state['suggestion_mode'] = (
                'matched' if matched else 'discovery' if discovery else 'empty'
            )
            state['featured_gamers'] = (matched or discovery)[:2]
            state['newcomers'] = [serialize_member(user) for user in newcomer_users]
            state['self_preview'] = serialize_member(web_user, own_profile=True)
    except Exception as e:
        logger.warning(
            'discover people state failed for user %s: %s',
            web_user.id,
            e,
        )
    return state


def _build_member_announcement_preview():
    """Return the three newest curated updates for the homepage rail."""
    try:
        from .models import WebSiteAnnouncement

        with get_db_session() as db:
            rows = db.query(WebSiteAnnouncement).order_by(
                WebSiteAnnouncement.created_at.desc()
            ).limit(3).all()
            return [{
                'id': row.id,
                'title': row.title,
                'category': row.category,
                'is_pinned': row.is_pinned,
                'created_at': row.created_at,
            } for row in rows]
    except Exception as e:
        logger.warning('discover announcement preview failed: %s', e)
        return []


@web_login_required
@add_web_user_context
@require_http_methods(['GET'])
def member_people_suggestions(request):
    """Refresh homepage people suggestions after the member follows someone."""
    if request.GET.get('fragment') != '1':
        return redirect('questlog_web_gamers')

    response = render(
        request,
        'questlog_web/partials/member_people_suggestions.html',
        {'member_people': _build_member_people_state(request.web_user)},
    )
    response['Cache-Control'] = 'no-store'
    return response


_MEMBER_HOME_INTERACTIONS = {
    'active_group_opened',
    'active_run_opened',
    'build_opened',
    'community_opened',
    'creator_opened',
    'destination_action',
    'game_context_restored',
    'game_saved',
    'game_selected',
    'group_signal_opened',
    'live_creator_opened',
    'person_followed',
    'person_profile_opened',
    'play_together_opened',
    'server_status_opened',
}
_MEMBER_HOME_CONTEXTS = {
    'none',
    'soulslike',
    'ffxiv',
    'survival',
    'generic',
    'community',
    'creator',
    'group',
    'profile',
}


@api_login_required
@require_http_methods(['POST'])
@ratelimit(key='ip', rate='120/h', block=True)
def api_member_home_interaction(request):
    """Record a small allowlisted homepage event without IP collection."""
    try:
        payload = json.loads(request.body or b'{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    event_name = str(payload.get('event') or '').strip()
    context = str(payload.get('context') or 'none').strip().lower()
    if event_name not in _MEMBER_HOME_INTERACTIONS:
        return JsonResponse({'error': 'Unsupported event'}, status=400)
    if context not in _MEMBER_HOME_CONTEXTS:
        context = 'none'
    from app.pageview_middleware import record_product_interaction
    record_product_interaction(
        event_name,
        user_id=request.web_user.id,
        context=context,
    )
    return JsonResponse({'success': True})


@add_web_user_context
def _legacy_discover(request):
    """Legacy discovery renderer retained while its data dependencies migrate."""
    import random as _random
    import asyncio
    now = int(time.time())
    hour_ago = now - 3600

    live_streamers = []
    lfg_groups = []
    active_games = []
    featured_communities = []
    game_servers = []
    community_counts = {}  # platform -> count of approved communities
    groups_last_hour = 0

    recently_streamed = []
    try:
        from .models import WebUser, WebCreatorProfile, WebCommunity
        from sqlalchemy import func
        _STABLE_CDN = ('https://static-cdn.jtvnw.net/', 'https://yt3.', 'https://yt3.ggpht.')
        def _valid_avatar(a):
            if not a: return None
            if a.startswith('/media/'): return a
            if any(a.startswith(cdn) for cdn in _STABLE_CDN): return a
            return None
        thirty_days_ago = now - (30 * 86400)
        with get_db_session() as db:
            # --- Live streamers (max 4) and recently streamed (max 4) ---
            creator_rows = db.query(WebCreatorProfile, WebUser).join(
                WebUser, WebUser.id == WebCreatorProfile.user_id
            ).filter(
                WebCreatorProfile.allow_discovery == True,
                WebUser.allow_discovery == True,
                WebUser.is_banned == False,
                WebUser.is_disabled == False,
                WebUser.is_hidden == False,
            ).order_by(
                WebUser.is_live.desc(),
                WebCreatorProfile.is_current_cotm.desc(),
                WebCreatorProfile.is_current_cotw.desc(),
                WebCreatorProfile.follower_count.desc(),
            ).limit(20).all()

            for cp, u in creator_rows:
                # All connected platforms (used for LIVE display - show all active streams)
                all_platforms = []
                if cp.twitch_url:
                    all_platforms.append({'platform': 'twitch', 'url': cp.twitch_url})
                if cp.youtube_url:
                    all_platforms.append({'platform': 'youtube', 'url': cp.youtube_url})
                if cp.kick_url:
                    all_platforms.append({'platform': 'kick', 'url': cp.kick_url})

                # For "Previously Live": only the platform actually detected live last session
                last_platform = cp.latest_stream_platform if cp.latest_stream_platform else None
                url_map = {'twitch': cp.twitch_url, 'youtube': cp.youtube_url, 'kick': cp.kick_url}
                prev_platforms = [{'platform': last_platform, 'url': url_map.get(last_platform)}] if last_platform and url_map.get(last_platform) else []

                # Primary platform = first connected (for backwards compat)
                platform = all_platforms[0]['platform'] if all_platforms else None
                stream_url = all_platforms[0]['url'] if all_platforms else None

                resolved_avatar = _valid_avatar(cp.avatar_url) or _valid_avatar(u.avatar_url)
                base_entry = {
                    'username': u.username,
                    'display_name': cp.display_name or u.username,
                    'avatar_url': resolved_avatar,
                    'is_live': bool(u.is_live),
                    'is_cotm': bool(cp.is_current_cotm),
                    'is_cotw': bool(cp.is_current_cotw),
                    'current_game': u.current_game or '',
                    'platform': platform,
                    'stream_url': stream_url,
                    'follower_count': u.follower_count or cp.follower_count or 0,
                }

                if u.is_live and len(live_streamers) < 4:
                    live_streamers.append({**base_entry, 'platforms': all_platforms})
                elif not u.is_live and platform and len(recently_streamed) < 4:
                    # Only show in "Recently Streamed" if they have a stream platform
                    # and have an actual stream history within the last 30 days
                    last_streamed = getattr(cp, 'latest_stream_ended_at', None) or 0
                    if last_streamed >= thirty_days_ago:
                        recently_streamed.append({**base_entry, 'platforms': prev_platforms})

            # --- LFG groups (6 most recent open groups) with urgency tags ---
            groups = db.query(WebLFGGroup).filter(
                WebLFGGroup.status == 'open',
            ).order_by(WebLFGGroup.created_at.desc()).limit(6).all()

            for g in groups:
                slots_left = (g.group_size or 4) - (g.current_size or 1)
                fill_pct = (g.current_size or 1) / (g.group_size or 4)
                if slots_left == 0:
                    urgency = 'full'
                elif fill_pct >= 0.75:
                    urgency = 'almost_full'
                elif g.created_at and g.created_at >= hour_ago:
                    urgency = 'new'
                else:
                    urgency = 'recruiting'
                lfg_groups.append({
                    'id': g.id,
                    'share_token': g.share_token,
                    'title': g.title,
                    'game_name': g.game_name,
                    'game_image_url': g.game_image_url,
                    'current_size': g.current_size,
                    'group_size': g.group_size,
                    'slots_left': slots_left,
                    'status': g.status,
                    'scheduled_time': g.scheduled_time,
                    'created_at': g.created_at,
                    'urgency': urgency,
                })

            # --- Groups active in last hour (for section header badge) ---
            groups_last_hour = db.query(WebLFGGroup).filter(
                WebLFGGroup.status == 'open',
                WebLFGGroup.created_at >= hour_ago,
            ).count()

            # --- Active games: aggregate groups by game_name ---
            game_counts = db.query(
                WebLFGGroup.game_name,
                WebLFGGroup.game_image_url,
                func.count(WebLFGGroup.id).label('group_count'),
            ).filter(
                WebLFGGroup.status == 'open',
            ).group_by(
                WebLFGGroup.game_name, WebLFGGroup.game_image_url
            ).order_by(func.count(WebLFGGroup.id).desc()).limit(6).all()

            live_by_game = {}
            for s in live_streamers:
                if s['is_live'] and s['current_game']:
                    key = s['current_game'].lower()
                    live_by_game[key] = live_by_game.get(key, 0) + 1

            for row in game_counts:
                live_count = live_by_game.get((row.game_name or '').lower(), 0)
                active_games.append({
                    'game_name': row.game_name,
                    'game_image_url': row.game_image_url,
                    'group_count': row.group_count,
                    'live_count': live_count,
                })

            # --- Communities (up to 6 random approved, shown in 2-col grid) ---
            # Order: primary first so dedup keeps the right one per owner
            all_communities = db.query(WebCommunity).filter(
                WebCommunity.network_status == 'approved',
            ).order_by(WebCommunity.is_primary.desc()).all()

            # Fetch live member counts from platform-specific tables for Fluxer communities
            fluxer_ids = [
                c.platform_id for c in all_communities
                if c.platform and c.platform.value == 'fluxer' and c.platform_id
            ]
            fluxer_member_counts = {}
            if fluxer_ids:
                placeholders = ','.join([':fid' + str(i) for i in range(len(fluxer_ids))])
                params = {'fid' + str(i): v for i, v in enumerate(fluxer_ids)}
                rows = db.execute(
                    text(f"SELECT guild_id, member_count FROM web_fluxer_guild_settings WHERE guild_id IN ({placeholders})"),
                    params,
                ).fetchall()
                fluxer_member_counts = {r[0]: r[1] for r in rows}

            serialized_communities = []
            for c in dedupe_community_rows(all_communities):
                plat = c.platform.value if c.platform else 'discord'
                community_counts[plat] = community_counts.get(plat, 0) + 1
                # Use live count from bot settings table when available, fall back to stored value
                if plat == 'fluxer' and c.platform_id and c.platform_id in fluxer_member_counts:
                    live_count = fluxer_member_counts[c.platform_id] or c.member_count or 0
                else:
                    live_count = c.member_count or 0
                import re as _re
                c_slug = _re.sub(r'[^a-z0-9]+', '-', c.name.lower()).strip('-')
                serialized_communities.append({
                    'id': c.id,
                    'slug': c_slug,
                    'name': c.name,
                    'description': c.description or '',
                    'avatar_url': c.icon_url or '',
                    'platform': plat,
                    'member_count': live_count,
                })

            featured_communities = _random.sample(
                serialized_communities, min(6, len(serialized_communities))
            )

    except Exception as e:
        logger.error('discover view error: %s', e)

    member_home = _build_member_home_state(request.web_user)

    # Game server strip is loaded client-side via JS after page load to avoid blocking LCP

    # --- Community Steam widgets ---
    # Raw pool data (expensive Steam API calls) cached 15 min - shared across workers.
    # Community Picks shuffle is re-run every request from the cached pool so it's
    # always random. Most Played is deterministic so it comes straight from cache.
    top_owned_games = []
    community_picks = []
    _POOL_CACHE_KEY = 'discover_steam_pool_v2'
    try:
        import random as _rng
        from collections import Counter
        import requests as _req
        from django.core.cache import cache as _cache
        from .models import WebUser as _WebUser
        from .helpers import STEAM_API_KEY as _STEAM_KEY
        from .helpers import get_steam_cover_url as _steam_cover_url

        _SEXUAL_DESCRIPTOR_IDS = {1, 3, 4}
        _NAME_EXCLUDE = ('test server', 'beta server', 'dedicated server', ' pts', 'public test', 'demo')

        def _ensure_steam_tags(aid, db, _req):
            existing = db.execute(
                text('SELECT COUNT(*) FROM web_steam_app_tags WHERE app_id = :a'),
                {'a': aid}
            ).scalar()
            if existing:
                return
            tags = set()
            try:
                r = _req.get(
                    f'https://store.steampowered.com/api/appdetails?appids={aid}&filters=content_descriptors,categories,genres',
                    timeout=4,
                )
                data = (r.json() or {}).get(str(aid), {}).get('data', {})
                descriptor_ids = set(data.get('content_descriptors', {}).get('ids') or [])
                if descriptor_ids & _SEXUAL_DESCRIPTOR_IDS:
                    tags.add('sexual content')
                for c in data.get('categories', []):
                    tags.add(c.get('description', '').lower())
                for g in data.get('genres', []):
                    tags.add(g.get('description', '').lower())
            except Exception:
                pass
            try:
                r = _req.get(
                    f'https://steamspy.com/api.php?request=appdetails&appid={aid}',
                    timeout=5,
                )
                for tag in ((r.json() or {}).get('tags') or {}).keys():
                    tags.add(tag.lower())
            except Exception:
                pass
            if not tags:
                tags.add('untagged')
            db.execute(
                text('INSERT IGNORE INTO web_steam_app_tags (app_id, tag_name) VALUES ' +
                     ', '.join(f"({aid}, :t{i})" for i, _ in enumerate(tags))),
                {f't{i}': t for i, t in enumerate(tags)}
            )
            db.commit()

        # Try to load the cached pool (raw counters + names + adult_ids)
        _pool = _cache.get(_POOL_CACHE_KEY)

        if _pool is None:
            # Cache miss - fetch from Steam APIs and store the raw pool
            with get_db_session() as db:
                steam_users = db.query(_WebUser.steam_id).filter(
                    _WebUser.share_steam_library == True,
                    _WebUser.steam_id.isnot(None),
                    _WebUser.steam_id != '',
                    _WebUser.is_banned == False,
                    _WebUser.is_disabled == False,
                    _WebUser.is_hidden == False,
                ).limit(50).all()
                adult_rows = db.execute(
                    text("""SELECT DISTINCT app_id FROM web_steam_app_tags
                            WHERE tag_name IN ('sexual content','adult only sexual content',
                            'frequent nudity or sexual content','hentai','eroge',
                            'explicit sexual content')""")
                ).fetchall()
                adult_ids = {r[0] for r in adult_rows}
                mp_rows = db.execute(
                    text("SELECT DISTINCT app_id FROM web_steam_app_tags WHERE tag_name IN ('multiplayer','co-op','online co-op','multi-player')")
                ).fetchall()
                mp_ids = {r[0] for r in mp_rows}

            owned_counts = Counter()
            hours_totals = Counter()
            game_names = {}
            for (steam_id,) in steam_users:
                try:
                    resp = steam_api_get(
                        'https://api.steampowered.com/IPlayerService/GetRecentlyPlayedGames/v1/',
                        _STEAM_KEY,
                        params={'steamid': steam_id, 'count': 0},
                        timeout=4,
                    )
                    for g in resp.json().get('response', {}).get('games', []):
                        aid = g.get('appid')
                        gname = g.get('name', '')
                        if not aid or aid in adult_ids:
                            continue
                        if any(x in gname.lower() for x in _NAME_EXCLUDE):
                            continue
                        owned_counts[aid] += 1
                        hours_totals[aid] += g.get('playtime_2weeks', 0)
                        if aid not in game_names:
                            game_names[aid] = gname
                except Exception:
                    continue

            picks_owned = Counter()
            picks_names = {}
            for (steam_id,) in steam_users:
                try:
                    resp2 = steam_api_get(
                        'https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/',
                        _STEAM_KEY,
                        params={'steamid': steam_id,
                                'include_appinfo': 1, 'include_played_free_games': 1},
                        timeout=4,
                    )
                    for g in resp2.json().get('response', {}).get('games', []):
                        aid = g.get('appid')
                        gname = g.get('name', '')
                        if not aid or aid in adult_ids or not gname:
                            continue
                        if any(x in gname.lower() for x in _NAME_EXCLUDE):
                            continue
                        picks_owned[aid] += 1
                        if aid not in picks_names:
                            picks_names[aid] = gname
                except Exception:
                    continue

            # Seed tags for untagged picks candidates (max 20 per request)
            all_pick_aids = list(picks_owned.keys())
            with get_db_session() as db:
                if all_pick_aids:
                    tagged_rows = db.execute(
                        text('SELECT DISTINCT app_id FROM web_steam_app_tags WHERE app_id IN :aids'),
                        {'aids': tuple(all_pick_aids)}
                    ).fetchall()
                    already_tagged = {r[0] for r in tagged_rows}
                    for aid in [a for a in all_pick_aids if a not in already_tagged][:20]:
                        _ensure_steam_tags(aid, db, _req)
                adult_rows2 = db.execute(
                    text("""SELECT DISTINCT app_id FROM web_steam_app_tags
                            WHERE tag_name IN ('sexual content','adult only sexual content',
                            'frequent nudity or sexual content','hentai','eroge',
                            'explicit sexual content')""")
                ).fetchall()
                adult_ids.update(r[0] for r in adult_rows2)

            _pool = {
                'owned_counts': dict(owned_counts),
                'hours_totals': dict(hours_totals),
                'game_names': game_names,
                'picks_owned': dict(picks_owned),
                'picks_names': picks_names,
                'adult_ids': list(adult_ids),
                'mp_ids': list(mp_ids),
            }
            _cache.set(_POOL_CACHE_KEY, _pool, 900)

        # Build widgets from pool (always fresh shuffle for Community Picks)
        owned_counts = Counter(_pool['owned_counts'])
        hours_totals = Counter(_pool['hours_totals'])
        game_names = _pool['game_names']
        picks_owned = Counter(_pool['picks_owned'])
        picks_names = _pool['picks_names']
        adult_ids = set(_pool['adult_ids'])
        mp_ids = set(_pool['mp_ids'])

        if owned_counts:
            top_aids = [aid for aid, _ in hours_totals.most_common(5) if game_names.get(aid)]
            top_owned_games = [
                {
                    'app_id': aid,
                    'name': game_names[aid],
                    'count': owned_counts[aid],
                    'hours': round(hours_totals[aid] / 60, 1),
                    'cover_url': _steam_cover_url(aid),
                    'steam_url': f'https://store.steampowered.com/app/{aid}/',
                    'is_mp': aid in mp_ids,
                }
                for aid in top_aids
            ]

            # Community Picks: fresh random shuffle every request from the full owned pool
            exclude = set(top_aids)
            pool = [aid for aid in picks_owned
                    if aid not in exclude and aid not in adult_ids and picks_names.get(aid)]
            _rng.shuffle(pool)
            community_picks = [
                {
                    'app_id': aid,
                    'name': picks_names[aid],
                    'owners': picks_owned[aid],
                    'cover_url': _steam_cover_url(aid),
                    'steam_url': f'https://store.steampowered.com/app/{aid}/',
                    'is_mp': aid in mp_ids,
                }
                for aid in pool[:5]
                if picks_names.get(aid)
            ]
    except Exception as e:
        logger.error('discover steam widgets error: %s', e)

    from .landing_context import (
        build_landing_game_capabilities,
        build_landing_game_capabilities_json,
    )
    context = {
        'web_user': request.web_user,
        'active_page': 'discover',
        'live_streamers': live_streamers,
        'recently_streamed': recently_streamed,
        'lfg_groups': lfg_groups,
        'active_games': active_games,
        'featured_communities': featured_communities,
        'community_counts': community_counts,
        'groups_last_hour': groups_last_hour,
        'game_servers': game_servers,
        'top_owned_games': top_owned_games,
        'community_picks': community_picks,
        'landing_game_capabilities': build_landing_game_capabilities(),
        'landing_game_capabilities_json': (
            build_landing_game_capabilities_json()
        ),
    }
    return render(request, 'questlog_web/discover.html', context)


def discover(request):
    """Canonicalize the retired duplicate discovery route to game discovery."""
    return redirect('questlog_web_games')


@add_web_user_context
def community_guidelines(request):
    """QuestLog Network community guidelines page."""
    return render(request, 'questlog_web/community_guidelines.html', {
        'web_user': request.web_user,
        'active_page': 'community_guidelines',
    })


# =============================================================================
# DISCOVERY VIEW
# =============================================================================

@add_web_user_context
def _render_member_home_legacy(request):
    """Render the authenticated, personalized My QuestLog workspace."""
    import random as _random
    import asyncio
    now = int(time.time())
    hour_ago = now - 3600

    live_streamers = []
    lfg_groups = []
    active_games = []
    featured_communities = []
    game_servers = []
    community_counts = {}  # platform -> count of approved communities
    groups_last_hour = 0

    recently_streamed = []
    try:
        from .models import WebUser, WebCreatorProfile, WebCommunity
        from sqlalchemy import func
        _STABLE_CDN = ('https://static-cdn.jtvnw.net/', 'https://yt3.', 'https://yt3.ggpht.')
        def _valid_avatar(a):
            if not a: return None
            if a.startswith('/media/'): return a
            if any(a.startswith(cdn) for cdn in _STABLE_CDN): return a
            return None
        thirty_days_ago = now - (30 * 86400)
        with get_db_session() as db:
            # --- Live streamers (max 4) and recently streamed (max 4) ---
            creator_rows = db.query(WebCreatorProfile, WebUser).join(
                WebUser, WebUser.id == WebCreatorProfile.user_id
            ).filter(
                WebCreatorProfile.allow_discovery == True,
                WebUser.allow_discovery == True,
                WebUser.is_banned == False,
                WebUser.is_disabled == False,
                WebUser.is_hidden == False,
            ).order_by(
                WebUser.is_live.desc(),
                WebCreatorProfile.is_current_cotm.desc(),
                WebCreatorProfile.is_current_cotw.desc(),
                WebCreatorProfile.follower_count.desc(),
            ).limit(20).all()

            for cp, u in creator_rows:
                # All connected platforms (used for LIVE display - show all active streams)
                all_platforms = []
                if cp.twitch_url:
                    all_platforms.append({'platform': 'twitch', 'url': cp.twitch_url})
                if cp.youtube_url:
                    all_platforms.append({'platform': 'youtube', 'url': cp.youtube_url})
                if cp.kick_url:
                    all_platforms.append({'platform': 'kick', 'url': cp.kick_url})

                # For "Previously Live": only the platform actually detected live last session
                last_platform = cp.latest_stream_platform if cp.latest_stream_platform else None
                url_map = {'twitch': cp.twitch_url, 'youtube': cp.youtube_url, 'kick': cp.kick_url}
                prev_platforms = [{'platform': last_platform, 'url': url_map.get(last_platform)}] if last_platform and url_map.get(last_platform) else []

                # Primary platform = first connected (for backwards compat)
                platform = all_platforms[0]['platform'] if all_platforms else None
                stream_url = all_platforms[0]['url'] if all_platforms else None

                resolved_avatar = _valid_avatar(cp.avatar_url) or _valid_avatar(u.avatar_url)
                base_entry = {
                    'username': u.username,
                    'display_name': cp.display_name or u.username,
                    'avatar_url': resolved_avatar,
                    'is_live': bool(u.is_live),
                    'is_cotm': bool(cp.is_current_cotm),
                    'is_cotw': bool(cp.is_current_cotw),
                    'current_game': u.current_game or '',
                    'platform': platform,
                    'stream_url': stream_url,
                    'follower_count': u.follower_count or cp.follower_count or 0,
                }

                if u.is_live and len(live_streamers) < 4:
                    live_streamers.append({**base_entry, 'platforms': all_platforms})
                elif not u.is_live and platform and len(recently_streamed) < 4:
                    # Only show in "Recently Streamed" if they have a stream platform
                    # and have an actual stream history within the last 30 days
                    last_streamed = getattr(cp, 'latest_stream_ended_at', None) or 0
                    if last_streamed >= thirty_days_ago:
                        recently_streamed.append({**base_entry, 'platforms': prev_platforms})

            # --- LFG groups (6 most recent open groups) with urgency tags ---
            groups = db.query(WebLFGGroup).filter(
                WebLFGGroup.status == 'open',
            ).order_by(WebLFGGroup.created_at.desc()).limit(6).all()

            for g in groups:
                slots_left = (g.group_size or 4) - (g.current_size or 1)
                fill_pct = (g.current_size or 1) / (g.group_size or 4)
                if slots_left == 0:
                    urgency = 'full'
                elif fill_pct >= 0.75:
                    urgency = 'almost_full'
                elif g.created_at and g.created_at >= hour_ago:
                    urgency = 'new'
                else:
                    urgency = 'recruiting'
                lfg_groups.append({
                    'id': g.id,
                    'share_token': g.share_token,
                    'title': g.title,
                    'game_name': g.game_name,
                    'game_image_url': g.game_image_url,
                    'current_size': g.current_size,
                    'group_size': g.group_size,
                    'slots_left': slots_left,
                    'status': g.status,
                    'created_at': g.created_at,
                    'urgency': urgency,
                })

            # --- Groups active in last hour (for section header badge) ---
            groups_last_hour = db.query(WebLFGGroup).filter(
                WebLFGGroup.status == 'open',
                WebLFGGroup.created_at >= hour_ago,
            ).count()

            # --- Active games: aggregate groups by game_name ---
            game_counts = db.query(
                WebLFGGroup.game_name,
                WebLFGGroup.game_image_url,
                func.count(WebLFGGroup.id).label('group_count'),
            ).filter(
                WebLFGGroup.status == 'open',
            ).group_by(
                WebLFGGroup.game_name, WebLFGGroup.game_image_url
            ).order_by(func.count(WebLFGGroup.id).desc()).limit(6).all()

            live_by_game = {}
            for s in live_streamers:
                if s['is_live'] and s['current_game']:
                    key = s['current_game'].lower()
                    live_by_game[key] = live_by_game.get(key, 0) + 1

            for row in game_counts:
                live_count = live_by_game.get((row.game_name or '').lower(), 0)
                active_games.append({
                    'game_name': row.game_name,
                    'game_image_url': row.game_image_url,
                    'group_count': row.group_count,
                    'live_count': live_count,
                })

            # --- Communities (up to 6 random approved, shown in 2-col grid) ---
            # Order: primary first so dedup keeps the right one per owner
            all_communities = db.query(WebCommunity).filter(
                WebCommunity.network_status == 'approved',
            ).order_by(WebCommunity.is_primary.desc()).all()

            # Fetch live member counts from platform-specific tables for Fluxer communities
            fluxer_ids = [
                c.platform_id for c in all_communities
                if c.platform and c.platform.value == 'fluxer' and c.platform_id
            ]
            fluxer_member_counts = {}
            if fluxer_ids:
                placeholders = ','.join([':fid' + str(i) for i in range(len(fluxer_ids))])
                params = {'fid' + str(i): v for i, v in enumerate(fluxer_ids)}
                rows = db.execute(
                    text(f"SELECT guild_id, member_count FROM web_fluxer_guild_settings WHERE guild_id IN ({placeholders})"),
                    params,
                ).fetchall()
                fluxer_member_counts = {r[0]: r[1] for r in rows}

            serialized_communities = []
            for c in dedupe_community_rows(all_communities):
                plat = c.platform.value if c.platform else 'discord'
                community_counts[plat] = community_counts.get(plat, 0) + 1
                # Use live count from bot settings table when available, fall back to stored value
                if plat == 'fluxer' and c.platform_id and c.platform_id in fluxer_member_counts:
                    live_count = fluxer_member_counts[c.platform_id] or c.member_count or 0
                else:
                    live_count = c.member_count or 0
                import re as _re
                c_slug = _re.sub(r'[^a-z0-9]+', '-', c.name.lower()).strip('-')
                serialized_communities.append({
                    'id': c.id,
                    'slug': c_slug,
                    'name': c.name,
                    'description': c.description or '',
                    'avatar_url': c.icon_url or '',
                    'platform': plat,
                    'member_count': live_count,
                })

            featured_communities = _random.sample(
                serialized_communities, min(6, len(serialized_communities))
            )

    except Exception as e:
        logger.error('discover view error: %s', e)

    # Game server strip is loaded client-side via JS after page load to avoid blocking LCP

    # --- Community Steam widgets ---
    # Raw pool data (expensive Steam API calls) cached 15 min - shared across workers.
    # Community Picks shuffle is re-run every request from the cached pool so it's
    # always random. Most Played is deterministic so it comes straight from cache.
    top_owned_games = []
    community_picks = []
    _POOL_CACHE_KEY = 'discover_steam_pool_v2'
    _POOL_FILL_KEY  = 'discover_steam_pool_filling'
    try:
        import random as _rng
        from collections import Counter
        from django.core.cache import cache as _cache
        from .helpers import get_steam_cover_url as _steam_cover_url

        _pool = _cache.get(_POOL_CACHE_KEY)

        if _pool is None:
            # Cache cold - kick off a background fill so the NEXT request is fast.
            # This request returns empty widgets immediately rather than blocking 4-8s.
            if not _cache.get(_POOL_FILL_KEY):
                _cache.set(_POOL_FILL_KEY, 1, 120)  # prevent stampede for 2 min
                import threading as _threading
                def _fill_pool():
                    import requests as _req
                    from collections import Counter as _Counter
                    from django.core.cache import cache as _c
                    from sqlalchemy import text as _text
                    from app.db import get_db_session as _get_db
                    from app.questlog_web.helpers import STEAM_API_KEY as _KEY
                    _NAME_EXCLUDE = ('test server', 'beta server', 'dedicated server', ' pts', 'public test', 'demo')
                    try:
                        with _get_db() as db:
                            steam_users = db.query(WebUser.steam_id).filter(
                                WebUser.share_steam_library == True,
                                WebUser.steam_id.isnot(None),
                                WebUser.steam_id != '',
                                WebUser.is_banned == False,
                                WebUser.is_disabled == False,
                                WebUser.is_hidden == False,
                            ).limit(50).all()
                            adult_rows = db.execute(_text(
                                """SELECT DISTINCT app_id FROM web_steam_app_tags
                                   WHERE tag_name IN ('sexual content','adult only sexual content',
                                   'frequent nudity or sexual content','hentai','eroge',
                                   'explicit sexual content')"""
                            )).fetchall()
                            adult_ids = {r[0] for r in adult_rows}
                            mp_rows = db.execute(_text(
                                "SELECT DISTINCT app_id FROM web_steam_app_tags WHERE tag_name IN ('multiplayer','co-op','online co-op','multi-player')"
                            )).fetchall()
                            mp_ids = {r[0] for r in mp_rows}

                        owned_counts = _Counter()
                        hours_totals = _Counter()
                        game_names = {}
                        for (steam_id,) in steam_users:
                            try:
                                resp = steam_api_get(
                                    'https://api.steampowered.com/IPlayerService/GetRecentlyPlayedGames/v1/',
                                    _KEY,
                                    params={'steamid': steam_id, 'count': 0},
                                    timeout=4,
                                )
                                for g in resp.json().get('response', {}).get('games', []):
                                    aid = g.get('appid')
                                    gname = g.get('name', '')
                                    if not aid or aid in adult_ids:
                                        continue
                                    if any(x in gname.lower() for x in _NAME_EXCLUDE):
                                        continue
                                    owned_counts[aid] += 1
                                    hours_totals[aid] += g.get('playtime_2weeks', 0)
                                    if aid not in game_names:
                                        game_names[aid] = gname
                            except Exception:
                                continue

                        picks_owned = _Counter()
                        picks_names = {}
                        for (steam_id,) in steam_users:
                            try:
                                resp2 = steam_api_get(
                                    'https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/',
                                    _KEY,
                                    params={'steamid': steam_id,
                                            'include_appinfo': 1, 'include_played_free_games': 1},
                                    timeout=4,
                                )
                                for g in resp2.json().get('response', {}).get('games', []):
                                    aid = g.get('appid')
                                    gname = g.get('name', '')
                                    if not aid or aid in adult_ids:
                                        continue
                                    if any(x in gname.lower() for x in _NAME_EXCLUDE):
                                        continue
                                    picks_owned[aid] += 1
                                    if aid not in picks_names:
                                        picks_names[aid] = gname
                            except Exception:
                                continue

                        pool_data = {
                            'owned_counts': dict(owned_counts),
                            'hours_totals': dict(hours_totals),
                            'game_names': game_names,
                            'picks_owned': dict(picks_owned),
                            'picks_names': picks_names,
                            'adult_ids': list(adult_ids),
                            'mp_ids': list(mp_ids),
                        }
                        _c.set(_POOL_CACHE_KEY, pool_data, 900)
                    except Exception as _ex:
                        import logging as _log
                        _log.getLogger(__name__).error('steam pool fill failed: %s', _ex)
                    finally:
                        _c.delete(_POOL_FILL_KEY)

                _threading.Thread(target=_fill_pool, daemon=True).start()
            # Return empty widgets this request - next request will have cache
        else:
            owned_counts = Counter(_pool['owned_counts'])
            hours_totals = Counter(_pool['hours_totals'])
            game_names = _pool['game_names']
            picks_owned = Counter(_pool['picks_owned'])
            picks_names = _pool['picks_names']
            adult_ids = set(_pool['adult_ids'])
            mp_ids = set(_pool['mp_ids'])

            if owned_counts:
                top_aids = [aid for aid, _ in hours_totals.most_common(5) if game_names.get(aid)]
                top_owned_games = [
                    {
                        'app_id': aid,
                        'name': game_names[aid],
                        'count': owned_counts[aid],
                        'hours': round(hours_totals[aid] / 60, 1),
                        'cover_url': _steam_cover_url(aid),
                        'steam_url': f'https://store.steampowered.com/app/{aid}/',
                        'is_mp': aid in mp_ids,
                    }
                    for aid in top_aids
                ]

                exclude = set(top_aids)
                pool = [aid for aid in picks_owned
                        if aid not in exclude and aid not in adult_ids and picks_names.get(aid)]
                _rng.shuffle(pool)
                community_picks = [
                    {
                        'app_id': aid,
                        'name': picks_names[aid],
                        'owners': picks_owned[aid],
                        'cover_url': _steam_cover_url(aid),
                        'steam_url': f'https://store.steampowered.com/app/{aid}/',
                        'is_mp': aid in mp_ids,
                    }
                    for aid in pool[:5]
                    if picks_names.get(aid)
                ]
    except Exception as e:
        logger.error('discover steam widgets error: %s', e)

    member_home = _build_member_home_state(request.web_user)
    member_people = _build_member_people_state(request.web_user)
    member_announcements = _build_member_announcement_preview()
    member_lfg_groups = lfg_groups
    if member_home['recent_games']:
        game_names = {
            game['name'].strip().lower()
            for game in member_home['recent_games']
            if game.get('name')
        }
        matching_groups = [
            group for group in lfg_groups
            if (group.get('game_name') or '').strip().lower() in game_names
        ]
        if matching_groups:
            member_lfg_groups = matching_groups
            member_home['activity_is_personalized'] = True
        else:
            member_home['activity_is_personalized'] = False
    else:
        member_home['activity_is_personalized'] = False

    member_signals = []
    if member_home.get('active_run'):
        member_signals.append({
            'icon': 'route',
            'color': 'amber',
            'label': 'Active run',
            'value': f"{member_home['active_run']['deaths']} deaths",
            'href': f"/soulslike/runs/{member_home['active_run']['token']}/",
            'event': 'active_run_opened',
        })
    if member_home.get('play_together_count'):
        count = member_home['play_together_count']
        member_signals.append({
            'icon': 'user-group',
            'color': 'emerald',
            'label': member_home.get('focus_game') or 'Your game',
            'value': f"{count} want{'s' if count == 1 else ''} to play together",
            'href': f"/gamers/?game={quote(member_home.get('focus_game', ''))}",
            'event': 'play_together_opened',
        })
    if member_lfg_groups:
        count = len(member_lfg_groups)
        member_signals.append({
            'icon': 'users',
            'color': 'emerald',
            'label': 'Groups forming',
            'value': f"{count} open now",
            'href': '/lfg/',
            'event': 'group_signal_opened',
        })
    if live_streamers:
        count = len(live_streamers)
        member_signals.append({
            'icon': 'broadcast-tower',
            'color': 'rose',
            'label': 'Creators live',
            'value': f"{count} streaming now",
            'href': '/creators/',
            'event': 'live_creator_opened',
        })
    member_signals = member_signals[:4]

    # Server-side spotlight indie card for LCP - renders in HTML so browser sees
    # the cover image at parse time, no async JS fetch chain needed.
    server_indie_spotlight = None
    server_indie_spotlight_label = ''
    try:
        import random as _rand
        from .models import WebSpotlightSlot as _Slot, WebIndieGame as _IndieGame, WebUser as _WU
        _now = int(time.time())
        with get_db_session() as db:
            def _active_slot(slot_type):
                return db.query(_Slot).filter(
                    _Slot.category == 'indie',
                    _Slot.slot_type == slot_type,
                    _Slot.starts_at <= _now,
                ).filter(
                    (_Slot.expires_at == None) | (_Slot.expires_at > _now)
                ).order_by(_Slot.created_at.desc()).first()

            _slot = _active_slot('month')
            _label = 'Indie of the Month'
            if not _slot:
                _slot = _active_slot('week')
                _label = 'Indie of the Week'
            if not _slot:
                _pool = db.query(_Slot).filter(
                    _Slot.category == 'indie',
                    _Slot.slot_type == 'pool',
                    _Slot.starts_at <= _now,
                ).filter(
                    (_Slot.expires_at == None) | (_Slot.expires_at > _now)
                ).all()
                if _pool:
                    _slot = _rand.choice(_pool)
                    _label = 'Indie Spotlight'
            if _slot:
                _game = db.query(_IndieGame).filter_by(id=_slot.ref_id, is_published=True).first()
                if _game and _game.cover_url:
                    server_indie_spotlight = {
                        'slug': _game.slug,
                        'name': _game.name,
                        'cover_url': _game.cover_url,
                        'spotlight_quote': _game.spotlight_quote or '',
                    }
                    server_indie_spotlight_label = _label
    except Exception as _e:
        logger.warning('discover server spotlight query failed: %s', _e)

    context = {
        'web_user': request.web_user,
        'active_page': 'my_questlog',
        'live_streamers': live_streamers,
        'recently_streamed': recently_streamed,
        'lfg_groups': lfg_groups,
        'member_lfg_groups': member_lfg_groups,
        'member_people': member_people,
        'member_signals': member_signals,
        'member_announcements': member_announcements,
        'active_games': active_games,
        'featured_communities': featured_communities,
        'community_counts': community_counts,
        'groups_last_hour': groups_last_hour,
        'game_servers': game_servers,
        'top_owned_games': top_owned_games,
        'community_picks': community_picks,
        'server_indie_spotlight': server_indie_spotlight,
        'server_indie_spotlight_label': server_indie_spotlight_label,
        'member_home': member_home,
    }
    return render(request, 'questlog_web/my_questlog.html', context)


def _build_member_play_together_state(web_user, member_home):
    """Return owned and explicitly game-matched group context only."""
    state = {'matching_groups': [], 'match_game_names': []}
    if not web_user:
        return state
    game_names = {
        str(game.get('name') or '').strip().casefold()
        for game in member_home.get('recent_games', [])
        if str(game.get('name') or '').strip()
    }
    focus_game = str(member_home.get('focus_game') or '').strip()
    if focus_game:
        game_names.add(focus_game.casefold())
    active_run = member_home.get('active_run') or {}
    journey_game = str(active_run.get('game_label') or '').strip()
    if journey_game:
        game_names.add(journey_game.casefold())
    state['match_game_names'] = sorted(game_names)
    if not game_names:
        return state
    try:
        with get_db_session() as db:
            rows = db.query(WebLFGGroup).filter(
                WebLFGGroup.status == 'open',
                func.lower(WebLFGGroup.game_name).in_(game_names),
            ).order_by(
                WebLFGGroup.scheduled_time.asc(),
                WebLFGGroup.updated_at.desc(),
            ).limit(3).all()
            state['matching_groups'] = [{
                'share_token': row.share_token,
                'title': row.title,
                'game_name': row.game_name,
                'game_image_url': row.game_image_url,
                'current_size': row.current_size,
                'group_size': row.group_size,
                'scheduled_time': row.scheduled_time,
            } for row in rows]
    except Exception as exc:
        logger.warning(
            'My QuestLog matching groups unavailable for user %s: %s',
            web_user.id,
            exc,
        )
    return state


def _member_home_time_label(timestamp):
    """Format an epoch timestamp compactly for the member dashboard."""
    if not timestamp:
        return ''
    return time.strftime(
        '%b %d, %Y at %I:%M %p', time.localtime(int(timestamp)),
    ).replace(' 0', ' ').replace(' at 0', ' at ')


def _select_diverse_member_posts(
    relevant_rows, discovery_rows, user_id, limit=4,
):
    """Prefer relevant posts while preventing one author from filling the panel."""
    rows_by_author = {}
    seen_post_ids = set()
    for post, author in [*relevant_rows, *discovery_rows]:
        post_id = getattr(post, 'id', None)
        if post_id is not None and post_id in seen_post_ids:
            continue
        if post_id is not None:
            seen_post_ids.add(post_id)
        rows_by_author.setdefault(post.author_id, []).append((post, author))

    # This is a player-updates panel, so another member gets the first slot
    # whenever one is available. Each author then gets one post per round.
    author_ids = [
        author_id for author_id in rows_by_author if author_id != user_id
    ]
    if user_id in rows_by_author:
        author_ids.append(user_id)

    selected = []
    round_number = 0
    while len(selected) < limit:
        added = False
        for author_id in author_ids:
            author_rows = rows_by_author[author_id]
            if round_number < len(author_rows):
                selected.append(author_rows[round_number])
                added = True
                if len(selected) >= limit:
                    break
        if not added:
            break
        round_number += 1
    return selected


def _rotate_player_updates(feed_updates, user_id, limit=4, seed=None):
    """Return an author-diverse rotation containing player feed posts only."""
    rng = random.Random(seed)
    pool = list(feed_updates)
    rng.shuffle(pool)

    selected = []
    selected_keys = set()
    selected_authors = set()

    # Prefer distinct authors and other players before using repeat authors or
    # the current member's own posts. Community records never enter this pool.
    for allow_repeated_author in (False, True):
        for update in pool:
            if len(selected) >= limit:
                break
            if update['_update_key'] in selected_keys:
                continue
            if (
                not allow_repeated_author
                and update['_author_id'] in selected_authors
            ):
                continue
            if not allow_repeated_author and update['_author_id'] == user_id:
                continue
            selected.append(update)
            selected_keys.add(update['_update_key'])
            selected_authors.add(update['_author_id'])

    # A member with few or no other visible authors should still see their own
    # player posts instead of an unnecessarily empty panel.
    for update in pool:
        if len(selected) >= limit:
            break
        if update['_update_key'] in selected_keys:
            continue
        selected.append(update)
        selected_keys.add(update['_update_key'])

    return [{
        key: value for key, value in update.items()
        if not key.startswith('_')
    } for update in selected]


def _build_all_player_update_candidates(web_user):
    """Load every general-feed post visible to this member."""
    if not web_user:
        return []

    from .models import WebPost, WebUser, WebUserBlock

    user_id = web_user.id
    with get_db_session() as db:
        blocked_ids = set()
        for block in db.query(WebUserBlock).filter(or_(
            WebUserBlock.blocker_id == user_id,
            WebUserBlock.blocked_id == user_id,
        )).all():
            blocked_ids.add(
                block.blocker_id
                if block.blocked_id == user_id else block.blocked_id
            )

        feed_query = db.query(WebPost, WebUser).join(
            WebUser, WebUser.id == WebPost.author_id,
        ).filter(
            WebPost.is_deleted == False,
            WebPost.is_hidden == False,
            WebPost.post_type != 'member_joined',
            or_(
                WebPost.author_id == user_id,
                and_(
                    WebUser.is_banned == False,
                    WebUser.is_disabled == False,
                    WebUser.is_hidden == False,
                    WebUser.allow_discovery == True,
                ),
            ),
        )
        if blocked_ids:
            feed_query = feed_query.filter(
                ~WebPost.author_id.in_(blocked_ids)
            )
        feed_rows = feed_query.all()
        feed_updates = [{
            '_update_key': f'feed:{post.id}',
            '_author_id': post.author_id,
            'public_id': post.public_id,
            'url': f'/post/{post.public_id}/' if post.public_id else '/feed/',
            'content': post.content or '',
            'game_name': public_game_label(post.game_tag_name),
            'created_label': _member_home_time_label(post.created_at),
            'author_name': author.display_name or author.username,
            'author_username': author.username,
            'author_avatar': author.avatar_url or '',
            'is_own': post.author_id == user_id,
        } for post, author in feed_rows]

    return feed_updates


def _build_member_return_state(web_user, member_home):
    """Build privacy-aware history, community activity, and schedule context."""
    state = {
        'completed_journey': None,
        'recent_posts': [],
        'community_updates': [],
        'registered_sessions': [],
        'recommended_sessions': [],
    }
    if not web_user:
        return state

    from .models import (
        WebCommunityEvent,
        WebCommunityEventRSVP,
        WebCommunityPost,
        WebPost,
        WebUser,
        WebUserBlock,
        WebUserGame,
    )

    user_id = web_user.id
    now = int(time.time())
    interest_names = {
        str(game.get('name') or '').strip().casefold()
        for game in member_home.get('recent_games', [])
        if str(game.get('name') or '').strip()
    }
    for value in (
        member_home.get('focus_game'),
        member_home.get('play_together_game'),
    ):
        if str(value or '').strip():
            interest_names.add(str(value).strip().casefold())

    try:
        favorite_games = json.loads(
            getattr(web_user, 'favorite_games', None) or '[]'
        )
    except (TypeError, ValueError):
        favorite_games = []
    for game in favorite_games if isinstance(favorite_games, list) else []:
        name = game.get('name') if isinstance(game, dict) else game
        if str(name or '').strip():
            interest_names.add(str(name).strip().casefold())

    try:
        with get_db_session() as db:
            library_interests = db.query(WebUserGame.name).filter(
                WebUserGame.web_user_id == user_id,
                or_(
                    WebUserGame.is_favorite == True,
                    WebUserGame.status == 'play_together',
                ),
            ).all()
            interest_names.update(
                str(row[0]).strip().casefold()
                for row in library_interests if str(row[0] or '').strip()
            )

            has_journeys = db.execute(text("""
                SELECT COUNT(*)
                FROM information_schema.TABLES
                WHERE TABLE_SCHEMA = DATABASE()
                  AND TABLE_NAME = 'sl_collection_sessions'
            """)).scalar()
            if has_journeys:
                completed = db.execute(text("""
                    SELECT session_token, build_name, game_mode, death_count,
                           game, ended_at
                    FROM sl_collection_sessions
                    WHERE user_id=:uid AND ended_at IS NOT NULL
                      AND COALESCE(is_archived, 0) != 2
                    ORDER BY ended_at DESC, id DESC
                    LIMIT 1
                """), {'uid': user_id}).fetchone()
                if completed:
                    from .game_artwork import igdb_preferred_portrait_url
                    from .soulslike_games import journey_game_label
                    game_label = journey_game_label(completed[4], completed[2])
                    state['completed_journey'] = {
                        'token': completed[0],
                        'name': completed[1] or 'Completed Journey',
                        'game_label': game_label,
                        'deaths': int(completed[3] or 0),
                        'completed_at': completed[5],
                        'completed_label': _member_home_time_label(completed[5]),
                        'cover_url': igdb_preferred_portrait_url(game_label),
                    }

            community_ids = {
                row[0] for row in db.query(
                    WebCommunityMember.community_id,
                ).filter(WebCommunityMember.user_id == user_id).all()
            }
            blocked_ids = set()
            for block in db.query(WebUserBlock).filter(or_(
                WebUserBlock.blocker_id == user_id,
                WebUserBlock.blocked_id == user_id,
            )).all():
                blocked_ids.add(
                    block.blocker_id
                    if block.blocked_id == user_id else block.blocked_id
                )

            post_scope = [WebPost.author_id == user_id]
            if community_ids:
                community_member_query = db.query(
                    WebCommunityMember.user_id,
                ).filter(
                    WebCommunityMember.community_id.in_(community_ids),
                )
                post_scope.append(
                    WebPost.author_id.in_(community_member_query)
                )
            if interest_names:
                post_scope.append(
                    func.lower(WebPost.game_tag_name).in_(interest_names)
                )
            post_query = db.query(WebPost, WebUser).join(
                WebUser, WebUser.id == WebPost.author_id,
            ).filter(
                WebPost.is_deleted == False,
                WebPost.is_hidden == False,
                WebPost.post_type != 'member_joined',
                or_(*post_scope),
                or_(
                    WebPost.author_id == user_id,
                    and_(
                        WebUser.is_banned == False,
                        WebUser.is_disabled == False,
                        WebUser.is_hidden == False,
                        WebUser.email_verified == True,
                        WebUser.allow_discovery == True,
                    ),
                ),
            )
            if blocked_ids:
                post_query = post_query.filter(
                    ~WebPost.author_id.in_(blocked_ids)
                )
            relevant_post_rows = post_query.order_by(
                WebPost.created_at.desc(),
            ).limit(24).all()

            relevant_other_authors = {
                post.author_id for post, _author in relevant_post_rows
                if post.author_id != user_id
            }
            discovery_post_rows = []
            if len(relevant_other_authors) < 3:
                ranked_discovery_posts = db.query(
                    WebPost.id.label('post_id'),
                    func.row_number().over(
                        partition_by=WebPost.author_id,
                        order_by=(
                            WebPost.created_at.desc(),
                            WebPost.id.desc(),
                        ),
                    ).label('author_rank'),
                ).join(
                    WebUser, WebUser.id == WebPost.author_id,
                ).filter(
                    WebPost.author_id != user_id,
                    WebPost.is_deleted == False,
                    WebPost.is_hidden == False,
                    WebPost.post_type != 'member_joined',
                    WebUser.is_banned == False,
                    WebUser.is_disabled == False,
                    WebUser.is_hidden == False,
                    WebUser.email_verified == True,
                    WebUser.allow_discovery == True,
                )
                if blocked_ids:
                    ranked_discovery_posts = ranked_discovery_posts.filter(
                        ~WebPost.author_id.in_(blocked_ids)
                    )
                ranked_discovery_posts = ranked_discovery_posts.subquery()
                discovery_post_rows = db.query(
                    WebPost, WebUser,
                ).join(
                    WebUser, WebUser.id == WebPost.author_id,
                ).join(
                    ranked_discovery_posts,
                    ranked_discovery_posts.c.post_id == WebPost.id,
                ).filter(
                    ranked_discovery_posts.c.author_rank <= 4,
                ).order_by(
                    WebPost.created_at.desc(),
                ).limit(48).all()

            post_rows = _select_diverse_member_posts(
                relevant_post_rows,
                discovery_post_rows,
                user_id,
                limit=12,
            )
            feed_updates = [{
                '_update_key': f'feed:{post.id}',
                '_author_id': post.author_id,
                'public_id': post.public_id,
                'url': f'/post/{post.public_id}/' if post.public_id else '/feed/',
                'content': post.content or '',
                'game_name': public_game_label(post.game_tag_name),
                'created_label': _member_home_time_label(post.created_at),
                'author_name': author.display_name or author.username,
                'author_username': author.username,
                'author_avatar': author.avatar_url or '',
                'is_own': post.author_id == user_id,
            } for post, author in post_rows]

            if community_ids:
                ranked_community_posts = db.query(
                    WebCommunityPost.id.label('post_id'),
                    func.row_number().over(
                        partition_by=WebCommunityPost.author_id,
                        order_by=(
                            WebCommunityPost.created_at.desc(),
                            WebCommunityPost.id.desc(),
                        ),
                    ).label('author_rank'),
                ).join(
                    WebCommunity,
                    WebCommunity.id == WebCommunityPost.community_id,
                ).join(
                    WebUser,
                    WebUser.id == WebCommunityPost.author_id,
                ).filter(
                    WebCommunityPost.community_id.in_(community_ids),
                    WebCommunityPost.is_deleted == False,
                    WebCommunityPost.parent_id.is_(None),
                    WebCommunity.is_active == True,
                    WebCommunity.is_banned == False,
                    WebUser.is_banned == False,
                    WebUser.is_disabled == False,
                )
                if blocked_ids:
                    ranked_community_posts = ranked_community_posts.filter(
                        ~WebCommunityPost.author_id.in_(blocked_ids)
                    )
                ranked_community_posts = ranked_community_posts.subquery()
                community_post_rows = db.query(
                    WebCommunityPost, WebCommunity, WebUser,
                ).join(
                    WebCommunity,
                    WebCommunity.id == WebCommunityPost.community_id,
                ).join(
                    WebUser,
                    WebUser.id == WebCommunityPost.author_id,
                ).join(
                    ranked_community_posts,
                    ranked_community_posts.c.post_id == WebCommunityPost.id,
                ).filter(
                    ranked_community_posts.c.author_rank <= 4,
                ).order_by(
                    WebCommunityPost.created_at.desc(),
                ).limit(24).all()
                state['community_updates'] = [{
                    'content': post.content or '',
                    'game_name': public_game_label(post.game_tag_name),
                    'created_label': _member_home_time_label(post.created_at),
                    'author_name': author.display_name or author.username,
                    'community_name': community.name,
                    'community_icon': community.icon_url or '',
                    'url': f'/communities/{_community_slug(community.name)}/#wall',
                } for post, community, author in community_post_rows[:4]]
            state['recent_posts'] = _rotate_player_updates(
                feed_updates, user_id, limit=4,
            )

            registered_group_rows = db.query(WebLFGGroup).outerjoin(
                WebLFGMember,
                WebLFGMember.group_id == WebLFGGroup.id,
            ).filter(
                WebLFGGroup.scheduled_time.isnot(None),
                WebLFGGroup.scheduled_time >= now,
                WebLFGGroup.status.in_(['open', 'full']),
                or_(
                    WebLFGGroup.creator_id == user_id,
                    and_(
                        WebLFGMember.user_id == user_id,
                        WebLFGMember.status.in_(['joined', 'confirmed']),
                    ),
                ),
            ).order_by(WebLFGGroup.scheduled_time.asc()).limit(4).all()
            registered_group_ids = {group.id for group in registered_group_rows}

            registered_event_rows = db.query(
                WebCommunityEvent, WebCommunity, WebCommunityEventRSVP,
            ).join(
                WebCommunity,
                WebCommunity.id == WebCommunityEvent.community_id,
            ).join(
                WebCommunityEventRSVP,
                WebCommunityEventRSVP.event_id == WebCommunityEvent.id,
            ).filter(
                WebCommunityEventRSVP.user_id == user_id,
                WebCommunityEventRSVP.status.in_(['going', 'maybe']),
                WebCommunityEvent.starts_at >= now,
                WebCommunityEvent.is_cancelled == False,
                WebCommunity.is_active == True,
                WebCommunity.is_banned == False,
            ).order_by(WebCommunityEvent.starts_at.asc()).limit(4).all()
            registered_event_ids = {
                event.id for event, _community, _rsvp in registered_event_rows
            }

            registered = [{
                'kind': 'group',
                'title': group.title,
                'game_name': group.game_name or '',
                'starts_at': group.scheduled_time,
                'starts_label': _member_home_time_label(group.scheduled_time),
                'url': f'/lfg/{group.share_token}/' if group.share_token else '/lfg/calendar/',
                'context': 'You are signed up',
            } for group in registered_group_rows]
            registered.extend({
                'kind': 'community',
                'title': event.title,
                'game_name': event.game_tag_name or community.name,
                'starts_at': event.starts_at,
                'starts_label': _member_home_time_label(event.starts_at),
                'url': f'/communities/{_community_slug(community.name)}/#events',
                'context': 'Going' if rsvp.status == 'going' else 'Maybe',
            } for event, community, rsvp in registered_event_rows)
            state['registered_sessions'] = sorted(
                registered, key=lambda item: item['starts_at'],
            )[:4]

            if interest_names:
                recommended_group_rows = db.query(WebLFGGroup).filter(
                    WebLFGGroup.scheduled_time.isnot(None),
                    WebLFGGroup.scheduled_time >= now,
                    WebLFGGroup.status == 'open',
                    WebLFGGroup.allow_network_discovery == True,
                    func.lower(WebLFGGroup.game_name).in_(interest_names),
                )
                if registered_group_ids:
                    recommended_group_rows = recommended_group_rows.filter(
                        ~WebLFGGroup.id.in_(registered_group_ids)
                    )
                recommended_group_rows = recommended_group_rows.order_by(
                    WebLFGGroup.scheduled_time.asc(),
                ).limit(4).all()

                recommended_event_rows = db.query(
                    WebCommunityEvent, WebCommunity,
                ).join(
                    WebCommunity,
                    WebCommunity.id == WebCommunityEvent.community_id,
                ).filter(
                    WebCommunityEvent.starts_at >= now,
                    WebCommunityEvent.is_cancelled == False,
                    func.lower(WebCommunityEvent.game_tag_name).in_(interest_names),
                    WebCommunity.is_active == True,
                    WebCommunity.is_banned == False,
                    WebCommunity.allow_discovery == True,
                )
                if registered_event_ids:
                    recommended_event_rows = recommended_event_rows.filter(
                        ~WebCommunityEvent.id.in_(registered_event_ids)
                    )
                recommended_event_rows = recommended_event_rows.order_by(
                    WebCommunityEvent.starts_at.asc(),
                ).limit(4).all()

                recommended = [{
                    'kind': 'group',
                    'title': group.title,
                    'game_name': group.game_name or '',
                    'starts_at': group.scheduled_time,
                    'starts_label': _member_home_time_label(group.scheduled_time),
                    'url': f'/lfg/{group.share_token}/' if group.share_token else '/lfg/calendar/',
                    'context': 'Based on your games',
                } for group in recommended_group_rows]
                recommended.extend({
                    'kind': 'community',
                    'title': event.title,
                    'game_name': event.game_tag_name or community.name,
                    'starts_at': event.starts_at,
                    'starts_label': _member_home_time_label(event.starts_at),
                    'url': f'/communities/{_community_slug(community.name)}/#events',
                    'context': 'Based on your games',
                } for event, community in recommended_event_rows)
                state['recommended_sessions'] = sorted(
                    recommended, key=lambda item: item['starts_at'],
                )[:4]
    except Exception as exc:
        logger.warning(
            'My QuestLog return context unavailable for user %s: %s',
            user_id,
            exc,
        )
    return state


def _render_member_home(request):
    """Render the focused authenticated My QuestLog command center."""
    member_home = _build_member_home_state(request.web_user)
    user_id = request.web_user.id
    people_cache_key = f'questlog:member-home:people:v1:{user_id}'
    member_people = cache.get(people_cache_key)
    if member_people is None:
        member_people = _build_member_people_state(request.web_user)
        cache.set(people_cache_key, member_people, 30)
    play_together = _build_member_play_together_state(
        request.web_user, member_home,
    )
    return_cache_key = f'questlog:member-home:return:v4:{user_id}'
    cached_return_state = cache.get(return_cache_key)
    if cached_return_state is None:
        cached_return_state = _build_member_return_state(
            request.web_user, member_home,
        )
        cache.set(return_cache_key, cached_return_state, 30)
    return_state = deepcopy(cached_return_state)
    feed_update_candidates = _build_all_player_update_candidates(
        request.web_user,
    )
    return_state['recent_posts'] = _rotate_player_updates(
        feed_update_candidates, user_id, limit=4,
    )
    return render(request, 'questlog_web/my_questlog.html', {
        'web_user': request.web_user,
        'active_page': 'my_questlog',
        'member_home': member_home,
        'member_people': member_people,
        'play_together': play_together,
        'return_state': return_state,
    })


@add_web_user_context
def my_questlog(request):
    """Show a generic QuestLog map to guests and a personal home to members."""
    if request.web_user:
        return _render_member_home(request)
    return render(request, 'questlog_web/my_questlog_guest.html', {
        'web_user': None,
        'active_page': 'my_questlog',
    })


@require_http_methods(['GET'])
def api_discover_steam_widgets(request):
    """Returns Steam Most Played + Community Picks from cache. Never blocks on Steam API calls."""
    from collections import Counter as _Counter
    from django.core.cache import cache as _cache
    from .helpers import get_steam_cover_url as _steam_cover_url
    import random as _rng

    _POOL_CACHE_KEY = 'discover_steam_pool_v2'
    _pool = _cache.get(_POOL_CACHE_KEY)
    if not _pool:
        return JsonResponse({'top_owned_games': [], 'community_picks': []})

    try:
        owned_counts = _Counter(_pool['owned_counts'])
        hours_totals = _Counter(_pool['hours_totals'])
        game_names = _pool['game_names']
        picks_owned = _Counter(_pool['picks_owned'])
        picks_names = _pool['picks_names']
        adult_ids = set(_pool['adult_ids'])
        mp_ids = set(_pool['mp_ids'])

        top_owned_games = []
        community_picks = []

        if owned_counts:
            top_aids = [aid for aid, _ in hours_totals.most_common(5) if game_names.get(aid)]
            top_owned_games = [
                {
                    'app_id': aid,
                    'name': game_names[aid],
                    'count': owned_counts[aid],
                    'hours': round(hours_totals[aid] / 60, 1),
                    'cover_url': _steam_cover_url(aid),
                    'steam_url': f'https://store.steampowered.com/app/{aid}/',
                    'is_mp': aid in mp_ids,
                }
                for aid in top_aids
            ]
            exclude = set(top_aids)
            pool = [aid for aid in picks_owned
                    if aid not in exclude and aid not in adult_ids and picks_names.get(aid)]
            _rng.shuffle(pool)
            community_picks = [
                {
                    'app_id': aid,
                    'name': picks_names[aid],
                    'owners': picks_owned[aid],
                    'cover_url': _steam_cover_url(aid),
                    'steam_url': f'https://store.steampowered.com/app/{aid}/',
                    'is_mp': aid in mp_ids,
                }
                for aid in pool[:5]
                if picks_names.get(aid)
            ]

        return JsonResponse({'top_owned_games': top_owned_games, 'community_picks': community_picks})
    except Exception as e:
        logger.error('api_discover_steam_widgets error: %s', e)
        return JsonResponse({'top_owned_games': [], 'community_picks': []})


# =============================================================================
# LFG VIEWS
# =============================================================================

@add_web_user_context
def lfg_browse(request):
    """Browse LFG groups."""
    play_together_games = []
    member_community_ids = []
    if request.web_user:
        from .models import WebUserGame
        with get_db_session() as db:
            game_rows = db.query(WebUserGame.name).filter(
                WebUserGame.web_user_id == request.web_user.id,
                WebUserGame.status.in_(['favorite', 'play_together']),
            ).order_by(WebUserGame.updated_at.desc()).limit(30).all()
            play_together_games = [row[0] for row in game_rows if row[0]]
            current_game = getattr(request.web_user, 'current_game', '')
            if current_game:
                play_together_games.insert(0, current_game)
            play_together_games = list(dict.fromkeys(play_together_games))
            member_community_ids = [
                row[0] for row in db.query(WebCommunityMember.community_id).filter_by(
                    user_id=request.web_user.id,
                ).all()
            ]
    context = {
        'web_user': request.web_user,
        'active_page': 'lfg_browse',
        'play_together_games': play_together_games,
        'member_community_ids': member_community_ids,
    }
    return render(request, 'questlog_web/lfg_browse.html', context)


@add_web_user_context
def lfg_calendar(request):
    """Public LFG calendar - shows published events from all Fluxer guilds."""
    now_ts = int(time.time())
    cutoff = now_ts - 86400  # include events from yesterday onwards

    with get_db_session() as db:
        # Guilds with publish_to_network enabled
        published_guild_ids = [
            r[0] for r in db.query(WebFluxerLfgConfig.guild_id)
            .filter(WebFluxerLfgConfig.publish_to_network == 1).all()
        ]

        # Events: published to network
        # Include if: explicit publish_override=1, OR guild default is on and group hasn't opted out (NULL)
        groups = db.query(WebFluxerLfgGroup).filter(
            WebFluxerLfgGroup.scheduled_time.isnot(None),
            WebFluxerLfgGroup.scheduled_time >= cutoff,
            WebFluxerLfgGroup.status.in_(['open', 'full']),
            or_(
                WebFluxerLfgGroup.publish_override == 1,
                and_(
                    WebFluxerLfgGroup.guild_id.in_(published_guild_ids) if published_guild_ids else False,
                    WebFluxerLfgGroup.publish_override.is_(None),
                ),
            ),
        ).order_by(WebFluxerLfgGroup.scheduled_time).limit(365).all()

        guild_ids = list({g.guild_id for g in groups})
        guild_name_map = {}
        if guild_ids:
            settings_rows = db.query(
                WebFluxerGuildSettings.guild_id,
                WebFluxerGuildSettings.guild_name,
            ).filter(WebFluxerGuildSettings.guild_id.in_(guild_ids)).all()
            guild_name_map = {r[0]: r[1] or 'Unknown Server' for r in settings_rows}

        lfg_events = [
            {
                'id': g.id,
                'title': g.title or g.game_name,
                'game_name': g.game_name or '',
                'ts': g.scheduled_time,
                'status': g.status,
                'current_size': g.current_size,
                'max_size': g.max_size,
                'recurrence': g.recurrence or 'none',
                'guild_id': g.guild_id,
                'guild_name': guild_name_map.get(g.guild_id, 'Unknown Server'),
                'description': g.description or '',
                'type': 'lfg',
            }
            for g in groups
        ]

        # Community Game Nights - public communities with upcoming events
        from .models import WebCommunityEvent
        game_nights = db.query(WebCommunityEvent).filter(
            WebCommunityEvent.is_cancelled == False,
            WebCommunityEvent.starts_at >= cutoff,
        ).order_by(WebCommunityEvent.starts_at).limit(200).all()

        community_ids = list({e.community_id for e in game_nights})
        community_map = {}
        if community_ids:
            from .models import WebCommunity
            communities = db.query(WebCommunity).filter(
                WebCommunity.id.in_(community_ids),
                WebCommunity.is_active == True,
                WebCommunity.is_banned == False,
                WebCommunity.allow_discovery == True,
            ).all()
            community_map = {c.id: c for c in communities}

        # Fetch user's RSVPs for all game nights (if logged in)
        user_id = request.web_user.id if request.web_user else None
        gn_rsvp_map = {}
        if user_id and game_nights:
            from .models import WebCommunityEventRSVP
            gn_ids = [e.id for e in game_nights if e.community_id in community_map]
            if gn_ids:
                rsvp_rows = db.query(WebCommunityEventRSVP).filter(
                    WebCommunityEventRSVP.user_id == user_id,
                    WebCommunityEventRSVP.event_id.in_(gn_ids),
                ).all()
                gn_rsvp_map = {r.event_id: r.status for r in rsvp_rows}

        game_night_events = [
            {
                'id': 'gn-' + str(e.id),
                'title': e.title,
                'game_name': e.game_tag_name or '',
                'ts': e.starts_at,
                'status': 'open',
                'current_size': e.rsvp_going,
                'max_size': e.max_attendees or 0,
                'recurrence': e.recurrence or 'none',
                'guild_id': None,
                'guild_name': community_map[e.community_id].name if e.community_id in community_map else '',
                'community_name': community_map[e.community_id].name if e.community_id in community_map else '',
                'community_id': e.community_id,
                'community_slug': _community_slug(community_map[e.community_id].name) if e.community_id in community_map else '',
                'description': e.description or '',
                'activity_type': e.activity_type or 'game_night',
                'activity_label': _community_activity_label(e.activity_type),
                'location': e.location or '',
                'type': 'game_night',
                'rsvp_going': e.rsvp_going,
                'duration_mins': e.duration_mins,
                'rsvp_maybe': e.rsvp_maybe,
                'my_rsvp': gn_rsvp_map.get(e.id),
                'discord_sync_status': e.discord_sync_status or '',
            }
            for e in game_nights
            if e.community_id in community_map
        ]

        # Web-native groups in the public Network schedule. A signed-in member
        # must also see scheduled groups they created or joined even when the
        # creator deliberately kept them out of wider Network discovery.
        member_group_ids = []
        if user_id:
            member_group_ids = [
                row[0] for row in db.query(WebLFGMember.group_id).filter(
                    WebLFGMember.user_id == user_id,
                    WebLFGMember.status == 'joined',
                ).all()
            ]
        visibility_filters = [WebLFGGroup.allow_network_discovery == True]
        if user_id:
            visibility_filters.extend([
                WebLFGGroup.creator_id == user_id,
                WebLFGGroup.id.in_(member_group_ids) if member_group_ids else False,
            ])
        web_lfg_groups = db.query(WebLFGGroup).filter(
            WebLFGGroup.scheduled_time.isnot(None),
            WebLFGGroup.scheduled_time >= cutoff,
            WebLFGGroup.status.in_(['open', 'full']),
            or_(*visibility_filters),
        ).order_by(WebLFGGroup.scheduled_time).limit(200).all()

        web_lfg_events = [
            {
                'id': g.id,
                'share_token': g.share_token or '',
                'share_url': f'/lfg/{g.share_token}/' if g.share_token else f'/lfg/{g.id}/',
                'title': g.title,
                'game_name': g.game_name or '',
                'ts': g.scheduled_time,
                'status': g.status,
                'current_size': g.current_size,
                'max_size': g.group_size,
                'recurrence': 'none',
                'guild_id': None,
                'guild_name': g.origin_guild_name or '',
                'description': g.description or '',
                'type': 'lfg',
                'source': 'web',
                'creator_id': g.creator_id,
            }
            for g in web_lfg_groups
        ]

        events = lfg_events + web_lfg_events + game_night_events

    context = {
        'web_user': request.web_user,
        'active_page': 'lfg_calendar',
        'events_json': json.dumps(events),
    }
    return render(request, 'questlog_web/lfg_calendar.html', context)


def _community_slug(name):
    return re.sub(r'[^a-z0-9]+', '-', name.lower()).strip('-')


def _community_activity_label(activity_type):
    return {
        'game_night': 'Game Night',
        'movie_night': 'Movie Night',
        'watch_party': 'Watch Party',
        'raid': 'Raid / Tournament',
        'community_meetup': 'Community Meetup',
        'workshop': 'Workshop / Help Session',
        'other': 'Community Event',
    }.get(activity_type or 'game_night', 'Community Event')


@web_verified_required
@add_web_user_context
def lfg_create(request):
    """Create LFG group."""
    import json as _json
    from .models import WebUserGame
    profile_games = []
    lfg_communities = []
    selected_lfg_community = None
    journey_prefill = None
    requested_community_id = safe_int(request.GET.get('community_id'), None)
    requested_journey = request.GET.get('journey', '').strip()[:100]
    play_together_request_token = request.GET.get('play_together_request', '').strip()[:48]
    if request.web_user:
        with get_db_session() as db:
            if requested_journey:
                journey_row = db.execute(text("""
                    SELECT session_token, game, game_mode
                    FROM sl_collection_sessions
                    WHERE session_token=:token AND user_id=:user_id
                    LIMIT 1
                """), {
                    'token': requested_journey,
                    'user_id': request.web_user.id,
                }).fetchone()
                if journey_row:
                    from .journey_state import SOURCE_SOULSLIKE, load_journey_state
                    from .soulslike_games import journey_game_label
                    journey_state = load_journey_state(
                        db,
                        source_type=SOURCE_SOULSLIKE,
                        source_id=journey_row[0],
                        owner_user_id=request.web_user.id,
                        is_owner=True,
                    )
                    journey_prefill = {
                        'token': journey_row[0],
                        'game_name': journey_game_label(
                            journey_row[1], journey_row[2],
                        ),
                        'current_objective': (
                            journey_state.get('current_goal') or ''
                        ),
                    }
            lib_games = (
                db.query(WebUserGame)
                .filter(
                    WebUserGame.web_user_id == request.web_user.id,
                    WebUserGame.status == 'play_together',
                )
                .order_by(WebUserGame.updated_at.desc())
                .limit(10)
                .all()
            )
            for g in lib_games:
                profile_games.append({
                    'name': g.name,
                    'igdb_id': g.igdb_id,
                    'cover_url': g.cover_url or '',
                    'status': g.status,
                })

            member_ids = {
                row[0] for row in db.query(WebCommunityMember.community_id).filter_by(
                    user_id=request.web_user.id,
                ).all()
            }
            available_rows = db.query(WebCommunity).filter(
                WebCommunity.is_active == True,
                WebCommunity.is_banned == False,
            ).order_by(WebCommunity.name.asc()).all()
            eligible_rows = [
                community for community in available_rows
                if community.owner_id == request.web_user.id
                or community.id in member_ids
            ]
            for community in dedupe_community_rows(eligible_rows):
                platform = community.platform.value if hasattr(community.platform, 'value') else str(community.platform)
                lfg_communities.append({
                    'id': community.id,
                    'name': community.name,
                    'platform': platform,
                    'selected': bool(
                        requested_community_id
                        and requested_community_id in (
                            community.id,
                            *[
                                row.id for row in available_rows
                                if community.community_group_id
                                and row.community_group_id == community.community_group_id
                            ],
                        )
                    ),
                })
            selected_lfg_community = next((
                community for community in lfg_communities
                if community['selected']
            ), None)
    context = {
        'web_user': request.web_user,
        'active_page': 'lfg_create',
        'profile_games_json': _json.dumps(profile_games),
        'profile_games': profile_games,
        'prefill_game': (
            journey_prefill['game_name'] if journey_prefill
            else request.GET.get('game', '').strip()[:200]
        ),
        'journey_prefill': journey_prefill,
        'lfg_communities': lfg_communities,
        'lfg_communities_json': _json.dumps(lfg_communities),
        'selected_lfg_community': selected_lfg_community,
        'play_together_request_token': play_together_request_token,
    }
    return render(request, 'questlog_web/lfg_create.html', context)


@web_login_required
@add_web_user_context
def lfg_my_groups(request):
    """View user's LFG groups."""
    context = {
        'web_user': request.web_user,
        'active_page': 'lfg_my_groups',
    }
    return render(request, 'questlog_web/lfg_my_groups.html', context)


@add_web_user_context
def lfg_group_detail(request, group_id):
    """Legacy integer-ID URL - redirect to token URL if group has one."""
    with get_db_session() as db:
        group = db.query(WebLFGGroup).filter_by(id=group_id).first()
        if not group:
            return redirect('questlog_web_lfg_browse')
        if group.share_token:
            return redirect('questlog_web_lfg_detail_token', share_token=group.share_token)
        # No token yet (pre-migration row) - render directly with integer ID
        context = {
            'web_user': request.web_user,
            'active_page': 'lfg_browse',
            'group_id': group_id,
        }
        return render(request, 'questlog_web/lfg_detail.html', context)


@add_web_user_context
def lfg_group_detail_token(request, share_token):
    """View LFG group details via non-guessable share token."""
    with get_db_session() as db:
        group = db.query(WebLFGGroup).filter_by(share_token=share_token).first()
        if not group:
            return redirect('questlog_web_lfg_browse')
        context = {
            'web_user': request.web_user,
            'active_page': 'lfg_browse',
            'group_id': group.id,
        }
        return render(request, 'questlog_web/lfg_detail.html', context)


@web_verified_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='10/h', block=True)
def lfg_join(request, group_id):
    """Join an LFG group with class/spec/role selections."""
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    try:
        with get_db_session() as db:
            result = join_canonical_lfg(db, request.web_user, group_id, data)
            group = result.group

            # Capture for post-commit notifications and delivery refreshes.
            web_group_id = group.id
            web_group_token = group.share_token or str(group.id)
            web_group_title = group.title
            group_creator_id = group.creator_id
            joiner_name = request.web_user.display_name or request.web_user.username

            db.commit()
    except LFGError as error:
        return JsonResponse({'error': error.message, 'code': error.code}, status=error.status)

    # Site notification to group creator
    try:
        with get_db_session() as db:
            create_notification(
                db, group_creator_id, request.web_user.id,
                'lfg_join',
                target_type='lfg_group', target_id=web_group_id,
                message=f"{joiner_name} joined your LFG group: {web_group_title}",
            )
            db.commit()
    except Exception as e:
        logger.warning(f"[LFG] Failed to create site join notification for group {web_group_id}: {e}")

    # Edit the pinned embed to show updated roster; unpin if group is now full
    try:
        is_now_full = result.became_full
        pin_state = 'unpin' if is_now_full else None
        _queue_lfg_embed_edit(web_group_id, 'web', pin_state=pin_state)
    except Exception as e:
        logger.warning(f"[LFG] Failed to queue embed edit for group {web_group_id}: {e}")

    # Award legacy to group creator when group fills
    if is_now_full and group_creator_id:
        try:
            from .helpers import award_legacy
            award_legacy(group_creator_id, 'lfg_group_filled', source='web', ref_id=f"lfg_fill_{web_group_id}")
        except Exception as e:
            logger.warning(f"[LFG] Failed to award legacy for fill on group {web_group_id}: {e}")

    # Helper: build detail string from selections
    def _join_detail(role, sel):
        parts = []
        if role:
            parts.append(role.title())
        for key, val in sel.items():
            if key.lower() in ('activity', 'role', 'player_role'):
                continue
            v = val[0] if isinstance(val, list) and val else val
            if v:
                parts.append(str(v))
        return ', '.join(parts) if parts else 'No class selected'

    lfg_url = f"https://questlog.casual-heroes.com/lfg/{web_group_token}/"

    return JsonResponse({'success': True})


@web_verified_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='20/h', method='POST', block=True)
def lfg_leave(request, group_id):
    """Leave an LFG group."""
    try:
        with get_db_session() as db:
            result = leave_canonical_lfg(db, request.web_user, group_id)
            reopened = result.reopened
            db.commit()
    except LFGError as error:
        return JsonResponse({'error': error.message, 'code': error.code}, status=error.status)

    # Edit the pinned embed to reflect updated roster; re-pin if group reopened
    try:
        pin_state = 'pin' if reopened else None
        _queue_lfg_embed_edit(group_id, 'web', pin_state=pin_state)
    except Exception as e:
        logger.warning(f"[LFG] Failed to queue embed edit after leave for group {group_id}: {e}")

    return JsonResponse({'success': True})


@web_verified_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='30/h', method='POST', block=True)
def lfg_update_member(request, group_id):
    """Update own class/spec/role in a group after joining."""
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    try:
        with get_db_session() as db:
            update_canonical_lfg_member(db, request.web_user, group_id, data)
            db.commit()
    except LFGError as error:
        return JsonResponse({'error': error.message, 'code': error.code}, status=error.status)

    _queue_lfg_embed_edit(group_id, 'web')
    return JsonResponse({'success': True})


@web_verified_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='20/h', method='POST', block=True)
def lfg_edit(request, group_id):
    """Edit a group - creator only."""
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    try:
        with get_db_session() as db:
            update_canonical_lfg(db, request.web_user, group_id, data)
            db.commit()
    except LFGError as error:
        return JsonResponse({'error': error.message, 'code': error.code}, status=error.status)

    _queue_lfg_embed_edit(group_id, 'web')
    return JsonResponse({'success': True})


@web_verified_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='10/h', method='POST', block=True)
def lfg_delete(request, group_id):
    """Cancel an active group, or permanently delete an already-cancelled group."""
    with get_db_session() as db:
        group = db.query(WebLFGGroup).filter_by(id=group_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)
        is_site_admin = bool(getattr(request.web_user, 'is_admin', False) or getattr(request.web_user, 'is_mod', False))
        if group.creator_id != request.web_user.id and not is_site_admin:
            return JsonResponse({'error': 'Only the group creator can delete it'}, status=403)

        permanently_deletable = group.status in {'cancelled', 'archived'}
        if permanently_deletable:
            # Archived/cancelled groups may be permanently removed by their owner.
            hide_group_activity_posts(db, group_id)
            db.query(WebLFGMember).filter_by(group_id=group_id).delete()
            db.delete(group)
            db.commit()
            return JsonResponse({'success': True, 'deleted': True})

        try:
            transition_canonical_lfg(db, request.web_user, group_id, 'cancelled')
            db.commit()
        except LFGError as error:
            return JsonResponse({'error': error.message, 'code': error.code}, status=error.status)

    _queue_lfg_embed_edit(
        group_id,
        'web',
        pin_state='unpin',
        action='delete',
    )

    return JsonResponse({'success': True, 'deleted': False})


@web_verified_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='20/h', method='POST', block=True)
def lfg_kick(request, group_id, user_id):
    """Kick a member - creator or co-leader only."""
    try:
        with get_db_session() as db:
            result = remove_canonical_lfg_member(
                db, request.web_user, group_id, user_id
            )
            db.commit()
    except LFGError as error:
        return JsonResponse({'error': error.message, 'code': error.code}, status=error.status)

    _queue_lfg_embed_edit(group_id, 'web', pin_state='pin' if result.reopened else None)
    return JsonResponse({'success': True})


@web_verified_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='30/h', method='POST', block=True)
def lfg_set_co_leader(request, group_id):
    """Set co-leaders for a group - creator only."""
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    try:
        with get_db_session() as db:
            set_canonical_lfg_co_leaders(
                db,
                request.web_user,
                group_id,
                data.get('co_leader_ids') or [],
            )
            db.commit()
    except LFGError as error:
        return JsonResponse({'error': error.message, 'code': error.code}, status=error.status)

    _queue_lfg_embed_edit(group_id, 'web')
    return JsonResponse({'success': True})


# =============================================================================
# DISCOVERY VIEWS
# =============================================================================

@add_web_user_context
def network(request):
    """QuestLog Network page."""
    context = {
        'web_user': request.web_user,
        'active_page': 'network',
    }
    return render(request, 'questlog_web/network.html', context)


@add_web_user_context
def network_leaderboard(request):
    """Public QuestLog leaderboard using live community records."""
    page = safe_int(request.GET.get('page', 1), 1, 1, 500)
    per_page = 50
    offset = (page - 1) * per_page

    my_rank = None
    soulslike_spotlight = []
    survival_spotlight = []
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT wu.id, wu.username, wu.avatar_url, wu.web_xp, wu.web_level, wu.hero_points, "
            "       wr.title as rank_title, wu.is_live, wu.live_platform, wu.live_url, "
            "       wu.current_game, wu.current_game_appid, wu.show_playing_status, "
            "       wu.profile_avatar_border, wu.profile_avatar_glow, "
            "       wu.profile_avatar_border_width, wu.profile_avatar_glow_strength "
            "FROM web_users wu "
            "LEFT JOIN web_rank_titles wr ON wr.level = wu.web_level "
            "WHERE wu.is_banned = 0 AND wu.is_disabled = 0 AND wu.is_hidden = 0 "
            "AND wu.email_verified = 1 AND wu.web_xp > 0 "
            "AND wu.id NOT IN :excl "
            "ORDER BY wu.web_xp DESC, wu.web_level DESC, wu.created_at ASC "
            "LIMIT :limit OFFSET :offset"
        ), {'limit': per_page, 'offset': offset, 'excl': tuple(EXCLUDED_USER_IDS) or (0,)}).fetchall()

        total = db.execute(text(
            "SELECT COUNT(*) FROM web_users "
            "WHERE is_banned=0 AND is_disabled=0 AND is_hidden=0 AND email_verified=1 AND web_xp > 0 "
            "AND id NOT IN :excl"
        ), {'excl': tuple(EXCLUDED_USER_IDS) or (0,)}).scalar() or 0

        if request.web_user and getattr(request.web_user, 'id', None) not in EXCLUDED_USER_IDS:
            my_rank = db.execute(text(
                "SELECT COUNT(*) + 1 FROM web_users "
                "WHERE web_xp > :xp AND is_banned=0 AND is_disabled=0 AND email_verified=1 "
                "AND id NOT IN :excl"
            ), {'xp': request.web_user.web_xp or 0, 'excl': tuple(EXCLUDED_USER_IDS) or (0,)}).scalar()

        # Top 3 communities: one entry per owner (their highest-XP primary community).
        # fluxer_member_xp is owned by the Fluxer bot and is not part of the
        # website's SQLAlchemy metadata. Fresh isolated staging databases may
        # legitimately omit it. Keep the network leaderboard useful with the
        # website and Discord data instead of failing the entire page.
        has_fluxer_member_xp = bool(db.execute(text("""
            SELECT 1
            FROM information_schema.TABLES
            WHERE TABLE_SCHEMA=DATABASE()
              AND TABLE_NAME='fluxer_member_xp'
            LIMIT 1
        """)).fetchone())

        if has_fluxer_member_xp:
            community_rows = db.execute(text("""
            SELECT id, name, icon_url, platform, active_members,
                   total_xp, total_messages, total_media, total_voice_mins, total_reactions
            FROM (
                SELECT wc.id, wc.name, wc.icon_url, wc.platform, wc.owner_id,
                       COALESCE(fgs.member_count, dc.member_count, 0) AS active_members,
                       COALESCE(fx.total_xp, dc.total_xp, 0) AS total_xp,
                       COALESCE(fx.total_messages, dc.total_messages, 0) AS total_messages,
                       COALESCE(fx.total_media, dc.total_media, 0) AS total_media,
                       COALESCE(fx.total_voice_mins, dc.total_voice_mins, 0) AS total_voice_mins,
                       COALESCE(fx.total_reactions, dc.total_reactions, 0) AS total_reactions,
                       ROW_NUMBER() OVER (PARTITION BY wc.owner_id ORDER BY COALESCE(fx.total_xp, dc.total_xp, 0) DESC) AS rn
                FROM web_communities wc
                LEFT JOIN web_fluxer_guild_settings fgs
                       ON fgs.guild_id = wc.platform_id AND wc.platform = 'fluxer'
                LEFT JOIN (
                    SELECT guild_id,
                           SUM(xp) AS total_xp,
                           SUM(message_count) AS total_messages,
                           SUM(media_count) AS total_media,
                           SUM(voice_minutes) AS total_voice_mins,
                           SUM(reaction_count) AS total_reactions
                    FROM fluxer_member_xp
                    GROUP BY guild_id
                ) fx ON fx.guild_id = CAST(wc.platform_id AS UNSIGNED) AND wc.platform = 'fluxer'
                LEFT JOIN (
                    SELECT gm.guild_id,
                           COALESCE(g.member_count, COUNT(DISTINCT gm.user_id)) AS member_count,
                           SUM(gm.xp) AS total_xp,
                           SUM(gm.message_count) AS total_messages,
                           SUM(gm.media_count) AS total_media,
                           SUM(gm.voice_minutes) AS total_voice_mins,
                           SUM(gm.reaction_count) AS total_reactions
                    FROM guild_members gm
                    LEFT JOIN guilds g ON g.guild_id = gm.guild_id
                    GROUP BY gm.guild_id
                ) dc ON dc.guild_id = CAST(wc.platform_id AS UNSIGNED) AND wc.platform = 'discord'
                WHERE wc.network_status='approved' AND wc.is_active=1 AND wc.is_primary=1
                  AND COALESCE(fx.total_xp, dc.total_xp, 0) > 0
            ) ranked
            WHERE rn = 1
            ORDER BY total_xp DESC LIMIT 3
            """)).fetchall()
        else:
            community_rows = db.execute(text("""
                SELECT id, name, icon_url, platform, active_members,
                       total_xp, total_messages, total_media, total_voice_mins, total_reactions
                FROM (
                    SELECT wc.id, wc.name, wc.icon_url, wc.platform, wc.owner_id,
                           COALESCE(dc.member_count, 0) AS active_members,
                           COALESCE(dc.total_xp, 0) AS total_xp,
                           COALESCE(dc.total_messages, 0) AS total_messages,
                           COALESCE(dc.total_media, 0) AS total_media,
                           COALESCE(dc.total_voice_mins, 0) AS total_voice_mins,
                           COALESCE(dc.total_reactions, 0) AS total_reactions,
                           ROW_NUMBER() OVER (
                               PARTITION BY wc.owner_id
                               ORDER BY COALESCE(dc.total_xp, 0) DESC
                           ) AS rn
                    FROM web_communities wc
                    LEFT JOIN (
                        SELECT gm.guild_id,
                               COALESCE(g.member_count, COUNT(DISTINCT gm.user_id)) AS member_count,
                               SUM(gm.xp) AS total_xp,
                               SUM(gm.message_count) AS total_messages,
                               SUM(gm.media_count) AS total_media,
                               SUM(gm.voice_minutes) AS total_voice_mins,
                               SUM(gm.reaction_count) AS total_reactions
                        FROM guild_members gm
                        LEFT JOIN guilds g ON g.guild_id = gm.guild_id
                        GROUP BY gm.guild_id
                    ) dc
                      ON dc.guild_id = CAST(wc.platform_id AS UNSIGNED)
                     AND wc.platform = 'discord'
                    WHERE wc.network_status='approved'
                      AND wc.is_active=1
                      AND wc.is_primary=1
                      AND COALESCE(dc.total_xp, 0) > 0
                ) ranked
                WHERE rn = 1
                ORDER BY total_xp DESC
                LIMIT 3
            """)).fetchall()

        available_tables = {
            row[0]
            for row in db.execute(text("""
                SELECT TABLE_NAME
                FROM information_schema.TABLES
                WHERE TABLE_SCHEMA=DATABASE()
                  AND TABLE_NAME IN (
                      'sl_collection_sessions',
                      'sl_session_bosses',
                      'palworld_snapshots',
                      'palworld_player_snapshots'
                  )
            """)).fetchall()
        }

        if {'sl_collection_sessions', 'sl_session_bosses'} <= available_tables:
            souls_rows = db.execute(text("""
                SELECT username, bosses_defeated, is_live, game_mode
                FROM (
                    SELECT run_records.*,
                           ROW_NUMBER() OVER (
                               PARTITION BY user_id
                               ORDER BY bosses_defeated DESC,
                                        is_live DESC,
                                        session_id DESC
                           ) AS user_rank
                    FROM (
                        SELECT s.id AS session_id,
                               s.user_id,
                               wu.username,
                               COALESCE(s.game_mode, '') AS game_mode,
                               CASE
                                   WHEN s.ended_at IS NULL
                                    AND COALESCE(s.is_archived, 0) != 2
                                   THEN 1 ELSE 0
                               END AS is_live,
                               (
                                   SELECT COUNT(*)
                                   FROM sl_session_bosses sb
                                   WHERE sb.session_id = s.id
                                     AND sb.is_defeated = 1
                               ) AS bosses_defeated
                        FROM sl_collection_sessions s
                        JOIN web_users wu ON wu.id = s.user_id
                        WHERE s.is_public = 1
                          AND wu.is_banned = 0
                          AND wu.is_disabled = 0
                          AND wu.is_hidden = 0
                          AND (
                              COALESCE(s.is_archived, 0) != 2
                              OR s.leaderboard_submitted_at IS NOT NULL
                          )
                    ) run_records
                    WHERE bosses_defeated > 0
                ) ranked
                WHERE user_rank = 1
                ORDER BY bosses_defeated DESC, username ASC
                LIMIT 3
            """)).fetchall()
            soulslike_spotlight = [
                {
                    'username': row[0],
                    'value': int(row[1] or 0),
                    'is_live': bool(row[2]),
                    'game_mode': row[3] or '',
                }
                for row in souls_rows
            ]

        if {'palworld_snapshots', 'palworld_player_snapshots'} <= available_tables:
            latest_snapshot_id = db.execute(text("""
                SELECT id
                FROM palworld_snapshots
                WHERE parse_ok=1
                ORDER BY snapshot_date DESC, taken_at DESC
                LIMIT 1
            """)).scalar()
            if latest_snapshot_id:
                survival_rows = db.execute(text("""
                    SELECT player_name, total_captures
                    FROM palworld_player_snapshots
                    WHERE snapshot_id=:snapshot_id
                      AND total_captures IS NOT NULL
                    ORDER BY total_captures DESC, player_name ASC
                    LIMIT 3
                """), {'snapshot_id': latest_snapshot_id}).fetchall()
                survival_spotlight = [
                    {'username': row[0], 'value': int(row[1] or 0)}
                    for row in survival_rows
                ]

    entries = [
        {
            'rank': offset + i + 1,
            'user_id': r[0],
            'username': r[1],
            'avatar_url': r[2],
            'xp': r[3],
            'level': r[4],
            'hero_points': r[5],
            'rank_title': r[6] or '',
            'is_live': bool(r[7]),
            'live_platform': r[8] or '',
            'live_url': r[9] or '',
            'current_game': (r[10] if r[12] else None) or '',
            'current_game_appid': (r[11] if r[12] else 0) or 0,
            'avatar_identity': {
                'border': r[13], 'glow': r[14],
                'border_width': r[15], 'glow_strength': r[16],
            } if r[13] else None,
        }
        for i, r in enumerate(rows)
    ]

    top_communities = [
        {
            'id': r[0],
            'name': r[1],
            'icon_url': r[2] or '',
            'platform': r[3],
            'active_members': int(r[4] or 0),
            'total_xp': int(r[5] or 0),
            'total_messages': int(r[6] or 0),
            'total_media': int(r[7] or 0),
            'total_voice_hours': round((r[8] or 0) / 60, 1),
            'total_reactions': int(r[9] or 0),
        }
        for r in community_rows
    ]

    context = {
        'web_user': request.web_user,
        'active_page': 'leaderboard',
        'entries': entries,
        'page': page,
        'total': total,
        'has_next': (offset + per_page) < total,
        'has_prev': page > 1,
        'my_rank': my_rank,
        'top_communities': top_communities,
        'soulslike_spotlight': soulslike_spotlight,
        'survival_spotlight': survival_spotlight,
    }
    return render(request, 'questlog_web/leaderboard.html', context)


@add_web_user_context
def api_leaderboard_top(request):
    """Return top N players for sidebar widget. Public."""
    limit = min(safe_int(request.GET.get('limit', 5), 5, 1, 20), 20)
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT wu.id, wu.username, wu.avatar_url, wu.web_xp, wu.web_level, "
            "wu.profile_avatar_border, wu.profile_avatar_glow, "
            "wu.profile_avatar_border_width, wu.profile_avatar_glow_strength "
            "FROM web_users wu "
            "WHERE wu.is_banned=0 AND wu.is_disabled=0 AND wu.is_hidden=0 AND wu.email_verified=1 AND wu.web_xp > 0 "
            "AND wu.id NOT IN :excl "
            "ORDER BY wu.web_xp DESC LIMIT :lim"
        ), {'lim': limit, 'excl': tuple(EXCLUDED_USER_IDS) or (0,)}).fetchall()
    return JsonResponse({'entries': [
        {
            'rank': i + 1, 'username': r[1], 'avatar_url': r[2] or '',
            'xp': r[3], 'level': r[4],
            'avatar_identity': {
                'border': r[5], 'glow': r[6],
                'border_width': r[7], 'glow_strength': r[8],
            } if r[5] else None,
        }
        for i, r in enumerate(rows)
    ]})


@add_web_user_context
def game_hubs(request):
    """Directory of games with a real QuestLog hub or supported tool suite."""
    from .landing_context import (
        build_landing_game_capabilities,
        build_landing_planned_games,
    )

    hubs = []
    for key, capability in build_landing_game_capabilities().items():
        hubs.append({'key': key, **capability})
    return render(request, 'questlog_web/game_hubs.html', {
        'web_user': request.web_user,
        'active_page': 'game_hubs',
        'game_hubs': hubs,
        'planned_game_hubs': build_landing_planned_games(),
    })


@add_web_user_context
def games(request):
    """Game discovery destination."""
    discovery_preferences = {
        'game_names': [],
        'favorite_genres': [],
    }
    if request.web_user:
        try:
            from .models import WebUserGame
            with get_db_session() as db:
                rows = db.query(WebUserGame.name).filter(
                    WebUserGame.web_user_id == request.web_user.id,
                ).all()
                discovery_preferences['game_names'] = [
                    row[0] for row in rows if row[0]
                ]
            raw_genres = request.web_user.favorite_genres or '[]'
            parsed_genres = json.loads(raw_genres)
            if isinstance(parsed_genres, list):
                discovery_preferences['favorite_genres'] = [
                    str(value) for value in parsed_genres if value
                ]
        except (TypeError, ValueError):
            pass
        except Exception as e:
            logger.warning(
                'game discovery preferences failed for user %s: %s',
                request.web_user.id,
                e,
            )
    context = {
        'web_user': request.web_user,
        'active_page': 'games',
        'discovery_preferences': discovery_preferences,
    }
    return render(request, 'questlog_web/games.html', context)


@add_web_user_context
def creators(request):
    """Featured Creators."""
    context = {
        'web_user': request.web_user,
        'active_page': 'creators',
    }
    return render(request, 'questlog_web/creators.html', context)


def creator_profile(request, username):
    """Redirect creators/<username>/ -> u/<username>/ - single unified profile page."""
    from django.shortcuts import redirect
    return redirect(f'u/{username}/', permanent=True)


@add_web_user_context
def gamers(request):
    """Gamers directory - searchable list of QuestLog members."""
    context = {
        'web_user': request.web_user,
        'active_page': 'gamers',
        'prefill_game': request.GET.get('game', '').strip()[:200],
    }
    return render(request, 'questlog_web/gamers.html', context)


@add_web_user_context
def gamers(request):
    """Gamers directory - searchable list of QuestLog members."""
    context = {
        'web_user': request.web_user,
        'active_page': 'gamers',
        'prefill_game': request.GET.get('game', '').strip()[:200],
    }
    return render(request, 'questlog_web/gamers.html', context)


@add_web_user_context
def articles(request):
    """RSS Articles."""
    context = {
        'web_user': request.web_user,
        'active_page': 'articles',
    }
    return render(request, 'questlog_web/articles.html', context)


# =============================================================================
# COMMUNITY VIEWS
# =============================================================================

@add_web_user_context
def communities(request):
    """Community directory."""
    creation_access = community_creation_access(request.web_user)
    context = {
        'web_user': request.web_user,
        'active_page': 'communities',
        'community_creation_access': creation_access,
    }
    return render(request, 'questlog_web/communities.html', context)


@web_verified_required
@add_web_user_context
def community_register(request):
    """Register a community."""
    import json as _json
    import time as _time
    from sqlalchemy import text as sa_text

    NETWORK_REAPPLY_DAYS = 90

    # Fetch ALL of this user's communities in any active network state
    all_communities = []
    try:
        with get_db_session() as db:
            rows = db.query(WebCommunity).filter(
                WebCommunity.owner_id == request.web_user.id,
                WebCommunity.network_status.in_(['pending', 'approved', 'left']),
            ).order_by(WebCommunity.is_primary.desc(), WebCommunity.created_at.desc()).all()
            for r in rows:
                db.expunge(r)
            all_communities = rows
    except Exception:
        pass

    # Separate active (pending/approved) from left
    active_communities = [c for c in all_communities if c.network_status in ('pending', 'approved')]
    left_communities = []
    rejoinable_communities = []
    for c in all_communities:
        if c.network_status == 'left':
            days_since = (_time.time() - (c.network_left_at or 0)) / 86400
            if days_since < NETWORK_REAPPLY_DAYS:
                rejoinable_communities.append(c)
            else:
                left_communities.append(c)

    from .legacy_rewards import community_slot_limit, next_community_slot_reward
    owned_community_count = logical_community_count(active_communities)
    slot_limit = community_slot_limit(request.web_user)
    can_create_another = owned_community_count < slot_limit
    wants_new = request.GET.get('new') == '1'

    # Owners normally see management first. Members who have unlocked another
    # community slot can deliberately open a fresh registration form.
    show_status_page = bool(active_communities or rejoinable_communities) and not (
        wants_new and can_create_another
    )
    status_context = {}

    if show_status_page:
        # Ensure exactly one is_primary - if none set, mark the first approved or first pending
        if not any(c.is_primary for c in active_communities):
            approved = [c for c in active_communities if c.network_status == 'approved']
            if approved:
                try:
                    with get_db_session() as db:
                        db.query(WebCommunity).filter_by(id=approved[0].id).update({'is_primary': True})
                        db.commit()
                    approved[0].is_primary = True
                except Exception:
                    pass
            elif active_communities:
                try:
                    with get_db_session() as db:
                        db.query(WebCommunity).filter_by(id=active_communities[0].id).update({'is_primary': True})
                        db.commit()
                    active_communities[0].is_primary = True
                except Exception:
                    pass
        has_approved = any(c.network_status == 'approved' for c in active_communities)
        status_context = {
            'show_status_page': True,
            'active_communities': active_communities,
            'rejoinable_communities': rejoinable_communities,
            'has_approved': has_approved,
        }

    # --- Fluxer guilds owned by this user ---
    owned_fluxer = getattr(request.web_user, 'owned_fluxer_guilds', [])
    fluxer_guilds_data = []
    registered_fluxer_ids = set()

    if owned_fluxer:
        fluxer_ids = [g['id'] for g in owned_fluxer]
        try:
            with get_db_session() as db:
                rows = db.query(
                    WebFluxerGuildSettings.guild_id,
                    WebFluxerGuildSettings.guild_name,
                    WebFluxerGuildSettings.member_count,
                    WebFluxerGuildSettings.guild_icon_hash,
                ).filter(WebFluxerGuildSettings.guild_id.in_(fluxer_ids)).all()
                fluxer_guilds_data = [
                    {'id': r[0], 'name': r[1] or r[0], 'member_count': r[2] or 0}
                    for r in rows
                ]
        except Exception:
            pass

        try:
            with get_db_session() as db:
                ph = ','.join(f':f{i}' for i in range(len(fluxer_ids)))
                params = {f'f{i}': v for i, v in enumerate(fluxer_ids)}
                rows2 = db.execute(
                    sa_text(f"SELECT platform_id FROM web_communities WHERE platform='fluxer' AND platform_id IN ({ph})"),
                    params,
                ).fetchall()
                registered_fluxer_ids = {r[0] for r in rows2}
        except Exception:
            pass

    # --- Discord guilds owned by this user (live from Discord API via stored OAuth token) ---
    discord_guilds_data = []
    registered_discord_ids = set()
    discord_id = str(getattr(request.web_user, 'discord_id', '') or '')

    if discord_id:
        enc_token = getattr(request.web_user, 'discord_access_token_enc', None)
        if enc_token:
            try:
                import requests as _req
                from app.utils.encryption import decrypt_token as _dec
                access_token = _dec(enc_token)
                MANAGE_GUILD = 0x20
                resp = _req.get(
                    'https://discord.com/api/v10/users/@me/guilds',
                    headers={'Authorization': f'Bearer {access_token}'},
                    timeout=10,
                )
                if resp.status_code == 200:
                    all_guilds = resp.json()
                    discord_guilds_data = [
                        {
                            'id': g['id'],
                            'name': g['name'],
                            'member_count': 0,
                            'icon': (
                                f"https://cdn.discordapp.com/icons/{g['id']}/{g['icon']}.png"
                                if g.get('icon') else None
                            ),
                        }
                        for g in all_guilds
                        if (int(g.get('permissions', 0)) & MANAGE_GUILD) or g.get('owner')
                    ]
            except Exception:
                pass

        if discord_guilds_data:
            try:
                with get_db_session() as db:
                    discord_ids = [g['id'] for g in discord_guilds_data]
                    ph = ','.join(f':d{i}' for i in range(len(discord_ids)))
                    params = {f'd{i}': v for i, v in enumerate(discord_ids)}
                    rows3 = db.execute(
                        sa_text(f"SELECT platform_id FROM web_communities WHERE platform='discord' AND platform_id IN ({ph})"),
                        params,
                    ).fetchall()
                    registered_discord_ids = {r[0] for r in rows3}
            except Exception:
                pass

    picker_context = {
        'fluxer_guilds_json': _json.dumps(fluxer_guilds_data),
        'discord_guilds_json': _json.dumps(discord_guilds_data),
        'registered_fluxer_ids_json': _json.dumps(list(registered_fluxer_ids)),
        'registered_discord_ids_json': _json.dumps(list(registered_discord_ids)),
    }

    u = request.web_user
    creation_access = community_creation_access(u)
    next_slot_reward = next_community_slot_reward(
        creation_access['score'], slot_limit
    )
    context = {
        'web_user': u,
        'active_page': 'community_register',
        'has_discord': bool(getattr(u, 'discord_id', None)),
        'has_fluxer': bool(getattr(u, 'fluxer_id', None)),
        'existing_revolt_url': getattr(u, 'revolt_url', None) or '',
        'existing_root_url': getattr(u, 'root_url', None) or '',
        'community_creation_locked': not creation_access['allowed'],
        'community_creation_min_legacy': creation_access['required'],
        'community_creation_legacy_score': creation_access['score'],
        'community_creation_legacy_needed': creation_access['needed'],
        'community_owned_count': owned_community_count,
        'community_slot_limit': slot_limit,
        'community_can_create_another': can_create_another,
        'community_next_slot_reward': next_slot_reward,
        **status_context,
        **picker_context,
    }
    return render(request, 'questlog_web/community_register.html', context)


@add_web_user_context
def community_detail(request, community_id):
    """Redirect legacy integer community URLs to slug-based URLs."""
    import re as _re
    with get_db_session() as db:
        c = db.query(WebCommunity).filter_by(id=community_id, is_active=True).first()
        if not c:
            from django.http import Http404
            raise Http404
        slug = _re.sub(r'[^a-z0-9]+', '-', c.name.lower()).strip('-')
    return redirect('questlog_web_community_detail_slug', slug=slug)


@add_web_user_context
def community_detail_slug(request, slug):
    """View community details by slug (generated from name)."""
    import re as _re
    with get_db_session() as db:
        # Find the primary community row whose name converts to the requested slug
        all_communities = db.query(WebCommunity).filter_by(is_active=True, is_primary=True).all()
        community = None
        for c in all_communities:
            c_slug = _re.sub(r'[^a-z0-9]+', '-', c.name.lower()).strip('-')
            if c_slug == slug:
                community = c
                break
        # Fallback: if no primary match, try any active row (handles communities with no is_primary set)
        if not community:
            all_communities = db.query(WebCommunity).filter_by(is_active=True).all()
            for c in all_communities:
                c_slug = _re.sub(r'[^a-z0-9]+', '-', c.name.lower()).strip('-')
                if c_slug == slug:
                    community = c
                    break
    if not community:
        from django.http import Http404
        raise Http404
    context = {
        'web_user': request.web_user,
        'active_page': 'communities',
        'community_id': community.id,
        'community_slug': slug,
    }
    return render(request, 'questlog_web/community_detail.html', context)


# =============================================================================
# PROFILE VIEWS
# =============================================================================

@web_login_required
@add_web_user_context
def profile(request):
    """View own profile."""
    import json as _json
    wu = request.web_user
    creator_profile = None
    user_communities = []
    seen_community_keys = set()
    library_games_list = []
    ffxiv_char = None
    ffxiv_rewards = []
    steam_ach_events = []
    profile_style = None
    with get_db_session() as db:
        from .models import WebUserGame as _WebUserGame, WebFfxivCharacter as _WebFfxivChar, WebFfxivAchievementReward as _WebFfxivReward, WebXpEvent as _WebXpEvent, WebIndieGame as _WebIndieGame
        from sqlalchemy import case as _sa_case2
        _lib_order = _sa_case2(
            (_WebUserGame.status == 'play_together', 0),
            (_WebUserGame.status == 'playing', 1),
            else_=2,
        )
        import json as _json2
        _SOCIAL_MODES = {'multiplayer', 'co-operative', 'mmo', 'battle royale', 'massively multiplayer online (mmo)'}
        lib_rows = (
            db.query(_WebUserGame)
            .filter(_WebUserGame.web_user_id == wu.id)
            .order_by(_lib_order, _WebUserGame.updated_at.desc())
            .limit(50)
            .all()
        )
        for g in lib_rows:
            if len(library_games_list) >= 10:
                break
            # Filter out solo-only games: skip if game_modes is known and has no social modes
            if g.game_modes:
                try:
                    modes = [m.lower() for m in _json2.loads(g.game_modes)]
                    if modes and not any(m in _SOCIAL_MODES for m in modes):
                        continue
                except (ValueError, TypeError):
                    pass
            library_games_list.append({
                'name': g.name,
                'igdb_id': g.igdb_id,
                'cover_url': g.cover_url or '',
                'status': g.status,
            })
        # FFXIV achievements
        if wu.track_achievements:
            _fc = db.query(_WebFfxivChar).filter_by(user_id=wu.id, is_primary=True, sync_status='ok').first()
            if _fc:
                ffxiv_char = {
                    'character_name': _fc.character_name,
                    'world': _fc.world,
                    'datacenter': _fc.datacenter,
                    'avatar_url': _fc.avatar_url or '',
                    'active_job': _fc.active_job or '',
                }
                for r in db.query(_WebFfxivReward).filter_by(user_id=wu.id).order_by(_WebFfxivReward.awarded_at.desc()).limit(50).all():
                    ffxiv_rewards.append({
                        'name': r.achievement_name,
                        'xp': r.xp_awarded,
                        'legacy': r.legacy_awarded,
                        'awarded_at': r.awarded_at,
                    })
        # Steam achievement XP stats
        _day_start = int(time.time()) - 86400
        _steam_row = db.execute(
            text("SELECT COUNT(*), MIN(created_at), MAX(created_at) FROM web_xp_events WHERE user_id=:uid AND action_type='steam_achievement'"),
            {'uid': wu.id}
        ).fetchone()
        _xp_today_row = db.execute(
            text("SELECT LEAST(SUM(xp), 50) FROM web_xp_events WHERE user_id=:uid AND action_type='steam_achievement' AND created_at >= :day_start"),
            {'uid': wu.id, 'day_start': _day_start}
        ).fetchone()
        if _steam_row and _steam_row[0]:
            steam_ach_events = [{
                'count': int(_steam_row[0]),
                'xp_today': int(_xp_today_row[0] or 0) if _xp_today_row else 0,
                'first_at': int(_steam_row[1] or 0),
                'last_at': int(_steam_row[2] or 0),
            }]
        cp = db.query(WebCreatorProfile).filter_by(user_id=wu.id).first()
        if cp:
            db.expunge(cp)
            creator_profile = cp
        # Communities for primary community picker: membership records, owned, and bot activity
        def _add_community(c):
            platform = c.platform.value if hasattr(c.platform, 'value') else c.platform
            community_key = logical_community_key(c)
            if community_key not in seen_community_keys:
                seen_community_keys.add(community_key)
                user_communities.append({
                    'id': c.id, 'name': c.name,
                    'platform': platform,
                    'icon_url': c.icon_url or '',
                })
        # 1. Explicit membership records
        memberships = db.query(WebCommunityMember).filter_by(user_id=wu.id).all()
        member_ids = [m.community_id for m in memberships]
        if member_ids:
            for c in db.query(WebCommunity).filter(
                WebCommunity.id.in_(member_ids),
                WebCommunity.is_active == True,
                WebCommunity.network_status == 'approved',
            ).order_by(WebCommunity.name).all():
                _add_community(c)
        # 2. Owned communities
        for c in db.query(WebCommunity).filter(
            WebCommunity.owner_id == wu.id,
            WebCommunity.is_active == True,
            WebCommunity.network_status == 'approved',
        ).order_by(WebCommunity.name).all():
            _add_community(c)
        # 3. Communities via Fluxer bot activity (fluxer_member_xp)
        if wu.fluxer_id:
            fluxer_guild_rows = db.execute(
                text("SELECT DISTINCT guild_id FROM fluxer_member_xp WHERE user_id = :uid"),
                {'uid': wu.fluxer_id}
            ).fetchall()
            fluxer_guild_ids = [str(r[0]) for r in fluxer_guild_rows]
            if fluxer_guild_ids:
                for c in db.query(WebCommunity).filter(
                    WebCommunity.platform == 'fluxer',
                    WebCommunity.platform_id.in_(fluxer_guild_ids),
                    WebCommunity.is_active == True,
                    WebCommunity.network_status == 'approved',
                ).order_by(WebCommunity.name).all():
                    _add_community(c)
        # 4. Communities via Discord bot activity (guild_members)
        if wu.discord_id:
            discord_guild_rows = db.execute(
                text("SELECT DISTINCT guild_id FROM guild_members WHERE user_id = :uid"),
                {'uid': wu.discord_id}
            ).fetchall()
            discord_guild_ids = [str(r[0]) for r in discord_guild_rows]
            if discord_guild_ids:
                for c in db.query(WebCommunity).filter(
                    WebCommunity.platform == 'discord',
                    WebCommunity.platform_id.in_(discord_guild_ids),
                    WebCommunity.is_active == True,
                    WebCommunity.network_status == 'approved',
                ).order_by(WebCommunity.name).all():
                    _add_community(c)
        indie_games_raw = db.query(_WebIndieGame).filter(
            _WebIndieGame.dev_user_id == wu.id,
            _WebIndieGame.is_published == True,
        ).order_by(_WebIndieGame.created_at.desc()).all()
        indie_games = [
            {
                'name': g.name, 'slug': g.slug, 'cover_url': g.cover_url or '',
                'dev_bio': g.dev_bio or '', 'dev_devlog': g.dev_devlog or '',
                'status': g.status or '',
                'dev_website': g.dev_website or '', 'dev_twitter': g.dev_twitter or '',
                'dev_discord_url': g.dev_discord_url or '', 'dev_fluxer_url': g.dev_fluxer_url or '',
                'dev_itch_url': g.dev_itch_url or '', 'dev_youtube_url': g.dev_youtube_url or '',
                'dev_twitch_url': g.dev_twitch_url or '', 'dev_steam_url': g.dev_steam_url or '',
                'dev_tiktok_url': g.dev_tiktok_url or '', 'dev_instagram_url': g.dev_instagram_url or '',
                'dev_facebook_url': g.dev_facebook_url or '', 'dev_bsky_url': g.dev_bsky_url or '',
                'dev_kick_url': g.dev_kick_url or '',
            }
            for g in indie_games_raw
        ]
        # Also load pending/rejected submissions so dev can track status
        _pending_raw = db.query(_WebIndieGame).filter(
            _WebIndieGame.submitted_by == wu.id,
            _WebIndieGame.submission_status.in_(['pending', 'rejected', 'resubmitted']),
        ).order_by(_WebIndieGame.created_at.desc()).all()
        indie_pending = [
            {
                'name': g.name, 'slug': g.slug,
                'submission_status': g.submission_status,
                'submission_pitch': g.submission_pitch or '',
                'submission_link': g.submission_link or '',
                'submission_note': g.submission_note or '',
            }
            for g in _pending_raw
        ]
        from .profile_activity import build_profile_activity
        profile_activity = build_profile_activity(
            db,
            wu.id,
            include_private=True,
        )
        from .profile_customization import load_profile_style
        profile_style = load_profile_style(db, wu.id)

    from .connected_accounts import build_connected_account_groups, connected_account_summary
    connected_account_groups = build_connected_account_groups(wu, creator_profile)

    context = {
        'web_user': wu,
        'active_page': 'profile',
        'indie_games': indie_games,
        'indie_pending': indie_pending,
        'profile_activity': profile_activity,
        'gaming_platforms_list': _json.loads(wu.gaming_platforms) if wu.gaming_platforms else [],
        'favorite_genres_list':  _json.loads(wu.favorite_genres)  if wu.favorite_genres  else [],
        'favorite_games_list':   library_games_list,
        'favorite_games_json':   _json.dumps(library_games_list),
        'playstyle_list': (
            _json.loads(wu.playstyle) if wu.playstyle and wu.playstyle.startswith('[')
            else ([wu.playstyle] if wu.playstyle else [])
        ),
        'creator_profile': creator_profile,
        'connected_account_groups': connected_account_groups,
        'connected_account_summary': connected_account_summary(connected_account_groups),
        'user_communities': user_communities,
        'playstyle_choices': ['Casual', 'Hardcore', 'Competitive', 'Completionist', 'Explorer', 'Social'],
        'platform_choices': ['PC', 'PS5', 'PS4', 'Xbox Series', 'Xbox One', 'Switch', 'Mobile', 'Steam Deck'],
        'genre_choices': ['RPG', 'FPS', 'MOBA', 'MMO', 'Strategy', 'Simulation', 'Survival', 'Horror', 'Souls-like', 'Platformer', 'Roguelike', 'Sports', 'Racing', 'Fighting', 'Puzzle'],
        'ffxiv_char': ffxiv_char,
        'ffxiv_rewards': ffxiv_rewards,
        'steam_ach_events': steam_ach_events,
        'legacy_tier_names': {1: 'Wanderer', 2: 'Ranger', 3: 'Warden', 4: 'Champion', 5: 'Ascendant'},
        # Listener credentials are write-only and shown only at issuance.
        'listener_api_key': '',
        'profile_style': profile_style,
    }
    from .profile_customization import normalize_profile_style, public_theme_presets
    context['profile_theme_presets'] = public_theme_presets()
    context['profile_style_defaults'] = normalize_profile_style(None)
    return render(request, 'questlog_web/profile.html', context)


@web_verified_required
@add_web_user_context
def profile_edit(request):
    """Edit own profile."""
    user_communities = []
    seen_community_keys = set()

    def _add_community(community):
        community_key = logical_community_key(community)
        if community_key in seen_community_keys:
            return
        seen_community_keys.add(community_key)
        user_communities.append({
            'id': community.id,
            'name': community.name,
            'platform': (
                community.platform.value
                if hasattr(community.platform, 'value')
                else community.platform
            ),
            'icon_url': community.icon_url or '',
        })

    with get_db_session() as db:
        # Collect communities from explicit membership records
        memberships = db.query(WebCommunityMember).filter_by(user_id=request.web_user.id).all()
        community_ids = [m.community_id for m in memberships]
        if community_ids:
            communities = db.query(WebCommunity).filter(
                WebCommunity.id.in_(community_ids),
                WebCommunity.is_active == True,
                WebCommunity.network_status == 'approved',
            ).order_by(WebCommunity.name).all()
            for c in communities:
                _add_community(c)
        # Also include communities the user owns (owners are implicit members)
        owned = db.query(WebCommunity).filter(
            WebCommunity.owner_id == request.web_user.id,
            WebCommunity.is_active == True,
            WebCommunity.network_status == 'approved',
        ).order_by(WebCommunity.name).all()
        for c in owned:
            _add_community(c)
        # Also include communities found via Fluxer bot activity
        wu = request.web_user
        if wu.fluxer_id:
            fluxer_rows = db.execute(
                text("SELECT DISTINCT guild_id FROM fluxer_member_xp WHERE user_id = :uid"),
                {'uid': wu.fluxer_id}
            ).fetchall()
            fids = [str(r[0]) for r in fluxer_rows]
            if fids:
                for c in db.query(WebCommunity).filter(
                    WebCommunity.platform == 'fluxer',
                    WebCommunity.platform_id.in_(fids),
                    WebCommunity.is_active == True,
                    WebCommunity.network_status == 'approved',
                ).order_by(WebCommunity.name).all():
                    _add_community(c)
        # Also include communities found via Discord bot activity
        if wu.discord_id:
            discord_rows = db.execute(
                text("SELECT DISTINCT guild_id FROM guild_members WHERE user_id = :uid"),
                {'uid': wu.discord_id}
            ).fetchall()
            dids = [str(r[0]) for r in discord_rows]
            if dids:
                for c in db.query(WebCommunity).filter(
                    WebCommunity.platform == 'discord',
                    WebCommunity.platform_id.in_(dids),
                    WebCommunity.is_active == True,
                    WebCommunity.network_status == 'approved',
                ).order_by(WebCommunity.name).all():
                    _add_community(c)

    import json as _json2
    raw_fav = getattr(request.web_user, 'favorite_games', None) or '[]'
    try:
        fav_games_parsed = _json2.loads(raw_fav)
        fav_games = []
        for g in fav_games_parsed:
            if isinstance(g, dict) and g.get('name'):
                fav_games.append(g)
            elif isinstance(g, str) and g:
                fav_games.append({'name': g, 'igdb_id': None, 'cover_url': ''})
    except Exception:
        fav_games = []

    context = {
        'web_user': request.web_user,
        'active_page': 'profile',
        'user_communities': user_communities,
        'favorite_games_json': _json2.dumps(fav_games),
    }
    return render(request, 'questlog_web/profile_edit.html', context)


@web_verified_required
@add_web_user_context
def creator_register(request):
    """Register/edit creator profile."""
    creator_categories = []
    creator_games = []
    with get_db_session() as db:
        profile = db.query(WebCreatorProfile).filter_by(user_id=request.web_user.id).first()
        if profile and not profile.banner_url and profile.youtube_channel_id and profile.youtube_access_token:
            # Backfill YouTube banner for existing connections
            try:
                from app.utils.encryption import decrypt_token
                from app.services.youtube_service import YouTubeService
                svc = YouTubeService()
                access_token = decrypt_token(profile.youtube_access_token)
                channel_info = svc.get_channel_info(access_token)
                if channel_info.get('banner_url'):
                    profile.banner_url = channel_info['banner_url']
                    db.commit()
            except Exception:
                pass
        if profile:
            try:
                creator_categories = json.loads(profile.categories or '[]')
                if not isinstance(creator_categories, list):
                    creator_categories = []
            except (TypeError, ValueError):
                creator_categories = []
            try:
                creator_games = json.loads(profile.games or '[]')
                if not isinstance(creator_games, list):
                    creator_games = []
            except (TypeError, ValueError):
                creator_games = []
            db.expunge(profile)

    context = {
        'web_user': request.web_user,
        'active_page': 'creator_register',
        'profile': profile,
        'creator_categories': creator_categories,
        'creator_games': creator_games,
        'creator_games_text': ', '.join(str(game) for game in creator_games),
        'creator_type_choices': (
            ('Streamer', 'fas fa-broadcast-tower'),
            ('Video Creator', 'fas fa-video'),
            ('Guide Maker', 'fas fa-book-open'),
            ('Build Creator', 'fas fa-hammer'),
            ('Mod Creator', 'fas fa-code-branch'),
            ('Community Host', 'fas fa-users'),
            ('Variety Creator', 'fas fa-shapes'),
        ),
        'twitch_configured': bool(django_settings.TWITCH_CLIENT_ID),
        'youtube_configured': bool(django_settings.YOUTUBE_CLIENT_ID),
        'kick_configured': bool(getattr(django_settings, 'KICK_CLIENT_ID', '')),
    }
    return render(request, 'questlog_web/creator_register.html', context)


@web_login_required
def settings(request):
    """Settings page - redirected to profile edit tab."""
    return redirect('/profile/#edit')


@add_web_user_context
def getting_started(request):
    """Current QuestLog product guide."""
    return render(request, 'questlog_web/getting_started.html', {
        'web_user': request.web_user,
        'active_page': 'getting_started',
        'fluxer_invite_url': 'https://fluxer.gg/zplS0MwI',
    })


@web_login_required
@add_web_user_context
def hero_shop(request):
    """Hero Shop - browse cosmetics and Stream Arena equipment."""
    from .hero_points_catalog import hero_point_earning_guide
    from .stream_arena import ITEM_CATALOG, STREAM_REWARD_CATALOG

    with get_db_session() as db:
        owned_rows = db.execute(text(
            "SELECT item_key FROM web_stream_player_items WHERE web_user_id=:user_id"
        ), {"user_id": request.web_user.id}).all()
        reward_session = db.execute(text(
            "SELECT s.public_id, s.title FROM web_stream_sessions s "
            "WHERE s.status IN ('testing','active') AND "
            "(s.owner_user_id=:user_id OR EXISTS ("
            "SELECT 1 FROM web_stream_actions a "
            "JOIN web_stream_viewer_identities vi ON vi.platform=a.platform "
            "AND vi.platform_user_id=a.platform_user_id "
            "WHERE a.session_id=s.id AND vi.web_user_id=:user_id)) "
            "ORDER BY s.updated_at DESC LIMIT 1"
        ), {"user_id": request.web_user.id}).mappings().first()
    owned = {row[0] for row in owned_rows}
    arena_items = [
        {"key": key, **definition, "owned": key in owned}
        for key, definition in ITEM_CATALOG.items()
        if int(definition.get("cost") or 0) > 0
    ]
    arena_items.sort(key=lambda item: (item["type"], item["cost"], item["name"]))
    context = {
        'web_user': request.web_user,
        'active_page': 'shop',
        'arena_items': arena_items,
        'stream_rewards': [
            {"key": key, **definition}
            for key, definition in STREAM_REWARD_CATALOG.items()
        ],
        'arena_reward_session': dict(reward_session) if reward_session else None,
        'earning_guide': hero_point_earning_guide(),
    }
    return render(request, 'questlog_web/shop.html', context)


@add_web_user_context
def game_servers_ql(request):
    """Community-hosted game servers."""
    import asyncio
    from app.models import SiteActivityGame
    from app.views import fetch_instance_data

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    hosted_games = []

    try:
        with get_db_session() as db:
            db_games = (
                db.query(SiteActivityGame)
                .filter(
                    SiteActivityGame.is_active == True,
                    SiteActivityGame.display_on.in_(['hosted', 'both']),
                )
                .order_by(SiteActivityGame.sort_order)
                .all()
            )

            amp_instance_names = [g.amp_instance_id for g in db_games if g.amp_instance_id]
            amp_data_map = {}
            if amp_instance_names:
                amp_results = loop.run_until_complete(asyncio.gather(
                    *(fetch_instance_data(name) for name in amp_instance_names),
                    return_exceptions=True
                ))
                amp_data_map = {g.get('id'): g for g in amp_results if isinstance(g, dict)}

            for db_game in db_games:
                game_dict = {
                    'id': db_game.game_key,
                    'name': db_game.display_name,
                    'description': db_game.description or '',
                    'steam_appid': db_game.steam_appid,
                    'steam_header_url': db_game.steam_header_url,
                    'custom_img': db_game.custom_img,
                    'steam_link': db_game.steam_link,
                    'discord_invite': db_game.discord_invite,
                    'link_label': db_game.link_label or 'View on Steam',
                    'online': '-',
                    'max': '-',
                    'live_now': False,
                }
                amp_data = amp_data_map.get(db_game.amp_instance_id)
                if amp_data:
                    game_dict.update({
                        'online': amp_data.get('online', '-'),
                        'max': amp_data.get('max', '-'),
                        'live_now': amp_data.get('live_now', False),
                        'ip': amp_data.get('ip', 'Unavailable'),
                        'connect_pw': amp_data.get('connect_pw', ''),
                        'status_label': amp_data.get('status_label', 'Unknown'),
                    })
                hosted_games.append(game_dict)
    except Exception as e:
        logger.error('game_servers_ql: failed to load servers: %s', e)

    # Fetch active server rotation poll
    active_poll = None
    try:
        with get_db_session() as db:
            poll = (
                db.query(WebServerPoll)
                .filter_by(is_active=True, is_ended=False)
                .first()
            )
            if poll:
                options = (
                    db.query(WebServerPollOption)
                    .filter_by(poll_id=poll.id)
                    .order_by(WebServerPollOption.sort_order, WebServerPollOption.id)
                    .all()
                )
                total_votes = sum(o.vote_count for o in options)
                user_vote_option_id = None
                if request.web_user:
                    uv = db.query(WebServerPollVote).filter_by(
                        poll_id=poll.id, user_id=request.web_user.id
                    ).first()
                    if uv:
                        user_vote_option_id = uv.option_id
                active_poll = {
                    'id': poll.id,
                    'title': poll.title,
                    'description': poll.description,
                    'show_results': poll.show_results_before_end,
                    'ends_at': poll.ends_at,
                    'total_votes': total_votes,
                    'user_vote_option_id': user_vote_option_id,
                    'options': [
                        {
                            'id': o.id,
                            'game_name': o.game_name,
                            'description': o.description,
                            'image_url': o.image_url,
                            'steam_appid': o.steam_appid,
                            'vote_count': o.vote_count,
                            'pct': round((o.vote_count / total_votes) * 100) if total_votes > 0 else 0,
                        }
                        for o in options
                    ],
                }
    except Exception as e:
        logger.error('game_servers_ql: failed to load poll: %s', e)

    context = {
        'web_user': request.web_user,
        'active_page': 'hosted_games',
        'games': hosted_games,
        'active_poll': active_poll,
    }
    return render(request, 'questlog_web/gameservers.html', context)


@require_http_methods(["GET"])
def api_gameservers_status(request):
    """Return live player counts and status for all game servers (polling endpoint)."""
    import asyncio
    from app.models import SiteActivityGame
    from app.views import fetch_instance_data
    from .realm_status import palworld_rest_status

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    servers = []
    try:
        with get_db_session() as db:
            db_games = (
                db.query(SiteActivityGame)
                .filter(
                    SiteActivityGame.is_active == True,
                    SiteActivityGame.display_on.in_(['hosted', 'both']),
                )
                .order_by(SiteActivityGame.sort_order)
                .all()
            )
            amp_names = [g.amp_instance_id for g in db_games if g.amp_instance_id]
            amp_data_map = {}
            if amp_names:
                results = loop.run_until_complete(asyncio.gather(
                    *(fetch_instance_data(n) for n in amp_names),
                    return_exceptions=True
                ))
                amp_data_map = {r.get('id'): r for r in results if isinstance(r, dict)}

            for db_game in db_games:
                amp = amp_data_map.get(db_game.amp_instance_id)
                identity = re.sub(
                    r'[^a-z0-9]', '',
                    f'{db_game.game_key or ""}{db_game.display_name or ""}{db_game.amp_instance_id or ""}'.lower(),
                )
                official_status = palworld_rest_status() if 'palworld' in identity or 'palpagos' in identity else None
                source = official_status or amp or {}
                servers.append({
                    'id': db_game.game_key,
                    'name': db_game.display_name,
                    'online': source.get('online') if source.get('online') is not None else '-',
                    'max': source.get('max') if source.get('max') is not None else '-',
                    'live_now': bool(
                        source.get('live_now', False)
                        or source.get('state') == 'online'
                    ),
                    'status_label': source.get('label') or source.get('status_label') or 'Unknown',
                    'source': source.get('source', 'amp' if amp else 'unavailable'),
                    'version': source.get('version') or '',
                    'uptime_seconds': source.get('uptime_seconds'),
                    'server_fps': source.get('server_fps'),
                })
    except Exception as e:
        logger.error('api_gameservers_status: %s', e)
        return JsonResponse({'error': 'failed'}, status=500)
    finally:
        loop.close()

    return JsonResponse({'servers': servers})


@require_http_methods(["GET"])
def api_gameservers_discover_strip(request):
    """Return only servers with show_on_discover_strip=True for the discover page pill bar."""
    import asyncio
    from app.models import SiteActivityGame
    from app.views import fetch_instance_data

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    servers = []
    try:
        with get_db_session() as db:
            db_games = (
                db.query(SiteActivityGame)
                .filter(
                    SiteActivityGame.is_active == True,
                    SiteActivityGame.show_on_discover_strip == True,
                    SiteActivityGame.game_type.in_(['amp', 'both']),
                )
                .order_by(SiteActivityGame.sort_order)
                .all()
            )
            amp_names = [g.amp_instance_id for g in db_games if g.amp_instance_id]
            amp_data_map = {}
            if amp_names:
                results = loop.run_until_complete(asyncio.gather(
                    *(fetch_instance_data(n) for n in amp_names),
                    return_exceptions=True
                ))
                amp_data_map = {r.get('id'): r for r in results if isinstance(r, dict)}

            for db_game in db_games:
                amp = amp_data_map.get(db_game.amp_instance_id)
                online = amp.get('online', '-') if amp else '-'
                servers.append({
                    'name': db_game.display_name,
                    'online': online if amp else None,
                    'max': amp.get('max', '-') if amp else None,
                    'live_now': bool(amp and amp.get('live_now', False)),
                    'has_amp': bool(db_game.amp_instance_id),
                })
    except Exception as e:
        logger.error('api_gameservers_discover_strip: %s', e)
    finally:
        loop.close()

    return JsonResponse({'servers': servers})


# =============================================================================
# SERVER ROTATION POLL - PUBLIC API
# =============================================================================

@require_http_methods(["GET"])
def api_active_poll(request):
    """Return the active server rotation poll (public)."""
    try:
        with get_db_session() as db:
            poll = (
                db.query(WebServerPoll)
                .filter_by(is_active=True, is_ended=False)
                .first()
            )
            if not poll:
                return JsonResponse({'poll': None})
            options = (
                db.query(WebServerPollOption)
                .filter_by(poll_id=poll.id)
                .order_by(WebServerPollOption.sort_order, WebServerPollOption.id)
                .all()
            )
            total_votes = sum(o.vote_count for o in options)
            user_vote_option_id = None
            if request.web_user:
                uv = db.query(WebServerPollVote).filter_by(
                    poll_id=poll.id, user_id=request.web_user.id
                ).first()
                if uv:
                    user_vote_option_id = uv.option_id
            return JsonResponse({
                'poll': {
                    'id': poll.id,
                    'title': poll.title,
                    'description': poll.description,
                    'show_results': poll.show_results_before_end,
                    'ends_at': poll.ends_at,
                    'total_votes': total_votes,
                    'user_vote_option_id': user_vote_option_id,
                    'options': [
                        {
                            'id': o.id,
                            'game_name': o.game_name,
                            'description': o.description,
                            'image_url': o.image_url,
                            'steam_appid': o.steam_appid,
                            'vote_count': o.vote_count,
                        }
                        for o in options
                    ],
                }
            })
    except Exception as e:
        logger.error('api_active_poll: %s', e)
        return JsonResponse({'error': 'Failed to load poll'}, status=500)


@web_verified_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='10/h', block=True)
def api_poll_vote(request, poll_id):
    """Cast or change a vote on a server rotation poll."""
    try:
        data = json.loads(request.body)
        option_id = int(data.get('option_id', 0))
        if not option_id:
            return JsonResponse({'error': 'option_id required'}, status=400)
    except (ValueError, KeyError):
        return JsonResponse({'error': 'Invalid data'}, status=400)

    try:
        with get_db_session() as db:
            poll = db.query(WebServerPoll).filter_by(
                id=poll_id, is_active=True, is_ended=False
            ).first()
            if not poll:
                return JsonResponse({'error': 'Poll not found or closed'}, status=404)
            # Lock new option row first to prevent race conditions on concurrent votes
            option = db.query(WebServerPollOption).filter_by(
                id=option_id, poll_id=poll_id
            ).with_for_update().first()
            if not option:
                return JsonResponse({'error': 'Invalid option'}, status=400)

            existing = db.query(WebServerPollVote).filter_by(
                poll_id=poll_id, user_id=request.web_user.id
            ).with_for_update().first()
            if existing:
                if existing.option_id == option_id:
                    # Already voted for this option - return current state
                    total = sum(
                        o.vote_count for o in
                        db.query(WebServerPollOption).filter_by(poll_id=poll_id).all()
                    )
                    return JsonResponse({'success': True, 'already_voted': True,
                                        'option_id': option_id, 'total_votes': total})
                # Change vote: lock old option row before decrementing
                old_opt = db.query(WebServerPollOption).filter_by(
                    id=existing.option_id
                ).with_for_update().first()
                if old_opt and old_opt.vote_count > 0:
                    old_opt.vote_count -= 1
                existing.option_id = option_id
                existing.created_at = int(time.time())
                option.vote_count = (option.vote_count or 0) + 1
            else:
                db.add(WebServerPollVote(
                    poll_id=poll_id,
                    option_id=option_id,
                    user_id=request.web_user.id,
                    created_at=int(time.time()),
                ))
                option.vote_count = (option.vote_count or 0) + 1
            db.commit()

            total = sum(
                o.vote_count for o in
                db.query(WebServerPollOption).filter_by(poll_id=poll_id).all()
            )
            options = (
                db.query(WebServerPollOption)
                .filter_by(poll_id=poll_id)
                .order_by(WebServerPollOption.sort_order, WebServerPollOption.id)
                .all()
            )
            return JsonResponse({
                'success': True,
                'option_id': option_id,
                'total_votes': total,
                'options': [
                    {'id': o.id, 'vote_count': o.vote_count}
                    for o in options
                ],
            })
    except Exception as e:
        logger.error('api_poll_vote: %s', e)
        return JsonResponse({'error': 'Vote failed'}, status=500)


LEGACY_MARKS = [
    {'tier': 1, 'name': 'Wanderer',   'img': 'Common.png',    'color': 'text-gray-400',   'border': 'border-gray-600',   'threshold': 0,
     'perks': ['Beginning your QuestLog journey', 'Building your game library, profile, and connections']},
    {'tier': 2, 'name': 'Ranger',     'img': 'Rare.png',      'color': 'text-blue-400',   'border': 'border-blue-600',   'threshold': 500,
     'perks': ['A regular participant across QuestLog', 'Helping games, groups, and communities feel active']},
    {'tier': 3, 'name': 'Warden',     'img': 'Epic.png',      'color': 'text-purple-400', 'border': 'border-purple-600', 'threshold': 2000,
     'perks': ['An established community contributor', 'Known for sustained participation and helpful activity']},
    {'tier': 4, 'name': 'Champion',   'img': 'Legendary.png', 'color': 'text-orange-400', 'border': 'border-orange-600', 'threshold': 7500,
     'perks': ['A high-impact member of the community', 'Recognized for long-term positive contribution']},
    {'tier': 5, 'name': 'Ascendant',  'img': 'Mythic.png',    'color': 'text-yellow-400', 'border': 'border-yellow-500', 'threshold': 25000,
     'perks': ['QuestLog highest community contribution rank', 'Represents exceptional, lasting community involvement']},
]


@add_web_user_context
def legacy_page(request):
    """Legacy Rank page, backed by the existing legacy score fields."""
    MARKS = [dict(m) for m in LEGACY_MARKS]

    score = 0
    current_tier = 1
    activity_history = []
    legacy_history = {"items": [], "counts": {}, "total": 0}
    ledger_pagination = None
    if request.web_user:
        score = request.web_user.legacy_score or 0
        current_tier = request.web_user.legacy_tier or 1
        from .activity_catalog import present_activity_event
        from .models import WebLegacyEvent, WebXpEvent
        with get_db_session() as db:
            page_size = 10
            total_events = (
                db.query(WebXpEvent)
                .filter(WebXpEvent.user_id == request.web_user.id)
                .count()
                + db.query(WebLegacyEvent)
                .filter(WebLegacyEvent.user_id == request.web_user.id)
                .count()
            )
            total_pages = max(1, (total_events + page_size - 1) // page_size)
            requested_page = safe_int(
                request.GET.get('ledger_page', 1),
                default=1,
                min_val=1,
                max_val=total_pages,
            )
            ledger_page = min(requested_page, total_pages)
            offset = (ledger_page - 1) * page_size
            event_rows = db.execute(text(
                "SELECT event_ledger, action_type, amount, source, created_at "
                "FROM ("
                "  SELECT 'xp' AS event_ledger, "
                "         CONVERT(action_type USING utf8mb4) COLLATE utf8mb4_unicode_ci AS action_type, "
                "         xp AS amount, "
                "         CONVERT(source USING utf8mb4) COLLATE utf8mb4_unicode_ci AS source, "
                "         created_at, id "
                "  FROM web_xp_events WHERE user_id=:user_id "
                "  UNION ALL "
                "  SELECT 'legacy' AS event_ledger, "
                "         CONVERT(action_type USING utf8mb4) COLLATE utf8mb4_unicode_ci AS action_type, "
                "         points AS amount, "
                "         CONVERT(source USING utf8mb4) COLLATE utf8mb4_unicode_ci AS source, "
                "         created_at, id "
                "  FROM web_legacy_events WHERE user_id=:user_id"
                ") AS combined_events "
                "ORDER BY created_at DESC, id DESC "
                "LIMIT :page_size OFFSET :offset"
            ), {
                'user_id': request.web_user.id,
                'page_size': page_size,
                'offset': offset,
            }).fetchall()
            activity_history = [
                present_activity_event(
                    row[0], row[1], row[2], row[3], row[4]
                )
                for row in event_rows
            ]
            from .legacy_history import legacy_history_for_user
            legacy_history = legacy_history_for_user(
                db, request.web_user.id, include_private=True, limit=30
            )
            page_start = max(1, ledger_page - 2)
            page_end = min(total_pages, ledger_page + 2)
            ledger_pagination = {
                'page': ledger_page,
                'total_pages': total_pages,
                'total_events': total_events,
                'has_previous': ledger_page > 1,
                'previous_page': ledger_page - 1,
                'has_next': ledger_page < total_pages,
                'next_page': ledger_page + 1,
                'page_numbers': range(page_start, page_end + 1),
            }

    current_mark = MARKS[current_tier - 1]
    next_mark = MARKS[current_tier] if current_tier < 5 else None

    if next_mark:
        points_into_tier = score - current_mark['threshold']
        points_needed = next_mark['threshold'] - current_mark['threshold']
        progress_pct = min(100, int((points_into_tier / points_needed) * 100)) if points_needed > 0 else 100
        points_to_next = max(0, next_mark['threshold'] - score)
    else:
        progress_pct = 100
        points_to_next = 0

    # Annotate each mark with unlocked/current flags for the template
    for m in MARKS:
        m['is_current'] = m['tier'] == current_tier
        m['is_unlocked'] = m['tier'] <= current_tier

    creation_access = community_creation_access(request.web_user)
    from .legacy_rewards import (
        XP_LEVEL_MILESTONE_HP,
        legacy_reward_states,
    )

    context = {
        'web_user': request.web_user,
        'active_page': 'legacy',
        'score': score,
        'current_tier': current_tier,
        'current_mark': current_mark,
        'next_mark': next_mark,
        'progress_pct': progress_pct,
        'points_to_next': points_to_next,
        'marks': MARKS,
        'community_creation_access': creation_access,
        'activity_history': activity_history,
        'legacy_history': legacy_history,
        'ledger_pagination': ledger_pagination,
        'legacy_rewards': legacy_reward_states(score),
        'xp_milestone_rewards': [
            {'level': level, 'hero_points': hero_points}
            for level, hero_points in XP_LEVEL_MILESTONE_HP.items()
        ],
    }
    return render(request, 'questlog_web/legacy.html', context)


@add_web_user_context
def legacy_hall(request):
    """Public record of members who have reached Ranger or higher."""
    from .models import WebUser

    rank_definitions = (
        {
            'name': 'Ascendant', 'threshold': 25000, 'img': 'Mythic.png',
            'color': 'text-yellow-400', 'border': 'border-yellow-500/40',
        },
        {
            'name': 'Champion', 'threshold': 7500, 'img': 'Legendary.png',
            'color': 'text-orange-400', 'border': 'border-orange-600/40',
        },
        {
            'name': 'Warden', 'threshold': 2000, 'img': 'Epic.png',
            'color': 'text-purple-400', 'border': 'border-purple-600/40',
        },
        {
            'name': 'Ranger', 'threshold': 500, 'img': 'Rare.png',
            'color': 'text-blue-400', 'border': 'border-blue-600/40',
        },
    )

    def public_member(user):
        return {
            'username': user.username,
            'display_name': user.display_name or user.username,
            'avatar_url': user.avatar_url or user.steam_avatar or '',
            'bio': (user.bio or '').strip()[:220],
            'legacy_score': max(0, int(user.legacy_score or 0)),
            'post_count': max(0, int(user.post_count or 0)),
            'follower_count': max(0, int(user.follower_count or 0)),
            'is_current_user': bool(
                request.web_user and request.web_user.id == user.id
            ),
        }

    hall_members = []
    builders = []
    try:
        with get_db_session() as db:
            visible = (
                db.query(WebUser)
                .filter(
                    WebUser.email_verified == True,
                    WebUser.is_banned == False,
                    WebUser.is_disabled == False,
                    WebUser.is_hidden == False,
                    WebUser.allow_discovery == True,
                    WebUser.legacy_score >= 100,
                    ~WebUser.id.in_(EXCLUDED_USER_IDS),
                )
                .order_by(WebUser.legacy_score.desc(), WebUser.created_at.asc())
                .limit(250)
                .all()
            )
            for user in visible:
                member = public_member(user)
                if member['legacy_score'] >= 500:
                    hall_members.append(member)
                else:
                    builders.append(member)
    except Exception as exc:
        logger.warning('legacy hall query failed: %s', exc)

    sections = []
    for index, rank in enumerate(rank_definitions):
        upper_bound = (
            rank_definitions[index - 1]['threshold'] if index else None
        )
        members = [
            member for member in hall_members
            if member['legacy_score'] >= rank['threshold']
            and (upper_bound is None or member['legacy_score'] < upper_bound)
        ]
        sections.append({**rank, 'members': members})

    current_progress = None
    if request.web_user:
        score = max(0, int(request.web_user.legacy_score or 0))
        if score < 500:
            current_progress = {
                'score': score,
                'needed': 500 - score,
                'percent': min(100, int((score / 500) * 100)),
            }

    return render(request, 'questlog_web/legacy_hall.html', {
        'web_user': request.web_user,
        'active_page': 'legacy_hall',
        'sections': sections,
        'builders': builders[:12],
        'hall_count': len(hall_members),
        'current_progress': current_progress,
    })


@add_web_user_context
def public_legacy(request, username):
    """Public Legacy Rank page for any user at u/<username>/legacy/."""
    from .models import WebUser
    from .helpers import LEGACY_TIERS, LEGACY_TIER_NAMES

    MARKS = [dict(m) for m in LEGACY_MARKS]

    with get_db_session() as db:
        profile_user = db.query(WebUser).filter_by(username=username).first()
        if not profile_user or profile_user.is_banned or not profile_user.email_verified:
            return render(request, 'questlog_web/public_legacy.html', {
                'web_user': request.web_user, 'error': True, 'active_page': 'legacy',
            })
        score        = profile_user.legacy_score or 0
        current_tier = profile_user.legacy_tier or 1
        avatar_url   = profile_user.avatar_url
        display_name = profile_user.display_name or profile_user.username
        pu_username  = profile_user.username
        from .legacy_history import legacy_history_for_user
        legacy_history = legacy_history_for_user(
            db, profile_user.id, include_private=False, limit=30
        )

    current_mark = MARKS[current_tier - 1]
    next_mark    = MARKS[current_tier] if current_tier < 5 else None

    if next_mark:
        points_into_tier = score - current_mark['threshold']
        points_needed    = next_mark['threshold'] - current_mark['threshold']
        progress_pct     = min(100, int((points_into_tier / points_needed) * 100)) if points_needed > 0 else 100
        points_to_next   = max(0, next_mark['threshold'] - score)
    else:
        progress_pct   = 100
        points_to_next = 0

    for m in MARKS:
        m['is_current']  = m['tier'] == current_tier
        m['is_unlocked'] = m['tier'] <= current_tier

    context = {
        'web_user':     request.web_user,
        'active_page':  'legacy',
        'profile_user_username': pu_username,
        'profile_user_display_name': display_name,
        'profile_user_avatar': avatar_url,
        'score':         score,
        'current_mark':  current_mark,
        'next_mark':     next_mark,
        'progress_pct':  progress_pct,
        'points_to_next': points_to_next,
        'marks':         MARKS,
        'legacy_history': legacy_history,
    }
    return render(request, 'questlog_web/public_legacy.html', context)


@add_web_user_context
def giveaways_page(request):
    """Giveaways page - shows active and recent giveaways."""
    context = {
        'web_user': request.web_user,
        'active_page': 'giveaways',
    }
    return render(request, 'questlog_web/giveaways.html', context)


# =============================================================================
# FLUXER MEMBER PORTAL
# =============================================================================

@web_login_required
@add_web_user_context
def fluxer_member_portal(request, guild_id):
    """Member-facing portal for a Fluxer guild. Shown when clicking My Servers."""
    from django.contrib import messages as dj_messages
    guild_id = guild_id.strip()

    with get_db_session() as db:
        settings = db.query(WebFluxerGuildSettings).filter_by(guild_id=guild_id).first()
        if settings:
            db.expunge(settings)

    if not settings:
        dj_messages.error(request, "Server not found.")
        return redirect('questlog_web_home')

    guild_name = settings.guild_name or guild_id

    # Guild icon URL from Fluxer CDN
    _icon_hash = getattr(settings, 'guild_icon_hash', None) or ''
    if _icon_hash and not re.match(r'^[A-Za-z0-9_\-]+$', _icon_hash):
        _icon_hash = ''
    guild_icon_url = (
        f'https://fluxerusercontent.com/icons/{guild_id}/{_icon_hash}.png'
        if _icon_hash else None
    )

    # Determine if current user is the guild owner or admin
    _discord_id = str(getattr(request.web_user, 'discord_id', '') or '')
    _fluxer_id = str(getattr(request.web_user, 'fluxer_id', '') or '')
    _owner_id = str(getattr(settings, 'owner_id', '') or '')
    is_owner = bool(_owner_id and _owner_id in (_discord_id, _fluxer_id))
    # Fallback: check owned_fluxer_guilds set by add_web_user_context (includes admin-role members)
    if not is_owner and request.web_user:
        _owned_ids = {str(g.get('id', '')) for g in getattr(request.web_user, 'owned_fluxer_guilds', []) or []}
        if guild_id in _owned_ids:
            is_owner = True
    # Fallback: check web_communities ownership (owner_id = web_user.id)
    if not is_owner and request.web_user:
        try:
            with get_db_session() as db:
                comm_owned = db.query(WebCommunity).filter_by(
                    platform=PlatformType.FLUXER,
                    platform_id=guild_id,
                    owner_id=request.web_user.id,
                ).first()
                if comm_owned:
                    is_owner = True
        except Exception:
            pass

    # Get user's XP in this guild and open LFG group count
    user_xp = 0
    open_lfg_count = 0
    fluxer_id = getattr(request.web_user, 'fluxer_id', None) or getattr(request.web_user, 'discord_id', None)

    if fluxer_id:
        try:
            with get_db_session() as db:
                xp_row = db.execute(
                    text("SELECT xp FROM fluxer_member_xp WHERE guild_id = :g AND user_id = :u LIMIT 1"),
                    {'g': guild_id, 'u': str(fluxer_id)},
                ).fetchone()
                if xp_row:
                    user_xp = int(xp_row[0])
        except Exception:
            pass

    try:
        with get_db_session() as db:
            lfg_row = db.execute(
                text("SELECT COUNT(*) FROM web_fluxer_lfg_groups WHERE guild_id = :g AND status = 'open'"),
                {'g': guild_id},
            ).fetchone()
            open_lfg_count = int(lfg_row[0]) if lfg_row else 0
    except Exception:
        pass

    # Check if this guild has an approved QuestLog Network community listing
    is_network_approved = False
    try:
        with get_db_session() as db:
            comm = db.query(WebCommunity).filter_by(
                platform=PlatformType.FLUXER,
                platform_id=guild_id,
                network_status='approved',
            ).first()
            is_network_approved = comm is not None
    except Exception:
        pass

    context = {
        'web_user': request.web_user,
        'active_page': 'dashboard',
        'guild_id': guild_id,
        'guild_name': guild_name,
        'guild_settings': settings,
        'guild_icon_url': guild_icon_url,
        'is_owner': is_owner,
        'user_xp': user_xp,
        'unified_xp': getattr(request.web_user, 'web_xp', 0) or 0,
        'open_lfg_count': open_lfg_count,
        'is_network_approved': is_network_approved,
    }
    return render(request, 'questlog_web/fluxer_member_portal.html', context)


# ---------------------------------------------------------------------------
# Helper: resolve guild settings + icon URL for member sub-pages
# ---------------------------------------------------------------------------
def _fluxer_guild_base_context(request, guild_id):
    """Returns (settings, base_ctx_dict) or raises Http404."""
    from django.http import Http404
    guild_id = guild_id.strip()
    with get_db_session() as db:
        settings = db.query(WebFluxerGuildSettings).filter_by(guild_id=guild_id).first()
        if settings:
            db.expunge(settings)
    if not settings:
        raise Http404
    guild_name = settings.guild_name or guild_id
    _icon_hash = getattr(settings, 'guild_icon_hash', None) or ''
    if _icon_hash and not re.match(r'^[A-Za-z0-9_\-]+$', _icon_hash):
        _icon_hash = ''
    guild_icon_url = (
        f'https://fluxerusercontent.com/icons/{guild_id}/{_icon_hash}.png'
        if _icon_hash else None
    )
    _discord_id = str(getattr(request.web_user, 'discord_id', '') or '')
    _fluxer_id = str(getattr(request.web_user, 'fluxer_id', '') or '')
    _owner_id = str(getattr(settings, 'owner_id', '') or '')
    is_owner = bool(_owner_id and _owner_id in (_discord_id, _fluxer_id))
    # Fallback: check owned_fluxer_guilds set by add_web_user_context (includes admin-role members)
    if not is_owner and request.web_user:
        _owned_ids = {str(g.get('id', '')) for g in getattr(request.web_user, 'owned_fluxer_guilds', []) or []}
        if guild_id in _owned_ids:
            is_owner = True
    is_network_approved = False
    try:
        with get_db_session() as db:
            comm = db.query(WebCommunity).filter_by(
                platform=PlatformType.FLUXER,
                platform_id=guild_id,
                network_status='approved',
            ).first()
            is_network_approved = comm is not None
            # Fallback: check web_communities ownership when owner_id is missing from settings
            if not is_owner and request.web_user and comm and comm.owner_id == request.web_user.id:
                is_owner = True
    except Exception:
        pass
    return settings, {
        'web_user': request.web_user,
        'guild_id': guild_id,
        'guild_name': guild_name,
        'guild_settings': settings,
        'guild_icon_url': guild_icon_url,
        'is_owner': is_owner,
        'is_network_approved': is_network_approved,
    }


# =============================================================================
# FLUXER MEMBER SUB-PAGES
# =============================================================================

@web_login_required
@add_web_user_context
def fluxer_guild_member_profile(request, guild_id):
    """Member's guild-specific profile: XP, LFG stats, flair."""
    settings, ctx = _fluxer_guild_base_context(request, guild_id)
    fluxer_id = str(getattr(request.web_user, 'fluxer_id', '') or getattr(request.web_user, 'discord_id', '') or '')
    guild_xp = 0
    lfg_stats = None
    try:
        with get_db_session() as db:
            if fluxer_id:
                row = db.execute(
                    text("SELECT xp FROM fluxer_member_xp WHERE guild_id=:g AND user_id=:u LIMIT 1"),
                    {'g': guild_id, 'u': fluxer_id},
                ).fetchone()
                if row:
                    guild_xp = int(row[0])
            # LFG attendance stats
            from .models import WebFluxerLfgMemberStats
            if fluxer_id:
                lfg_stats = db.query(WebFluxerLfgMemberStats).filter_by(
                    guild_id=guild_id, fluxer_user_id=fluxer_id,
                ).first()
                if lfg_stats:
                    db.expunge(lfg_stats)
    except Exception:
        pass
    ctx.update({
        'active_page': 'profile',
        'guild_xp': guild_xp,
        'lfg_stats': lfg_stats,
        'unified_xp': getattr(request.web_user, 'web_xp', 0) or 0,
        'unified_level': getattr(request.web_user, 'web_level', 1) or 1,
    })
    return render(request, 'questlog_web/fluxer_guild_member_profile.html', ctx)


@web_login_required
@add_web_user_context
def fluxer_guild_member_raffles(request, guild_id):
    """Member-facing raffle browser for a Fluxer guild."""
    _settings, ctx = _fluxer_guild_base_context(request, guild_id)
    ctx['active_page'] = 'raffles'
    return render(request, 'questlog_web/fluxer_guild_member_raffles.html', ctx)


@web_login_required
@add_web_user_context
@require_http_methods(['GET'])
def api_fluxer_member_raffles(request, guild_id):
    """JSON: list of active + ended raffles for this guild."""
    guild_id = guild_id.strip()
    fluxer_id = str(getattr(request.web_user, 'fluxer_id', '') or getattr(request.web_user, 'discord_id', '') or '')
    web_user_id = getattr(request.web_user, 'id', None)
    import time as _time
    now = int(_time.time())
    try:
        with get_db_session() as db:
            raffles = db.query(WebFluxerRaffle).filter_by(guild_id=guild_id).order_by(
                WebFluxerRaffle.created_at.desc()
            ).limit(50).all()
            # My entries
            my_entry_map = {}
            if web_user_id and raffles:
                raffle_ids = [r.id for r in raffles]
                entries = db.query(WebFluxerRaffleEntry).filter(
                    WebFluxerRaffleEntry.raffle_id.in_(raffle_ids),
                    WebFluxerRaffleEntry.web_user_id == web_user_id,
                ).all()
                my_entry_map = {e.raffle_id: e.ticket_count for e in entries}
            active, ended = [], []
            for r in raffles:
                import json as _json
                try:
                    winners = _json.loads(r.winners_json) if r.winners_json else []
                except Exception:
                    winners = []
                is_active = r.status == 'active' and (not r.ends_at or r.ends_at > now)
                d = {
                    'id': r.id,
                    'title': r.title,
                    'description': r.description or '',
                    'prize': r.prize or '',
                    'cost_hp': r.ticket_cost_hp or 0,
                    'max_winners': r.max_winners or 1,
                    'max_entries_per_user': r.max_entries_per_user or 0,
                    'status': r.status,
                    'start_at': r.starts_at,
                    'end_at': r.ends_at,
                    'winners': winners,
                    'my_tickets': my_entry_map.get(r.id, 0),
                }
                if is_active:
                    active.append(d)
                else:
                    ended.append(d)
        return JsonResponse({'active': active, 'ended': ended, 'hp': getattr(request.web_user, 'hero_points', 0)})
    except Exception as e:
        logger.error('api_fluxer_member_raffles error', exc_info=True)
        return JsonResponse({'error': 'An error occurred'}, status=500)


@web_login_required
@add_web_user_context
@require_http_methods(['POST'])
def api_fluxer_member_raffle_enter(request, guild_id, raffle_id):
    """POST: enter a guild raffle with Hero Points."""
    import json as _json, time as _time
    guild_id = guild_id.strip()
    web_user_id = getattr(request.web_user, 'id', None)
    if not web_user_id:
        return JsonResponse({'error': 'Not logged in'}, status=403)
    try:
        body = _json.loads(request.body)
        tickets = max(1, int(body.get('tickets', 1)))
    except Exception:
        tickets = 1
    try:
        with get_db_session() as db:
            from .models import WebUser
            raffle = db.query(WebFluxerRaffle).filter_by(id=raffle_id, guild_id=guild_id).first()
            if not raffle:
                return JsonResponse({'error': 'Raffle not found'}, status=404)
            now = int(_time.time())
            if raffle.status != 'active' or (raffle.ends_at and raffle.ends_at <= now):
                return JsonResponse({'error': 'Raffle is not active'}, status=400)
            cost_per = raffle.ticket_cost_hp or 0
            total_cost = cost_per * tickets
            user = db.query(WebUser).filter_by(id=web_user_id).first()
            if not user:
                return JsonResponse({'error': 'User not found'}, status=404)
            if user.hero_points < total_cost:
                return JsonResponse({'error': f'Not enough Hero Points. Need {total_cost}, have {user.hero_points}'}, status=400)
            # Check max entries
            if raffle.max_entries_per_user:
                existing = db.query(WebFluxerRaffleEntry).filter_by(
                    raffle_id=raffle_id, web_user_id=web_user_id
                ).first()
                current = existing.ticket_count if existing else 0
                if current + tickets > raffle.max_entries_per_user:
                    return JsonResponse({'error': f'Max {raffle.max_entries_per_user} entries allowed'}, status=400)
                if existing:
                    existing.ticket_count = current + tickets
                else:
                    db.add(WebFluxerRaffleEntry(
                        raffle_id=raffle_id, web_user_id=web_user_id,
                        fluxer_user_id=str(getattr(request.web_user, 'fluxer_id', '') or ''),
                        username=request.web_user.username,
                        ticket_count=tickets, entered_at=now,
                    ))
            else:
                existing = db.query(WebFluxerRaffleEntry).filter_by(
                    raffle_id=raffle_id, web_user_id=web_user_id
                ).first()
                if existing:
                    existing.ticket_count += tickets
                else:
                    db.add(WebFluxerRaffleEntry(
                        raffle_id=raffle_id, web_user_id=web_user_id,
                        fluxer_user_id=str(getattr(request.web_user, 'fluxer_id', '') or ''),
                        username=request.web_user.username,
                        ticket_count=tickets, entered_at=now,
                    ))
            user.hero_points -= total_cost
            db.commit()
            remaining_hp = user.hero_points
        return JsonResponse({'message': f'Entered {tickets} time(s)!', 'hp_remaining': remaining_hp})
    except Exception as e:
        logger.error('api_fluxer_member_raffle_enter error', exc_info=True)
        return JsonResponse({'error': 'An error occurred'}, status=500)


@web_login_required
@add_web_user_context
def fluxer_guild_member_rss(request, guild_id):
    """Member-facing RSS articles viewer for a Fluxer guild."""
    import json as _json
    from datetime import datetime
    _settings, ctx = _fluxer_guild_base_context(request, guild_id)

    feed_filter = safe_int(request.GET.get('feed_id', ''), default=0)

    feeds = []
    articles = []
    total_articles = 0

    try:
        with get_db_session() as db:
            feed_rows = db.query(WebFluxerRssFeed).filter_by(
                guild_id=guild_id, is_active=1
            ).order_by(WebFluxerRssFeed.created_at.asc()).all()
            for f in feed_rows:
                feeds.append({'id': f.id, 'label': f.label or f.url})

            q = db.query(WebFluxerRssArticle).filter_by(guild_id=guild_id)
            if feed_filter:
                q = q.filter(WebFluxerRssArticle.feed_id == feed_filter)
            total_articles = q.count()
            raw_articles = q.order_by(
                WebFluxerRssArticle.posted_at.desc()
            ).limit(200).all()

            for a in raw_articles:
                cats = []
                if a.entry_categories:
                    try:
                        cats = _json.loads(a.entry_categories)[:5]
                    except Exception:
                        pass
                published_str = None
                if a.published_at:
                    try:
                        published_str = datetime.fromtimestamp(a.published_at).strftime('%b %d, %Y')
                    except Exception:
                        pass
                posted_str = None
                if a.posted_at:
                    try:
                        posted_str = datetime.fromtimestamp(a.posted_at).strftime('%b %d, %Y')
                    except Exception:
                        pass
                safe_link = None
                if a.entry_link:
                    l = a.entry_link.lower().strip()
                    if l.startswith('http://') or l.startswith('https://'):
                        safe_link = a.entry_link
                articles.append({
                    'id': a.id,
                    'feed_id': a.feed_id,
                    'feed_label': a.feed_label or 'Feed',
                    'title': a.entry_title or 'Untitled',
                    'summary': a.entry_summary or '',
                    'link': safe_link,
                    'author': a.entry_author or '',
                    'thumbnail': a.entry_thumbnail or '',
                    'categories': cats,
                    'published_at': published_str,
                    'posted_at': posted_str,
                })
    except Exception:
        pass

    ctx.update({
        'active_page': 'rss',
        'feeds': feeds,
        'feeds_json': _json.dumps(feeds),
        'articles': articles,
        'total_articles': total_articles,
        'selected_feed_id': str(feed_filter) if feed_filter else '',
    })
    return render(request, 'questlog_web/fluxer_guild_member_rss.html', ctx)


@web_login_required
@add_web_user_context
def fluxer_guild_member_games(request, guild_id):
    """Member-facing found games page (from game discovery, mirrors Discord found-games page)."""
    import json as _json
    from datetime import datetime
    _settings, ctx = _fluxer_guild_base_context(request, guild_id)

    sort_by = request.GET.get('sort', 'release')
    game_name_filter = request.GET.get('game_name', '').strip()
    mode_filters = request.GET.getlist('mode')
    keyword_filters = request.GET.getlist('keyword')
    min_hype_param = request.GET.get('min_hype', '')
    min_hype = int(min_hype_param) if min_hype_param and min_hype_param.isdigit() else None
    search_id = request.GET.get('search_id', '')

    games = []
    search_configs = []
    total_found = 0

    try:
        with get_db_session() as db:
            query = db.query(WebFluxerFoundGame).filter_by(guild_id=guild_id)
            if search_id:
                query = query.filter(WebFluxerFoundGame.search_config_id == int(search_id))
            raw = query.order_by(WebFluxerFoundGame.found_at.desc()).limit(300).all()
            total_found = db.query(WebFluxerFoundGame).filter_by(guild_id=guild_id).count()

            # Public search configs for filter dropdown (show_on_website=1 only)
            cfg_rows = db.query(WebFluxerGameSearchConfig).filter_by(
                guild_id=guild_id, enabled=1, show_on_website=1
            ).order_by(WebFluxerGameSearchConfig.name).all()
            for c in cfg_rows:
                search_configs.append({'id': c.id, 'name': c.name})

            for g in raw:
                modes = _json.loads(g.game_modes) if g.game_modes else []
                kws = _json.loads(g.keywords) if g.keywords else []
                if game_name_filter and game_name_filter.lower() not in g.game_name.lower():
                    continue
                if mode_filters and not any(m in modes for m in mode_filters):
                    continue
                if keyword_filters:
                    kws_lower = [k.lower() for k in kws]
                    if not any(kw.lower() in kws_lower for kw in keyword_filters):
                        continue
                if min_hype is not None and (g.hypes is None or g.hypes < min_hype):
                    continue
                rd = g.release_date
                if rd:
                    try:
                        fmt_date = datetime.utcfromtimestamp(rd).strftime('%b %d, %Y')
                    except Exception:
                        fmt_date = 'TBD'
                else:
                    fmt_date = 'TBD'
                genres = _json.loads(g.genres) if g.genres else []
                tags = _json.loads(g.keywords) if g.keywords else []
                platforms = _json.loads(g.platforms_json) if g.platforms_json else []
                games.append({
                    'id': g.id,
                    'game_name': g.game_name,
                    'cover_url': g.cover_url or '',
                    'igdb_url': g.igdb_url or '',
                    'steam_url': g.steam_url or '',
                    'release_date': rd,
                    'release_date_fmt': fmt_date,
                    'genres': genres,
                    'keywords': tags,
                    'platforms': platforms,
                    'hypes': g.hypes,
                    'rating': g.rating,
                    'summary': g.summary or '',
                    'search_config_name': g.search_config_name or '',
                })

        # Sorting
        if sort_by == 'release':
            games.sort(key=lambda g: (0, g['release_date']) if g['release_date'] else (1, 0))
        elif sort_by == 'hype':
            games.sort(key=lambda g: -(g['hypes'] or 0))
        elif sort_by == 'name':
            games.sort(key=lambda g: g['game_name'].lower())
        # else: keep found_at desc

    except Exception:
        pass

    ctx.update({
        'active_page': 'games',
        'games': games,
        'total_found': total_found,
        'search_configs': search_configs,
        'sort_by': sort_by,
        'game_name_filter': game_name_filter,
        'min_hype_param': min_hype_param,
    })
    return render(request, 'questlog_web/fluxer_guild_member_games.html', ctx)


@web_login_required
@add_web_user_context
def fluxer_guild_member_flairs(request, guild_id):
    """Member-facing flair store for a Fluxer guild - shows guild-specific flairs."""
    from .models import WebFluxerGuildFlair, WebFluxerMemberFlair
    _settings, ctx = _fluxer_guild_base_context(request, guild_id)
    web_user_id = getattr(request.web_user, 'id', None)
    guild_flairs = []
    owned_flair_ids = set()
    equipped_flair_id = None
    try:
        with get_db_session() as db:
            flair_rows = db.query(WebFluxerGuildFlair).filter_by(
                guild_id=guild_id, enabled=1, admin_only=0
            ).order_by(WebFluxerGuildFlair.display_order, WebFluxerGuildFlair.id).all()
            for f in flair_rows:
                db.expunge(f)
            guild_flairs = flair_rows
            if web_user_id:
                owned_rows = db.query(WebFluxerMemberFlair).filter_by(
                    guild_id=guild_id, web_user_id=web_user_id
                ).all()
                owned_flair_ids = {o.guild_flair_id for o in owned_rows}
                equipped = next((o for o in owned_rows if o.equipped), None)
                equipped_flair_id = equipped.guild_flair_id if equipped else None
    except Exception:
        pass
    ctx.update({
        'active_page': 'flairs',
        'guild_flairs': guild_flairs,
        'owned_flair_ids': owned_flair_ids,
        'equipped_flair_id': equipped_flair_id,
        'hero_points': getattr(request.web_user, 'hero_points', 0) or 0,
    })
    return render(request, 'questlog_web/fluxer_guild_member_flairs.html', ctx)


# =============================================================================
# FLUXER MEMBER LFG BROWSE + JOIN/LEAVE
# =============================================================================

def _lfg_member_filter(query, request):
    """Filter WebFluxerLfgMember by the current user - matches on web_user_id OR fluxer_user_id."""
    web_user = getattr(request, 'web_user', None)
    fluxer_id = getattr(request, 'fluxer_id', None) or ''
    conditions = []
    if web_user and web_user.id:
        conditions.append(WebFluxerLfgMember.web_user_id == web_user.id)
    if fluxer_id:
        conditions.append(WebFluxerLfgMember.fluxer_user_id == fluxer_id)
    if not conditions:
        return query.filter(False)
    from sqlalchemy import or_
    return query.filter(or_(*conditions))

def _lfg_is_me(member, request):
    """Return True if a WebFluxerLfgMember row belongs to the current requester."""
    web_user = getattr(request, 'web_user', None)
    fluxer_id = getattr(request, 'fluxer_id', None) or ''
    if web_user and member.web_user_id and member.web_user_id == web_user.id:
        return True
    if fluxer_id and member.fluxer_user_id and member.fluxer_user_id == fluxer_id:
        return True
    return False


# WoW spec -> role mapping (ported from WardenBot lfg_role_mappings.py)
_WOW_SPEC_ROLE = {
    # Tanks
    'blood': 'tank', 'vengeance': 'tank', 'guardian': 'tank',
    'brewmaster': 'tank', 'protection': 'tank',
    # Healers
    'restoration': 'healer', 'preservation': 'healer', 'mistweaver': 'healer',
    'holy': 'healer', 'discipline': 'healer',
    # Support
    'augmentation': 'support',
    # DPS (everything else with explicit keys to avoid ambiguity)
    'frost': 'dps', 'unholy': 'dps', 'havoc': 'dps',
    'balance': 'dps', 'feral': 'dps', 'devastation': 'dps',
    'beast mastery': 'dps', 'marksmanship': 'dps', 'survival': 'dps',
    'arcane': 'dps', 'fire': 'dps',
    'windwalker': 'dps', 'retribution': 'dps', 'shadow': 'dps',
    'assassination': 'dps', 'outlaw': 'dps', 'subtlety': 'dps',
    'elemental': 'dps', 'enhancement': 'dps',
    'affliction': 'dps', 'demonology': 'dps', 'destruction': 'dps',
    'arms': 'dps', 'fury': 'dps',
}


def _detect_lfg_role(selections, options_json_str):
    """Detect a member's role (tank/healer/dps/support) from their LFG selections.

    Handles:
    - Games with an explicit Role field with {value, role} choices (e.g. ESO)
    - WoW-style spec -> role mapping via Specialization field
    - Fallback: plain Role string value
    Returns one of 'tank', 'healer', 'dps', 'support', or 'member'.
    """
    if not selections:
        return 'member'

    opts = []
    if options_json_str:
        try:
            opts = json.loads(options_json_str) or []
        except (json.JSONDecodeError, TypeError):
            opts = []

    # 1. Check for explicit Role field with {value, role} choices (ESO pattern)
    role_val = selections.get('Role') or selections.get('role')
    if role_val:
        if isinstance(role_val, list):
            role_val = role_val[0] if role_val else None
        if role_val:
            for opt in opts:
                if opt.get('name', '').lower() == 'role' and isinstance(opt.get('choices'), list):
                    for ch in opt['choices']:
                        if isinstance(ch, dict) and ch.get('value') == role_val and ch.get('role'):
                            return ch['role']
            # Plain string fallback (e.g. "tank", "healer")
            if role_val.lower() in ('tank', 'healer', 'dps', 'support'):
                return role_val.lower()

    # 2. WoW-style: detect from Specialization field
    spec_val = selections.get('Specialization') or selections.get('specialization') or selections.get('Spec') or ''
    if spec_val:
        if isinstance(spec_val, list):
            spec_val = spec_val[0] if spec_val else ''
        role = _WOW_SPEC_ROLE.get(spec_val.lower())
        if role:
            return role

    return 'member'


@fluxer_login_required
def fluxer_guild_member_lfg_browse(request, guild_id):
    """Member-facing LFG group browser for a Fluxer guild."""
    from .views_bot_dashboard import _lfg_game_dict
    _settings, ctx = _fluxer_guild_base_context(request, guild_id)

    with get_db_session() as db:
        groups = (
            db.query(WebFluxerLfgGroup)
            .filter_by(guild_id=guild_id, status='open')
            .order_by(WebFluxerLfgGroup.created_at.desc())
            .limit(100)
            .all()
        )
        games = (
            db.query(WebFluxerLfgGame)
            .filter_by(guild_id=guild_id, is_active=1)
            .order_by(WebFluxerLfgGame.name)
            .all()
        )
        group_ids = [g.id for g in groups]
        members_raw = db.query(WebFluxerLfgMember).filter(
            WebFluxerLfgMember.group_id.in_(group_ids),
            WebFluxerLfgMember.left_at.is_(None),
        ).all() if group_ids else []

        members_by_group: dict = {}
        for m in members_raw:
            members_by_group.setdefault(m.group_id, []).append({
                'id': m.id,
                'username': m.username or 'Unknown',
                'role': m.role or 'member',
                'is_creator': bool(m.is_creator),
                'is_co_leader': (m.role or '') == 'co_leader',
                'web_user_id': m.web_user_id,
                'selections': json.loads(m.selections_json) if m.selections_json else {},
                'joined_at': m.joined_at,
            })

        groups_data = [
            {
                'id': g.id,
                'game_id': g.game_id,
                'game_name': g.game_name,
                'title': g.title or '',
                'description': g.description or '',
                'max_size': g.max_size,
                'current_size': g.current_size,
                'creator_name': g.creator_name or 'Unknown',
                'creator_web_user_id': g.creator_web_user_id,
                'scheduled_time': g.scheduled_time,
                'created_at': g.created_at,
                'status': g.status,
                'members': members_by_group.get(g.id, []),
            }
            for g in groups
        ]
        games_data = [
            {'id': gm.id, 'name': gm.name, 'emoji': gm.emoji or ''}
            for gm in games
        ]
        games_full = [_lfg_game_dict(gm) for gm in games]

    ctx.update({
        'active_page': 'lfg_browser',
        'groups_data': groups_data,
        'games_data': games_data,
        'games_full_data': games_full,
    })
    return render(request, 'questlog_web/fluxer_guild_member_lfg_browse.html', ctx)


@fluxer_login_required
@require_http_methods(['POST'])
def api_fluxer_member_lfg_join(request, guild_id, group_id):
    """POST join a Fluxer LFG group. Works for native Fluxer users and linked QL web users."""
    guild_id = guild_id.strip()
    group_id = safe_int(group_id, default=0, min_val=1)
    if not group_id:
        return JsonResponse({'error': 'Invalid group'}, status=400)

    web_user = request.web_user
    fluxer_id = request.fluxer_id or ''
    username = (web_user.display_name or web_user.username) if web_user else 'Fluxer User'
    now = int(time.time())

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        data = {}

    selections = data.get('selections') or {}

    with get_db_session() as db:
        group = db.query(WebFluxerLfgGroup).filter_by(
            id=group_id, guild_id=guild_id, status='open'
        ).first()
        if not group:
            return JsonResponse({'error': 'Group not found or closed'}, status=404)
        if group.current_size >= group.max_size:
            return JsonResponse({'error': 'Group is full'}, status=400)

        existing_q = db.query(WebFluxerLfgMember).filter(
            WebFluxerLfgMember.group_id == group_id,
            WebFluxerLfgMember.left_at.is_(None),
        )
        existing_q = _lfg_member_filter(existing_q, request)
        if existing_q.first():
            return JsonResponse({'error': 'Already a member'}, status=400)

        # Detect role from selections using shared helper (handles ESO {value,role} + WoW spec mapping)
        game = db.query(WebFluxerLfgGame).filter_by(id=group.game_id).first()
        detected_role = _detect_lfg_role(selections, game.options_json if game else None)

        # Enforce role slot limits if enabled
        tanks_needed = getattr(group, 'tanks_needed', 0) or 0
        healers_needed = getattr(group, 'healers_needed', 0) or 0
        dps_needed = getattr(group, 'dps_needed', 0) or 0
        support_needed = getattr(group, 'support_needed', 0) or 0
        has_slots = tanks_needed + healers_needed + dps_needed + support_needed > 0
        if has_slots and getattr(group, 'enforce_role_limits', 1) and detected_role != 'member':
            limit_map = {'tank': tanks_needed, 'healer': healers_needed, 'dps': dps_needed, 'support': support_needed}
            slot_limit = limit_map.get(detected_role, 0)
            if slot_limit > 0:
                current_members = db.query(WebFluxerLfgMember).filter(
                    WebFluxerLfgMember.group_id == group_id,
                    WebFluxerLfgMember.left_at.is_(None),
                    WebFluxerLfgMember.role == detected_role,
                ).count()
                if current_members >= slot_limit:
                    label = detected_role.capitalize()
                    return JsonResponse({'error': f'All {label} slots are full ({slot_limit}/{slot_limit}). Choose a different role.'}, status=400)

        db.add(WebFluxerLfgMember(
            group_id=group_id,
            web_user_id=web_user.id if web_user else None,
            fluxer_user_id=fluxer_id or None,
            username=username,
            role=detected_role,
            selections_json=json.dumps(selections) if selections else None,
            is_creator=0,
            joined_at=now,
        ))
        group.current_size = (group.current_size or 0) + 1
        if group.current_size >= group.max_size:
            group.status = 'full'

        # Capture for post-commit notification
        notify_guild_id = group.guild_id
        notify_channel_id = group.channel_id
        notify_game = group.game_name
        notify_title = group.title or group.game_name
        new_size = group.current_size
        new_status = group.status
        group_creator_web_user_id = group.creator_web_user_id

        db.commit()

    # Award legacy to group creator when Fluxer LFG group fills
    if new_status == 'full' and group_creator_web_user_id:
        try:
            from .helpers import award_legacy
            award_legacy(group_creator_web_user_id, 'lfg_group_filled', source='fluxer', ref_id=f"fluxer_lfg_fill_{group_id}")
        except Exception as e:
            logger.warning(f"[LFG] Failed to award legacy for Fluxer fill on group {group_id}: {e}")

    # Site notification to group creator (if they have a web account)
    if group_creator_web_user_id and web_user:
        try:
            with get_db_session() as db:
                create_notification(
                    db, group_creator_web_user_id, web_user.id,
                    'lfg_join',
                    target_type='fluxer_lfg_group', target_id=group_id,
                    message=f"{username} joined your LFG group: {notify_title}",
                )
                db.commit()
        except Exception as e:
            logger.warning(f"[LFG] Failed to create site join notification for Fluxer group {group_id}: {e}")

    # Build role detail from selections
    sel_parts = []
    for key, val in selections.items():
        if key.lower() in ('activity', 'role', 'player_role'):
            continue
        v = val[0] if isinstance(val, list) and val else val
        if v:
            sel_parts.append(str(v))
    if detected_role and detected_role != 'member':
        sel_parts.insert(0, detected_role.title())
    join_detail = ', '.join(sel_parts) if sel_parts else ''

    # Send join notification to Fluxer guild channel
    if notify_channel_id and notify_guild_id:
        try:
            from sqlalchemy import text as _text
            lfg_url = f"https://questlog.casual-heroes.com/dashboard/fluxer/{notify_guild_id}/lfg/browse/"
            detail_field = {"name": "Class / Role", "value": join_detail, "inline": True} if join_detail else None
            profile_val = f"https://questlog.casual-heroes.com/profile/{username}/" if web_user else username
            embed_data = {
                "title": f"New Member Joined: {notify_title}",
                "description": (
                    f"**{username}** joined the group.\n"
                    f"[View on QuestLog]({lfg_url})"
                ),
                "color": 0x57F287,
                "fields": [f for f in [
                    {"name": "Game", "value": notify_game, "inline": True},
                    detail_field,
                    {"name": "Profile", "value": profile_val, "inline": True},
                ] if f],
                "footer": "QuestLog Network - casual-heroes.com/lfg/",
            }
            with get_db_session() as db:
                db.execute(
                    _text("INSERT INTO fluxer_pending_broadcasts (guild_id, channel_id, payload, created_at) VALUES (:g, :c, :p, :t)"),
                    {"g": notify_guild_id, "c": notify_channel_id, "p": json.dumps(embed_data), "t": int(time.time())}
                )
                db.commit()
        except Exception as e:
            logger.warning(f"[LFG] Failed to queue Fluxer member join notification for group {group_id}: {e}")

    return JsonResponse({'success': True, 'new_size': new_size, 'status': new_status})


@fluxer_login_required
@require_http_methods(['POST'])
def api_fluxer_member_lfg_leave(request, guild_id, group_id):
    """POST leave a Fluxer LFG group."""
    guild_id = guild_id.strip()
    group_id = safe_int(group_id, default=0, min_val=1)
    if not group_id:
        return JsonResponse({'error': 'Invalid group'}, status=400)

    now = int(time.time())

    with get_db_session() as db:
        group = db.query(WebFluxerLfgGroup).filter_by(id=group_id, guild_id=guild_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)

        member_q = db.query(WebFluxerLfgMember).filter(
            WebFluxerLfgMember.group_id == group_id,
            WebFluxerLfgMember.left_at.is_(None),
        )
        member = _lfg_member_filter(member_q, request).first()
        if not member:
            return JsonResponse({'error': 'Not a member of this group'}, status=400)
        if member.is_creator:
            return JsonResponse({'error': 'Group leaders cannot leave - delete the group instead'}, status=400)

        member.left_at = now
        group.current_size = max(0, (group.current_size or 1) - 1)
        if group.status == 'full':
            group.status = 'open'
        db.commit()
        return JsonResponse({'success': True, 'new_size': group.current_size, 'status': group.status})

    return JsonResponse({'success': True})


@fluxer_login_required
def fluxer_guild_member_lfg_calendar(request, guild_id):
    """Member-facing LFG calendar for a Fluxer guild."""
    guild_id = guild_id.strip()
    now_ts = int(time.time())
    cutoff = now_ts - 86400
    current_user_id = getattr(request.web_user, 'id', None) if request.web_user else None

    _settings, ctx = _fluxer_guild_base_context(request, guild_id)

    with get_db_session() as db:
        groups = (
            db.query(WebFluxerLfgGroup)
            .filter(
                WebFluxerLfgGroup.guild_id == guild_id,
                WebFluxerLfgGroup.scheduled_time != None,  # noqa: E711
                WebFluxerLfgGroup.scheduled_time >= cutoff,
                WebFluxerLfgGroup.status.in_(['open', 'full']),
            )
            .order_by(WebFluxerLfgGroup.scheduled_time)
            .limit(365)
            .all()
        )
        events = [
            {
                'id': g.id,
                'title': g.title or g.game_name,
                'game_name': g.game_name,
                'ts': g.scheduled_time,
                'status': g.status,
                'current_size': g.current_size,
                'max_size': g.max_size,
                'recurrence': g.recurrence or 'none',
                'description': g.description or '',
            }
            for g in groups
        ]
        my_group_ids = []
        my_creator_ids = []
        if current_user_id and groups:
            group_ids = [g.id for g in groups]
            my_members = db.query(WebFluxerLfgMember).filter(
                WebFluxerLfgMember.group_id.in_(group_ids),
                WebFluxerLfgMember.web_user_id == current_user_id,
                WebFluxerLfgMember.left_at.is_(None),
            ).all()
            for m in my_members:
                my_group_ids.append(m.group_id)
                if m.is_creator:
                    my_creator_ids.append(m.group_id)

    ctx.update({
        'active_page': 'lfg_calendar',
        'events_json': json.dumps(events),
        'my_group_ids_json': json.dumps(my_group_ids),
        'my_creator_ids_json': json.dumps(my_creator_ids),
    })
    return render(request, 'questlog_web/fluxer_guild_member_lfg_calendar.html', ctx)


@fluxer_login_required
@require_http_methods(['GET', 'POST'])
def api_fluxer_member_lfg_groups(request, guild_id):
    """GET list / POST create LFG groups for the member portal."""
    if request.method == 'POST':
        from .views_bot_dashboard import api_fluxer_guild_lfg_groups
        return api_fluxer_guild_lfg_groups(request, guild_id)
    from .views_bot_dashboard import _group_dict
    guild_id = guild_id.strip()
    web_user = request.web_user
    fluxer_id = request.fluxer_id or ''

    with get_db_session() as db:
        groups = db.query(WebFluxerLfgGroup).filter(
            WebFluxerLfgGroup.guild_id == guild_id,
            WebFluxerLfgGroup.status.in_(['open', 'full']),
        ).order_by(WebFluxerLfgGroup.created_at.desc()).limit(100).all()

        group_ids = [g.id for g in groups]
        members_raw = db.query(WebFluxerLfgMember).filter(
            WebFluxerLfgMember.group_id.in_(group_ids),
            WebFluxerLfgMember.left_at.is_(None),
        ).all() if group_ids else []

        # Determine current user's web_user_id for the JS CURRENT_WEB_USER_ID check
        # For native Fluxer users we also expose fluxer_user_id so the template can match
        members_by_group: dict = {}
        for m in members_raw:
            members_by_group.setdefault(m.group_id, []).append({
                'id': m.id,
                'username': m.username or 'Unknown',
                'role': m.role or 'member',
                'is_creator': bool(m.is_creator),
                'is_co_leader': (m.role or '') == 'co_leader',
                'web_user_id': m.web_user_id,
                'fluxer_user_id': m.fluxer_user_id or '',
                'selections': json.loads(m.selections_json) if m.selections_json else {},
                'joined_at': m.joined_at,
            })

        return JsonResponse({'success': True, 'groups': [
            _group_dict(g, members_by_group.get(g.id, [])) for g in groups
        ]})


@fluxer_login_required
@require_http_methods(['DELETE'])
def api_fluxer_member_lfg_group_delete(request, guild_id, group_id):
    """DELETE own LFG group (creator only)."""
    guild_id = guild_id.strip()
    group_id = safe_int(group_id, default=0, min_val=1)
    if not group_id:
        return JsonResponse({'error': 'Invalid group'}, status=400)

    web_user = request.web_user
    fluxer_id = request.fluxer_id or ''

    with get_db_session() as db:
        group = db.query(WebFluxerLfgGroup).filter_by(id=group_id, guild_id=guild_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)

        # Check ownership: match by web_user_id OR fluxer creator id
        is_owner = False
        if web_user and group.creator_web_user_id and group.creator_web_user_id == web_user.id:
            is_owner = True
        if not is_owner and fluxer_id:
            creator_member = db.query(WebFluxerLfgMember).filter_by(
                group_id=group_id, is_creator=1
            ).filter(WebFluxerLfgMember.fluxer_user_id == fluxer_id).first()
            if creator_member:
                is_owner = True
        if not is_owner:
            return JsonResponse({'error': 'Only the group creator can delete this group'}, status=403)

        ran = group.status == 'full' or (group.current_size or 1) > 1
        creator_web_user_id = group.creator_web_user_id
        group.status = 'closed'
        db.commit()

    # Award legacy if Fluxer group actually ran
    if ran and creator_web_user_id:
        try:
            from .helpers import award_legacy
            award_legacy(creator_web_user_id, 'lfg_completed', source='fluxer', ref_id=f"fluxer_lfg_done_{group_id}")
        except Exception as e:
            logger.warning(f"[LFG] Failed to award legacy for Fluxer completion on group {group_id}: {e}")

    return JsonResponse({'success': True})


@fluxer_login_required
@require_http_methods(['POST'])
def api_fluxer_member_lfg_kick(request, guild_id, group_id, member_id):
    """POST kick a member (leader or co-leader; co-leader cannot kick the leader)."""
    guild_id = guild_id.strip()
    group_id = safe_int(group_id, default=0, min_val=1)
    member_id = safe_int(member_id, default=0, min_val=1)
    if not group_id or not member_id:
        return JsonResponse({'error': 'Invalid group or member'}, status=400)

    now = int(time.time())

    with get_db_session() as db:
        group = db.query(WebFluxerLfgGroup).filter_by(id=group_id, guild_id=guild_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)

        requester_q = db.query(WebFluxerLfgMember).filter(
            WebFluxerLfgMember.group_id == group_id,
            WebFluxerLfgMember.left_at.is_(None),
        )
        requester = _lfg_member_filter(requester_q, request).first()
        if not requester:
            return JsonResponse({'error': 'You are not in this group'}, status=403)
        is_leader = bool(requester.is_creator)
        is_co_leader = (requester.role or '') == 'co_leader'
        if not is_leader and not is_co_leader:
            return JsonResponse({'error': 'Only leaders and co-leaders can kick members'}, status=403)

        target = db.query(WebFluxerLfgMember).filter_by(
            id=member_id, group_id=group_id
        ).filter(WebFluxerLfgMember.left_at.is_(None)).first()
        if not target:
            return JsonResponse({'error': 'Member not found'}, status=404)
        if _lfg_is_me(target, request):
            return JsonResponse({'error': 'Cannot kick yourself'}, status=400)
        if target.is_creator and not is_leader:
            return JsonResponse({'error': 'Co-leaders cannot kick the group leader'}, status=403)

        target.left_at = now
        group.current_size = max(0, (group.current_size or 1) - 1)
        if group.status == 'full':
            group.status = 'open'
        db.commit()

    return JsonResponse({'success': True})


@fluxer_login_required
@require_http_methods(['POST'])
def api_fluxer_member_lfg_ban(request, guild_id, group_id, member_id):
    """POST ban a member from LFG in this guild (leader only; co-leaders cannot ban)."""
    guild_id = guild_id.strip()
    group_id = safe_int(group_id, default=0, min_val=1)
    member_id = safe_int(member_id, default=0, min_val=1)
    if not group_id or not member_id:
        return JsonResponse({'error': 'Invalid group or member'}, status=400)

    now = int(time.time())

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        data = {}
    from .helpers import sanitize_text
    ban_reason = sanitize_text(data.get('reason', '') or '').strip()[:200] or 'Banned from LFG group by group leader'

    with get_db_session() as db:
        group = db.query(WebFluxerLfgGroup).filter_by(id=group_id, guild_id=guild_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)

        requester_q = db.query(WebFluxerLfgMember).filter(
            WebFluxerLfgMember.group_id == group_id,
            WebFluxerLfgMember.left_at.is_(None),
        )
        requester = _lfg_member_filter(requester_q, request).first()
        if not requester or not requester.is_creator:
            return JsonResponse({'error': 'Only the group leader can ban members'}, status=403)

        target = db.query(WebFluxerLfgMember).filter_by(
            id=member_id, group_id=group_id
        ).filter(WebFluxerLfgMember.left_at.is_(None)).first()
        if not target:
            return JsonResponse({'error': 'Member not found'}, status=404)
        if _lfg_is_me(target, request):
            return JsonResponse({'error': 'Cannot ban yourself'}, status=400)

        # Prefer the target's own fluxer_user_id; fall back to resolving via web_user
        target_fluxer_id = target.fluxer_user_id or None
        if not target_fluxer_id and target.web_user_id:
            from .models import WebUser
            target_wu = db.query(WebUser).filter_by(id=target.web_user_id).first()
            if target_wu:
                target_fluxer_id = target_wu.fluxer_id

        target.left_at = now
        group.current_size = max(0, (group.current_size or 1) - 1)
        if group.status == 'full':
            group.status = 'open'

        if target_fluxer_id:
            from .models import WebFluxerLfgMemberStats
            stats = db.query(WebFluxerLfgMemberStats).filter_by(
                guild_id=guild_id, fluxer_user_id=str(target_fluxer_id)
            ).first()
            if stats:
                stats.is_blacklisted = 1
                stats.blacklist_reason = ban_reason
                stats.blacklisted_at = now
                stats.updated_at = now
            else:
                db.add(WebFluxerLfgMemberStats(
                    guild_id=guild_id,
                    fluxer_user_id=str(target_fluxer_id),
                    is_blacklisted=1,
                    blacklist_reason=ban_reason,
                    blacklisted_at=now,
                    updated_at=now,
                    reliability_score=100,
                ))

        db.commit()

    return JsonResponse({'success': True})


@fluxer_login_required
@require_http_methods(['POST'])
def api_fluxer_member_lfg_kick(request, guild_id, group_id, member_id):
    """POST kick a member (leader or co-leader; co-leader cannot kick the leader)."""
    guild_id = guild_id.strip()
    group_id = safe_int(group_id, default=0, min_val=1)
    member_id = safe_int(member_id, default=0, min_val=1)
    if not group_id or not member_id:
        return JsonResponse({'error': 'Invalid group or member'}, status=400)

    now = int(time.time())

    with get_db_session() as db:
        group = db.query(WebFluxerLfgGroup).filter_by(id=group_id, guild_id=guild_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)

        requester_q = db.query(WebFluxerLfgMember).filter(
            WebFluxerLfgMember.group_id == group_id,
            WebFluxerLfgMember.left_at.is_(None),
        )
        requester = _lfg_member_filter(requester_q, request).first()
        if not requester:
            return JsonResponse({'error': 'You are not in this group'}, status=403)
        is_leader = bool(requester.is_creator)
        is_co_leader = (requester.role or '') == 'co_leader'
        if not is_leader and not is_co_leader:
            return JsonResponse({'error': 'Only leaders and co-leaders can kick members'}, status=403)

        target = db.query(WebFluxerLfgMember).filter_by(
            id=member_id, group_id=group_id
        ).filter(WebFluxerLfgMember.left_at.is_(None)).first()
        if not target:
            return JsonResponse({'error': 'Member not found'}, status=404)
        if _lfg_is_me(target, request):
            return JsonResponse({'error': 'Cannot kick yourself'}, status=400)
        if target.is_creator and not is_leader:
            return JsonResponse({'error': 'Co-leaders cannot kick the group leader'}, status=403)

        target.left_at = now
        group.current_size = max(0, (group.current_size or 1) - 1)
        if group.status == 'full':
            group.status = 'open'
        db.commit()

    return JsonResponse({'success': True})


@fluxer_login_required
@require_http_methods(['POST'])
def api_fluxer_member_lfg_ban(request, guild_id, group_id, member_id):
    """POST ban a member from LFG in this guild (leader only; co-leaders cannot ban)."""
    guild_id = guild_id.strip()
    group_id = safe_int(group_id, default=0, min_val=1)
    member_id = safe_int(member_id, default=0, min_val=1)
    if not group_id or not member_id:
        return JsonResponse({'error': 'Invalid group or member'}, status=400)

    now = int(time.time())

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        data = {}
    from .helpers import sanitize_text
    ban_reason = sanitize_text(data.get('reason', '') or '').strip()[:200] or 'Banned from LFG group by group leader'

    with get_db_session() as db:
        group = db.query(WebFluxerLfgGroup).filter_by(id=group_id, guild_id=guild_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)

        requester_q = db.query(WebFluxerLfgMember).filter(
            WebFluxerLfgMember.group_id == group_id,
            WebFluxerLfgMember.left_at.is_(None),
        )
        requester = _lfg_member_filter(requester_q, request).first()
        if not requester or not requester.is_creator:
            return JsonResponse({'error': 'Only the group leader can ban members'}, status=403)

        target = db.query(WebFluxerLfgMember).filter_by(
            id=member_id, group_id=group_id
        ).filter(WebFluxerLfgMember.left_at.is_(None)).first()
        if not target:
            return JsonResponse({'error': 'Member not found'}, status=404)
        if _lfg_is_me(target, request):
            return JsonResponse({'error': 'Cannot ban yourself'}, status=400)

        # Prefer the target's own fluxer_user_id; fall back to resolving via web_user
        target_fluxer_id = target.fluxer_user_id or None
        if not target_fluxer_id and target.web_user_id:
            from .models import WebUser
            target_wu = db.query(WebUser).filter_by(id=target.web_user_id).first()
            if target_wu:
                target_fluxer_id = target_wu.fluxer_id

        target.left_at = now
        group.current_size = max(0, (group.current_size or 1) - 1)
        if group.status == 'full':
            group.status = 'open'

        if target_fluxer_id:
            from .models import WebFluxerLfgMemberStats
            stats = db.query(WebFluxerLfgMemberStats).filter_by(
                guild_id=guild_id, fluxer_user_id=str(target_fluxer_id)
            ).first()
            if stats:
                stats.is_blacklisted = 1
                stats.blacklist_reason = ban_reason
                stats.blacklisted_at = now
                stats.updated_at = now
            else:
                db.add(WebFluxerLfgMemberStats(
                    guild_id=guild_id,
                    fluxer_user_id=str(target_fluxer_id),
                    is_blacklisted=1,
                    blacklist_reason=ban_reason,
                    blacklisted_at=now,
                    updated_at=now,
                    reliability_score=100,
                ))

        db.commit()

    return JsonResponse({'success': True})


# =============================================================================
# FLUXER GUILD FLAIR STORE - BUY / EQUIP / UNEQUIP
# =============================================================================

def _queue_guild_flair_role_update(web_user_id: int, action: str, flair_emoji: str | None, flair_name: str | None):
    """Queue a flair role sync for both Fluxer and Discord bots."""
    try:
        from .models import WebFluxerRoleUpdate, WebDiscordPendingRoleUpdate
        now = int(time.time())
        with get_db_session() as db:
            db.add(WebFluxerRoleUpdate(
                web_user_id=web_user_id,
                action=action,
                flair_emoji=flair_emoji,
                flair_name=flair_name,
                created_at=now,
            ))
            db.add(WebDiscordPendingRoleUpdate(
                web_user_id=web_user_id,
                action=action,
                flair_emoji=flair_emoji,
                flair_name=flair_name,
                created_at=now,
            ))
            db.commit()
    except Exception as exc:
        logger.warning(f'_queue_guild_flair_role_update: failed for user {web_user_id}: {exc}')


@web_verified_required
@add_web_user_context
@require_http_methods(['POST'])
def api_fluxer_guild_flair_buy(request, guild_id, flair_id):
    """Buy a guild flair with Hero Points."""
    from .models import WebFluxerGuildFlair, WebFluxerMemberFlair, WebUser, WebHeroPointEvent
    guild_id = guild_id.strip()
    web_user_id = request.web_user.id

    with get_db_session() as db:
        flair = db.query(WebFluxerGuildFlair).filter_by(
            id=flair_id, guild_id=guild_id, enabled=1
        ).first()
        if not flair:
            return JsonResponse({'error': 'Flair not found'}, status=404)
        if flair.admin_only:
            return JsonResponse({'error': 'This flair can only be assigned by an admin'}, status=403)

        already = db.query(WebFluxerMemberFlair).filter_by(
            guild_id=guild_id, web_user_id=web_user_id, guild_flair_id=flair_id
        ).first()
        if already:
            return JsonResponse({'error': 'You already own this flair'}, status=400)

        cost = flair.hp_cost or 0
        user = db.query(WebUser).filter_by(id=web_user_id).with_for_update().first()
        if not user:
            return JsonResponse({'error': 'User not found'}, status=404)
        if (user.hero_points or 0) < cost:
            return JsonResponse({'error': f'Not enough Hero Points (need {cost}, have {user.hero_points or 0})'}, status=400)

        now = int(time.time())
        if cost > 0:
            user.hero_points = (user.hero_points or 0) - cost
            db.add(WebHeroPointEvent(
                user_id=user.id,
                action_type='guild_flair_purchase',
                points=-cost,
                source='fluxer_store',
                ref_id=f'gf_{flair_id}',
                created_at=now,
            ))
        db.add(WebFluxerMemberFlair(
            guild_id=guild_id,
            web_user_id=web_user_id,
            guild_flair_id=flair_id,
            equipped=0,
            bought_at=now,
        ))
        db.commit()

    return JsonResponse({'success': True, 'hero_points': user.hero_points})


@web_verified_required
@add_web_user_context
@require_http_methods(['POST'])
def api_fluxer_guild_flair_equip(request, guild_id, flair_id):
    """Equip a guild flair the member owns. Unequips all others in this guild."""
    from .models import WebFluxerGuildFlair, WebFluxerMemberFlair, WebUser
    guild_id = guild_id.strip()
    web_user_id = request.web_user.id

    with get_db_session() as db:
        owned = db.query(WebFluxerMemberFlair).filter_by(
            guild_id=guild_id, web_user_id=web_user_id, guild_flair_id=flair_id
        ).first()
        if not owned:
            return JsonResponse({'error': 'You do not own this flair'}, status=403)

        flair = db.query(WebFluxerGuildFlair).filter_by(id=flair_id).first()

        # Unequip all in this guild, then equip this one
        db.query(WebFluxerMemberFlair).filter_by(
            guild_id=guild_id, web_user_id=web_user_id, equipped=1
        ).update({'equipped': 0}, synchronize_session=False)
        owned.equipped = 1
        db.commit()

    flair_emoji = flair.emoji if flair else ''
    flair_name = flair.flair_name if flair else ''
    _queue_guild_flair_role_update(web_user_id, 'set_flair', flair_emoji, flair_name)

    return JsonResponse({'success': True, 'equipped_flair_id': flair_id})


@web_verified_required
@add_web_user_context
@require_http_methods(['POST'])
def api_fluxer_guild_flair_unequip(request, guild_id, flair_id):
    """Unequip a guild flair."""
    from .models import WebFluxerMemberFlair
    guild_id = guild_id.strip()
    web_user_id = request.web_user.id

    with get_db_session() as db:
        owned = db.query(WebFluxerMemberFlair).filter_by(
            guild_id=guild_id, web_user_id=web_user_id, guild_flair_id=flair_id
        ).first()
        if not owned:
            return JsonResponse({'error': 'You do not own this flair'}, status=403)

        db.query(WebFluxerMemberFlair).filter_by(
            guild_id=guild_id, web_user_id=web_user_id
        ).update({'equipped': 0}, synchronize_session=False)
        db.commit()

    _queue_guild_flair_role_update(web_user_id, 'clear_flair', None, None)
    return JsonResponse({'success': True, 'equipped_flair_id': None})


# ---------------------------------------------------------------------------
# Legacy Nominations
# ---------------------------------------------------------------------------

NOMINATION_CATEGORIES = [
    # Community-wide
    {'key': 'community',  'label': 'Most Helpful',        'icon': 'fas fa-globe',       'color': 'text-yellow-400',  'points': 15, 'desc': 'Went above and beyond for the community'},
    {'key': 'lfg_host',   'label': 'Best LFG Host',       'icon': 'fas fa-users',       'color': 'text-cyan-400',    'points': 12, 'desc': 'Ran the best groups and kept people coming back'},
    {'key': 'build',      'label': 'Most Creative Build',  'icon': 'fas fa-hammer',      'color': 'text-lime-400',    'points': 12, 'desc': 'Built something that made everyone stop and look'},
    # Per-server
    {'key': '7dtd',       'label': 'SYNAPSE MVP',          'icon': 'fas fa-skull',       'color': 'text-orange-400',  'points': 10, 'desc': 'Survived, helped, and led through Project SYNAPSE'},
    {'key': 'valheim',    'label': 'Valheim Wanderer',      'icon': 'fas fa-snowflake',   'color': 'text-blue-400',    'points': 10, 'desc': 'Explored, built, and kept the Norse spirit alive'},
    {'key': 'minecraft',  'label': 'Minecraft Builder',     'icon': 'fas fa-cube',        'color': 'text-green-400',   'points': 10, 'desc': 'Created something worth visiting on the server'},
    {'key': 'dayz',       'label': 'DayZ Survivor',         'icon': 'fas fa-biohazard',   'color': 'text-red-400',     'points': 10, 'desc': 'Helped others stay alive in the hardest game we run'},
    {'key': 'palworld',   'label': 'Palworld Tamer',        'icon': 'fas fa-dragon',      'color': 'text-emerald-400', 'points': 10, 'desc': 'Best Pal builds, trades, and server contributions'},
]


@web_verified_required
@add_web_user_context
def legacy_nominate(request):
    """Nomination submission page at legacy/nominate/."""
    from .models import WebUser, WebLegacyNomination
    import datetime

    now = int(time.time())
    month_year = datetime.datetime.utcnow().strftime('%Y-%m')
    # Voting window: 26th onward - nominations closed
    day_of_month = datetime.datetime.utcnow().day
    nominations_open = day_of_month <= 25

    # Load this user's existing nominations this month (with nominated usernames)
    my_nominations = {}
    with get_db_session() as db:
        rows = db.query(WebLegacyNomination).filter_by(
            month_year=month_year,
            nominated_by_web_user_id=request.web_user.id,
        ).all()
        user_ids = [r.nominated_user_id for r in rows]
        username_map = {}
        if user_ids:
            users = db.query(WebUser).filter(WebUser.id.in_(user_ids)).all()
            username_map = {u.id: u.username for u in users}
        for row in rows:
            my_nominations[row.category] = {
                'username': username_map.get(row.nominated_user_id, ''),
                'reason': row.reason or '',
            }

    return render(request, 'questlog_web/legacy_nominate.html', {
        'web_user': request.web_user,
        'active_page': 'legacy',
        'categories': NOMINATION_CATEGORIES,
        'my_nominations_json': json.dumps(my_nominations),
        'month_year': month_year,
        'nominations_open': nominations_open,
    })


@web_verified_required
@require_http_methods(['POST'])
def api_legacy_nominate(request):
    """POST api/legacy/nominate/ - submit or update a nomination."""
    from .models import WebUser, WebLegacyNomination
    import datetime

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    category = (data.get('category') or '').strip()
    nominated_username = (data.get('username') or '').strip()
    reason = sanitize_text((data.get('reason') or '').strip())[:500]

    valid_keys = {c['key'] for c in NOMINATION_CATEGORIES}
    if category not in valid_keys:
        return JsonResponse({'error': 'Invalid category'}, status=400)
    if not nominated_username:
        return JsonResponse({'error': 'Username required'}, status=400)

    now = int(time.time())
    month_year = datetime.datetime.utcnow().strftime('%Y-%m')
    day_of_month = datetime.datetime.utcnow().day
    if day_of_month > 25:
        return JsonResponse({'error': 'Nominations are closed for this month'}, status=400)

    with get_db_session() as db:
        # Resolve nominated user
        nominated = db.query(WebUser).filter_by(username=nominated_username).first()
        if not nominated or nominated.is_banned or not nominated.email_verified:
            return JsonResponse({'error': 'User not found'}, status=404)
        if nominated.id == request.web_user.id:
            return JsonResponse({'error': 'You cannot nominate yourself'}, status=400)

        # Upsert: one nomination per nominator per category per month
        existing = db.query(WebLegacyNomination).filter_by(
            month_year=month_year,
            category=category,
            nominated_by_web_user_id=request.web_user.id,
        ).first()

        if existing:
            existing.nominated_user_id = nominated.id
            existing.reason = reason
            existing.updated_at = now
        else:
            db.add(WebLegacyNomination(
                month_year=month_year,
                category=category,
                nominated_user_id=nominated.id,
                nominated_by_web_user_id=request.web_user.id,
                platform='web',
                reason=reason,
                created_at=now,
                updated_at=now,
            ))
        db.commit()

    return JsonResponse({'success': True, 'month_year': month_year, 'category': category})


@require_http_methods(['POST'])
def api_internal_close_nominations(request):
    """POST api/internal/close-nominations/ - called by cron at month end.
    Tallies votes, picks winners per category, awards Legacy + notification.
    Secured by BOT_API_SECRET header.
    """
    from .models import WebUser, WebLegacyNomination, WebNotification
    from .helpers import award_legacy, grant_flair_award
    import datetime
    from django.conf import settings as django_settings

    import hmac as _hmac
    secret = getattr(django_settings, 'BOT_INTERNAL_SECRET', '')
    provided = request.META.get('HTTP_X_BOT_SECRET', '')
    if not secret or not _hmac.compare_digest(provided, secret):
        return JsonResponse({'error': 'Unauthorized'}, status=403)

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, AttributeError):
        data = {}

    # Default: close the previous month if called on 1st, else current month
    now_dt = datetime.datetime.utcnow()
    month_year = data.get('month_year') or now_dt.strftime('%Y-%m')

    results = []
    cat_points = {c['key']: c['points'] for c in NOMINATION_CATEGORIES}

    with get_db_session() as db:
        for cat in cat_points:
            # Tally: count nominations per nominated_user for this category/month
            rows = db.execute(
                text(
                    "SELECT nominated_user_id, COUNT(*) as cnt "
                    "FROM web_legacy_nominations "
                    "WHERE month_year = :my AND category = :cat AND awarded = 0 "
                    "GROUP BY nominated_user_id ORDER BY cnt DESC LIMIT 1"
                ),
                {'my': month_year, 'cat': cat}
            ).fetchone()

            if not rows:
                results.append({'category': cat, 'winner': None})
                continue

            winner_id = rows[0]
            now = int(time.time())

            # Mark all nominations in this category as awarded
            db.execute(
                text(
                    "UPDATE web_legacy_nominations SET awarded = 1, updated_at = :now "
                    "WHERE month_year = :my AND category = :cat"
                ),
                {'now': now, 'my': month_year, 'cat': cat}
            )

            # Create winner notification
            cat_label = next((c['label'] for c in NOMINATION_CATEGORIES if c['key'] == cat), cat)
            db.add(WebNotification(
                user_id=winner_id,
                notif_type='legacy_award',
                message=f'You won {cat_label} for {month_year}! +{cat_points[cat]} Legacy awarded.',
                created_at=now,
                is_read=0,
            ))
            db.commit()

            results.append({'category': cat, 'winner_id': winner_id})

        # Award Legacy outside the session loop to avoid DetachedInstanceError
    for r in results:
        if r.get('winner_id'):
            award_legacy(
                r['winner_id'],
                'most_helpful_vote',
                source='web',
                ref_id=f"{month_year}:{r['category']}",
            )
            grant_flair_award(r['winner_id'], r['category'], month_year)

    return JsonResponse({'success': True, 'month_year': month_year, 'results': results})


@add_web_user_context
def steamquest(request):
    """SteamQuest - random game picker from the user's Steam library."""
    web_user = request.web_user
    has_steam = bool(web_user and web_user.steam_id)
    return render(request, 'questlog_web/steamquest.html', {
        'web_user': web_user,
        'active_page': 'steamquest',
        'has_steam': has_steam,
    })


_STEAMQUEST_INTERACTIONS = {
    'filter_changed',
    'library_load_failed',
    'library_loaded',
    'lfg_started',
    'link_prompt_opened',
    'pick_requested',
    'result_accepted',
    'result_shown',
    'status_save_failed',
    'steam_opened',
    'tag_sync_requested',
}
_STEAMQUEST_CONTEXTS = {
    'backlog',
    'feature',
    'genre',
    'library',
    'list',
    'lfg',
    'none',
    'playing',
    'random',
    'search',
    'steam',
    'theme',
}


@api_login_required
@require_http_methods(['POST'])
@ratelimit(key='ip', rate='240/h', block=True)
def api_steamquest_interaction(request):
    """Record allowlisted SteamQuest outcomes without storing free-form input."""
    try:
        payload = json.loads(request.body or b'{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    event_name = str(payload.get('event') or '').strip()
    context = str(payload.get('context') or 'none').strip().lower()
    if event_name not in _STEAMQUEST_INTERACTIONS:
        return JsonResponse({'error': 'Unsupported event'}, status=400)
    if context not in _STEAMQUEST_CONTEXTS:
        context = 'none'
    from app.pageview_middleware import record_product_interaction
    record_product_interaction(
        event_name,
        user_id=request.web_user.id,
        context=context,
        source='steamquest',
    )
    return JsonResponse({'success': True})


@add_web_user_context
@require_http_methods(['GET'])
@ratelimit(key='ip', rate='30/m', block=True)
def api_steamquest_library(request):
    """GET /ql/api/steamquest/library/ - fetch + cache user's Steam owned games."""
    from .helpers import STEAM_API_KEY
    from .steam_auth import SteamAPIError, get_steam_owned_games
    from django.core.cache import cache

    def private_json(payload, *, status=200):
        response = JsonResponse(payload, status=status)
        # A Steam library is account data. Never let a browser or shared edge
        # cache retain it, even though QuestLog's server-side cache is scoped
        # to the linked Steam identity.
        response['Cache-Control'] = 'private, no-store'
        response['Vary'] = 'Cookie'
        return response

    web_user = request.web_user
    if not web_user or not web_user.steam_id:
        return private_json({
            'ok': False,
            'error': 'Steam account not linked. Link Steam in your settings.',
        }, status=400)

    cache_key = f'steamquest_library_{web_user.steam_id}'
    stale_cache_key = f'{cache_key}_stale'
    cached = cache.get(cache_key)
    if cached is not None:
        return private_json({'ok': True, 'games': cached, 'cached': True})

    try:
        games = get_steam_owned_games(
            web_user.steam_id,
            STEAM_API_KEY,
            include_free=True,
            raise_on_error=True,
        )
    except SteamAPIError as exc:
        stale_games = cache.get(stale_cache_key)
        if stale_games is not None:
            return private_json({
                'ok': True,
                'games': stale_games,
                'cached': True,
                'stale': True,
                'notice': 'Steam is temporarily unavailable. Showing your last synced library.',
            })

        if exc.kind in {'credentials_rejected', 'not_configured'}:
            error = (
                'Steam library sync is temporarily unavailable on QuestLog. '
                'Your linked Steam account is okay; reconnecting it is not required.'
            )
        elif exc.kind == 'rate_limited':
            error = 'Steam is receiving too many requests right now. Please try again in a few minutes.'
        else:
            error = 'Steam could not be reached securely. Please try again shortly.'
        return private_json({
            'ok': False,
            'error': error,
            'error_code': exc.kind,
        }, status=503)

    cache.set(cache_key, games, 600)
    cache.set(stale_cache_key, games, 86400)
    return private_json({'ok': True, 'games': games, 'cached': False})


@add_web_user_context
@require_http_methods(['GET'])
@ratelimit(key='ip', rate='60/m', block=True)
def api_steamquest_game_detail(request, app_id):
    """GET /ql/api/steamquest/game/<app_id>/ - on-demand rich game data from Steam store."""
    import requests as http_requests
    from .helpers import STEAM_API_KEY
    from django.core.cache import cache

    app_id = int(app_id)
    cache_key = f'steamquest_detail_{app_id}'
    cached = cache.get(cache_key)
    if cached is not None:
        return JsonResponse({'ok': True, **cached})

    result = {}
    try:
        # Store details: description, genres, categories, screenshots, movies, metacritic
        resp = http_requests.get(
            f'https://store.steampowered.com/api/appdetails?appids={app_id}&cc=us&l=en',
            headers={'User-Agent': 'Mozilla/5.0'}, timeout=10
        )
        data = resp.json().get(str(app_id), {}).get('data', {})

        cats = {c['id'] for c in data.get('categories', [])}
        genres = [g['description'] for g in data.get('genres', [])]
        genre_ids = [int(g['id']) for g in data.get('genres', []) if 'id' in g]
        # Steam community tag IDs (dict of tagid -> vote_count, keys are strings)
        raw_tags = data.get('tags', {})
        steam_tag_ids = [int(k) for k in raw_tags.keys()] if isinstance(raw_tags, dict) else []

        result = {
            'name': data.get('name', ''),
            'short_description': data.get('short_description', ''),
            'header_image': data.get('header_image', ''),
            'background': data.get('background', ''),
            'capsule_image': data.get('capsule_imagev5', data.get('capsule_image', '')),
            'genres': genres,
            'genre_ids': genre_ids,
            'steam_tag_ids': steam_tag_ids,
            'developers': data.get('developers', []),
            'publishers': data.get('publishers', []),
            'release_date': data.get('release_date', {}).get('date', ''),
            'metacritic_score': data.get('metacritic', {}).get('score'),
            'metacritic_url': data.get('metacritic', {}).get('url'),
            'recommendations': data.get('recommendations', {}).get('total'),
            'achievements_total': data.get('achievements', {}).get('total', 0),
            'is_free': data.get('is_free', False),
            'website': data.get('website', ''),
            # Feature flags from categories
            'has_singleplayer':    2  in cats,
            'has_multiplayer':     bool(cats & {1, 9, 36, 37, 38, 39}),
            'has_co_op':           bool(cats & {9, 38, 39}),
            'has_local_multiplayer': bool(cats & {24, 37, 39}),
            'has_controller':      28 in cats or 33 in cats or 18 in cats,
            'has_full_controller': 28 in cats,
            'has_trading_cards':   29 in cats,
            'has_cloud':           23 in cats,
            'has_workshop':        30 in cats,
            'has_achievements':    22 in cats,
            'has_remote_play':     bool(cats & {41, 42, 43, 44}),
            # Media
            'screenshots': [s['path_full'] for s in data.get('screenshots', [])[:8]],
            'movies': [
                {
                    'name': m.get('name', ''),
                    'thumbnail': m.get('thumbnail', ''),
                    'mp4': m.get('mp4', {}).get('max') or m.get('mp4', {}).get('480'),
                    'webm': m.get('webm', {}).get('max') or m.get('webm', {}).get('480'),
                }
                for m in data.get('movies', [])[:3]
            ],
        }
    except Exception as e:
        logger.warning(f'SteamQuest appdetails failed for {app_id}: {e}')

    # Review score (separate endpoint - more accurate)
    try:
        rev = http_requests.get(
            f'https://store.steampowered.com/appreviews/{app_id}?json=1&num_per_page=0&language=all',
            headers={'User-Agent': 'Mozilla/5.0'}, timeout=6
        ).json()
        qs = rev.get('query_summary', {})
        result['review_score_desc'] = qs.get('review_score_desc', '')
        result['review_score']      = qs.get('review_score', 0)
        result['reviews_positive']  = qs.get('total_positive', 0)
        result['reviews_total']     = qs.get('total_reviews', 0)
        if result['reviews_total'] > 0:
            result['review_pct'] = round(result['reviews_positive'] / result['reviews_total'] * 100)
        else:
            result['review_pct'] = None
    except Exception as e:
        logger.warning(f'SteamQuest reviews failed for {app_id}: {e}')

    # Per-user achievements if Steam ID available
    web_user = getattr(request, 'web_user', None)
    if web_user and web_user.steam_id and result.get('has_achievements'):
        try:
            ach_resp = steam_api_get(
                f'https://api.steampowered.com/ISteamUserStats/GetPlayerAchievements/v1/',
                STEAM_API_KEY,
                params={'steamid': web_user.steam_id, 'appid': app_id},
                timeout=6
            ).json()
            achievements = ach_resp.get('playerstats', {}).get('achievements', [])
            earned = sum(1 for a in achievements if a.get('achieved'))
            result['user_achievements_earned'] = earned
            result['user_achievements_total']  = len(achievements)
        except Exception:
            pass

    cache.set(cache_key, result, 3600)  # 1hr cache - game data rarely changes
    return JsonResponse({'ok': True, **result})


@add_web_user_context
@require_http_methods(['GET'])
def api_steamquest_tag_filter(request):
    """GET /ql/api/steamquest/tag/?tag_name=battle+royale
    Returns app IDs from local web_steam_app_tags table that have this tag.
    Client intersects with owned library for genre/theme filtering."""
    from django.core.cache import cache
    from sqlalchemy import text as sa_text

    tag_name = request.GET.get('tag_name', '').strip().lower()
    if not tag_name or len(tag_name) > 100:
        return JsonResponse({'ok': False, 'error': 'Invalid tag_name'}, status=400)

    cache_key = f'sqtag_{tag_name}'
    cached = cache.get(cache_key)
    if cached is not None:
        return JsonResponse({'ok': True, 'app_ids': cached, 'source': 'cache'})

    with get_db_session() as db:
        rows = db.execute(
            sa_text('SELECT app_id FROM web_steam_app_tags WHERE tag_name = :tag'),
            {'tag': tag_name}
        ).fetchall()
    app_ids = [r[0] for r in rows]
    cache.set(cache_key, app_ids, 1800)  # 30min cache
    return JsonResponse({'ok': True, 'app_ids': app_ids, 'count': len(app_ids)})


@api_login_required
@require_http_methods(['POST'])
@ratelimit(key='ip', rate='2/m', block=True)
def api_steamquest_sync_tags(request):
    """POST /ql/api/steamquest/sync-tags/
    Fetches SteamSpy tags for all app_ids in the current user's library
    that aren't already in web_steam_app_tags. Runs in background thread."""
    import threading
    import requests as http_requests
    from django.core.cache import cache
    from sqlalchemy import text as sa_text
    from .helpers import STEAM_API_KEY
    from .steam_auth import get_steam_owned_games

    web_user = request.web_user
    if not web_user or not web_user.steam_id:
        return JsonResponse({'ok': True, 'queued': 0})

    sync_lock_key = f'steamquest_tag_sync_lock_{web_user.steam_id}'
    if not cache.add(sync_lock_key, True, 21600):
        return JsonResponse({'ok': True, 'queued': 0, 'msg': 'recently queued'})

    # Use cached library if available, else fetch
    cache_key = f'steamquest_library_{web_user.steam_id}'
    games = cache.get(cache_key)
    if not games:
        games = get_steam_owned_games(web_user.steam_id, STEAM_API_KEY, include_free=True) or []

    all_ids = [int(g['app_id']) for g in games if g.get('app_id')]
    if not all_ids:
        return JsonResponse({'ok': True, 'queued': 0})

    # Find which ones aren't synced yet
    placeholders = ','.join(str(aid) for aid in all_ids)
    with get_db_session() as db:
        synced = {r[0] for r in db.execute(
            sa_text(f'SELECT DISTINCT app_id FROM web_steam_app_tags WHERE app_id IN ({placeholders})')
        ).fetchall()}
    # Keep a request-triggered refresh bounded. The management command handles
    # full-catalog refreshes; later page visits continue the remaining apps.
    to_sync = [aid for aid in all_ids if aid not in synced][:200]

    if not to_sync:
        return JsonResponse({'ok': True, 'queued': 0, 'msg': 'all synced'})

    def sync_worker(app_ids):
        from concurrent.futures import ThreadPoolExecutor, as_completed as asc
        now = int(time.time())

        def fetch(aid):
            try:
                r = http_requests.get(
                    f'https://steamspy.com/api.php?request=appdetails&appid={aid}',
                    headers={'User-Agent': 'Mozilla/5.0'}, timeout=6
                ).json()
                tags = r.get('tags', {})
                return aid, [t.lower() for t in tags.keys()] if isinstance(tags, dict) and tags else None
            except Exception:
                return aid, None

        for i in range(0, len(app_ids), 20):
            batch = app_ids[i:i + 20]
            with ThreadPoolExecutor(max_workers=20) as ex:
                for fut in asc({ex.submit(fetch, aid): aid for aid in batch}):
                    aid, tags = fut.result()
                    if tags:
                        try:
                            with get_db_session() as db:
                                for tag in tags:
                                    db.execute(sa_text(
                                        'INSERT IGNORE INTO web_steam_app_tags (app_id, tag_name, synced_at) '
                                        'VALUES (:app_id, :tag, :now)'
                                    ), {'app_id': aid, 'tag': tag, 'now': now})
                                db.commit()
                        except Exception:
                            pass
            if i + 20 < len(app_ids):
                time.sleep(0.5)

    threading.Thread(target=sync_worker, args=(to_sync,), daemon=True).start()
    return JsonResponse({'ok': True, 'queued': len(to_sync)})


@add_web_user_context
@require_http_methods(['GET'])
@ratelimit(key='ip', rate='30/m', block=True)
def api_steamquest_who_owns(request):
    """GET /ql/api/steamquest/who-owns/?app_id=X
    Returns list of QuestLog members who have opted in to library sharing and own this game.
    Only checks users who have share_steam_library=True. Uses cached libraries where available.
    """
    from .helpers import STEAM_API_KEY
    from .steam_auth import get_steam_owned_games
    from .models import WebUser
    from django.core.cache import cache

    web_user = request.web_user
    if not web_user:
        return JsonResponse({'ok': False, 'error': 'Login required'}, status=401)

    app_id_str = request.GET.get('app_id', '').strip()
    if not app_id_str or not app_id_str.isdigit():
        return JsonResponse({'ok': False, 'error': 'Invalid app_id'}, status=400)
    app_id = int(app_id_str)

    # Find all opted-in users with Steam linked, excluding self
    with get_db_session() as db:
        candidates = db.query(
            WebUser.id, WebUser.steam_id, WebUser.username,
            WebUser.avatar_url, WebUser.steam_username
        ).filter(
            WebUser.share_steam_library == True,
            WebUser.steam_id.isnot(None),
            WebUser.steam_id != '',
            WebUser.is_banned == False,
            WebUser.is_disabled == False,
            WebUser.is_hidden == False,
        ).limit(100).all()

    if not candidates:
        return JsonResponse({'ok': True, 'owners': []})

    owners = []
    for u in candidates:
        cache_key = f'steamquest_library_{u.steam_id}'
        library = cache.get(cache_key)
        if library is None:
            # Fetch and cache their library (10 min)
            library = get_steam_owned_games(u.steam_id, STEAM_API_KEY, include_free=True)
            if library:
                cache.set(cache_key, library, 600)
            else:
                continue

        if any(g['app_id'] == app_id for g in library):
            playtime = next((g['playtime_hours'] for g in library if g['app_id'] == app_id), 0)
            owners.append({
                'username': u.username,
                'display_name': u.steam_username or u.username,
                'avatar_url': u.avatar_url or '',
                'playtime_hours': playtime,
                'profile_url': f'/ql/u/{u.username}/',
            })

    owners.sort(key=lambda x: x['playtime_hours'], reverse=True)
    return JsonResponse({'ok': True, 'owners': owners})


@add_web_user_context
@require_http_methods(['GET'])
def api_steamquest_community_owns(request):
    """GET /api/steamquest/community-owns/?names=Game1|Game2
    Returns how many QuestLog members (with share_steam_library=True and Steam linked)
    own each game, matched by name against their cached Steam libraries.
    """
    from .helpers import STEAM_API_KEY
    from .steam_auth import get_steam_owned_games
    from .models import WebUser
    from django.core.cache import cache
    import hashlib

    raw = request.GET.get('names', '').strip()
    if not raw:
        return JsonResponse({'ok': False, 'error': 'names required'}, status=400)

    names = [n.strip() for n in raw.split('|') if n.strip()][:10]
    if not names:
        return JsonResponse({'ok': False, 'error': 'names required'}, status=400)

    cache_input = '\x1f'.join(sorted(n.casefold() for n in names))
    cache_key = 'community_owns_' + hashlib.sha256(cache_input.encode('utf-8')).hexdigest()
    cached = cache.get(cache_key)
    if cached is not None:
        return JsonResponse({'ok': True, 'counts': cached})

    with get_db_session() as db:
        candidates = db.query(WebUser.id, WebUser.steam_id).filter(
            WebUser.share_steam_library == True,
            WebUser.steam_id.isnot(None),
            WebUser.steam_id != '',
            WebUser.is_banned == False,
            WebUser.is_disabled == False,
            WebUser.is_hidden == False,
        ).limit(200).all()

    name_lower = {n.lower(): n for n in names}
    counts = {n: 0 for n in names}

    for u in candidates:
        lib_key = f'steamquest_library_{u.steam_id}'
        library = cache.get(lib_key)
        if library is None:
            library = get_steam_owned_games(u.steam_id, STEAM_API_KEY, include_free=True)
            if library:
                cache.set(lib_key, library, 600)
            else:
                continue
        for g in library:
            gname = (g.get('name') or '').lower()
            if gname in name_lower:
                counts[name_lower[gname]] += 1

    cache.set(cache_key, counts, 300)
    return JsonResponse({'ok': True, 'counts': counts})


from django.http import JsonResponse
from django.views.decorators.http import require_GET

@require_GET
def api_public_testimonials(request):
    """Public: return active testimonials ordered by sort_order."""
    with get_db_session() as db:
        rows = db.query(WebTestimonial).filter_by(is_active=True).order_by(
            WebTestimonial.sort_order, WebTestimonial.id
        ).all()
        data = [{
            'id':          t.id,
            'member_name': t.member_name,
            'handle':      t.handle or '',
            'avatar_url':  t.avatar_url or '',
            'quote':       t.quote,
            'game_tag':    t.game_tag or '',
        } for t in rows]
    return JsonResponse({'testimonials': data})


@require_GET
@add_web_user_context
def api_calendar_game_nights(request):
    """Public: return upcoming game night events for the calendar polling."""
    from .models import WebCommunityEvent, WebCommunity, WebCommunityEventRSVP
    now_ts = int(time.time())
    cutoff = now_ts - 86400

    with get_db_session() as db:
        game_nights = db.query(WebCommunityEvent).filter(
            WebCommunityEvent.is_cancelled == False,
            WebCommunityEvent.starts_at >= cutoff,
        ).order_by(WebCommunityEvent.starts_at).limit(200).all()

        community_ids = list({e.community_id for e in game_nights})
        community_map = {}
        if community_ids:
            communities = db.query(WebCommunity).filter(
                WebCommunity.id.in_(community_ids),
                WebCommunity.is_active == True,
                WebCommunity.is_banned == False,
                WebCommunity.allow_discovery == True,
            ).all()
            community_map = {c.id: c for c in communities}

        user_id = request.web_user.id if hasattr(request, 'web_user') and request.web_user else None
        gn_rsvp_map = {}
        if user_id and game_nights:
            gn_ids = [e.id for e in game_nights if e.community_id in community_map]
            if gn_ids:
                rsvp_rows = db.query(WebCommunityEventRSVP).filter(
                    WebCommunityEventRSVP.user_id == user_id,
                    WebCommunityEventRSVP.event_id.in_(gn_ids),
                ).all()
                gn_rsvp_map = {r.event_id: r.status for r in rsvp_rows}

        events = [
            {
                'id': 'gn-' + str(e.id),
                'title': e.title,
                'game_name': e.game_tag_name or '',
                'ts': e.starts_at,
                'status': 'open',
                'current_size': e.rsvp_going,
                'max_size': e.max_attendees or 0,
                'recurrence': e.recurrence or 'none',
                'guild_id': None,
                'guild_name': community_map[e.community_id].name if e.community_id in community_map else '',
                'community_name': community_map[e.community_id].name if e.community_id in community_map else '',
                'community_id': e.community_id,
                'community_slug': _community_slug(community_map[e.community_id].name) if e.community_id in community_map else '',
                'description': e.description or '',
                'activity_type': e.activity_type or 'game_night',
                'activity_label': _community_activity_label(e.activity_type),
                'location': e.location or '',
                'type': 'game_night',
                'rsvp_going': e.rsvp_going,
                'duration_mins': e.duration_mins,
                'rsvp_maybe': e.rsvp_maybe,
                'my_rsvp': gn_rsvp_map.get(e.id),
                'discord_sync_status': e.discord_sync_status or '',
            }
            for e in game_nights
            if e.community_id in community_map
        ]

    return JsonResponse({'events': events})


@require_GET
@add_web_user_context
def api_calendar_lfg_events(request):
    """Public: return active LFG events for calendar polling."""
    now_ts = int(time.time())
    cutoff = now_ts - 86400

    from .models import WebFluxerLfgGroup, WebFluxerLfgConfig, WebFluxerGuildSettings

    with get_db_session() as db:
        # Published Fluxer LFG groups
        published_guild_ids = [
            r[0] for r in db.query(WebFluxerLfgConfig.guild_id)
            .filter(WebFluxerLfgConfig.publish_to_network == 1).all()
        ]
        fluxer_groups = db.query(WebFluxerLfgGroup).filter(
            WebFluxerLfgGroup.scheduled_time.isnot(None),
            WebFluxerLfgGroup.scheduled_time >= cutoff,
            WebFluxerLfgGroup.status.in_(['open', 'full']),
            or_(
                WebFluxerLfgGroup.publish_override == 1,
                and_(
                    WebFluxerLfgGroup.guild_id.in_(published_guild_ids) if published_guild_ids else False,
                    WebFluxerLfgGroup.publish_override.is_(None),
                ),
            ),
        ).order_by(WebFluxerLfgGroup.scheduled_time).limit(365).all()

        guild_ids = list({g.guild_id for g in fluxer_groups})
        guild_name_map = {}
        if guild_ids:
            settings_rows = db.query(
                WebFluxerGuildSettings.guild_id,
                WebFluxerGuildSettings.guild_name,
            ).filter(WebFluxerGuildSettings.guild_id.in_(guild_ids)).all()
            guild_name_map = {r[0]: r[1] or 'Unknown Server' for r in settings_rows}

        fluxer_events = [
            {
                'id': g.id,
                'title': g.title or g.game_name,
                'game_name': g.game_name or '',
                'ts': g.scheduled_time,
                'status': g.status,
                'current_size': g.current_size,
                'max_size': g.max_size,
                'recurrence': g.recurrence or 'none',
                'guild_id': g.guild_id,
                'guild_name': guild_name_map.get(g.guild_id, 'Unknown Server'),
                'description': g.description or '',
                'type': 'lfg',
            }
            for g in fluxer_groups
        ]

        # Web-native LFG groups
        web_groups = db.query(WebLFGGroup).filter(
            WebLFGGroup.scheduled_time.isnot(None),
            WebLFGGroup.scheduled_time >= cutoff,
            WebLFGGroup.status.in_(['open', 'full']),
            WebLFGGroup.allow_network_discovery == True,
        ).order_by(WebLFGGroup.scheduled_time).limit(200).all()

        web_events = [
            {
                'id': g.id,
                'share_token': g.share_token or '',
                'share_url': f'/lfg/{g.share_token}/' if g.share_token else f'/lfg/{g.id}/',
                'title': g.title,
                'game_name': g.game_name or '',
                'ts': g.scheduled_time,
                'status': g.status,
                'current_size': g.current_size,
                'max_size': g.group_size,
                'recurrence': 'none',
                'guild_id': None,
                'guild_name': g.origin_guild_name or '',
                'description': g.description or '',
                'type': 'lfg',
                'source': 'web',
                'creator_id': g.creator_id,
            }
            for g in web_groups
        ]

    return JsonResponse({'events': fluxer_events + web_events})


# ---------------------------------------------------------------------------
# Site Announcements / What's New
# ---------------------------------------------------------------------------

@add_web_user_context
@require_http_methods(['GET'])
def page_whats_new(request):
    """Public What's New page listing all site announcements."""
    from .models import WebSiteAnnouncement
    with get_db_session() as db:
        announcements = db.query(WebSiteAnnouncement).order_by(
            WebSiteAnnouncement.is_pinned.desc(),
            WebSiteAnnouncement.created_at.desc()
        ).limit(50).all()

        now = int(time.time())
        seven_days = 7 * 86400

        items = []
        from django.utils.safestring import mark_safe
        from .helpers import sanitize_article_html
        for a in announcements:
            author = a.author
            items.append({
                'id': a.id,
                'title': a.title,
                'body_html': mark_safe(sanitize_article_html(a.body_md)),
                'category': a.category,
                'is_pinned': a.is_pinned,
                'is_new': (now - a.created_at) < seven_days,
                'created_at': a.created_at,
                'media_items': json.loads(a.media_items) if a.media_items else (
                    [{'url': a.media_url, 'type': a.media_type}] if a.media_url else []
                ),
                'game_tag_name': a.game_tag_name or '',
                'game_tag_steam_id': a.game_tag_steam_id or 0,
                'author_username': author.username if author else '',
                'author_display_name': (author.display_name or author.username) if author else 'Admin',
                'author_avatar': author.avatar_url or '' if author else '',
            })

    return render(request, 'questlog_web/whats_new.html', {
        'web_user': request.web_user,
        'announcements': items,
        'active_page': 'whats_new',
    })


@require_http_methods(['GET', 'POST'])
@add_web_user_context
def api_admin_announcements(request):
    """Admin: list all announcements (GET) or create one (POST)."""
    from .helpers import web_admin_required
    from .models import WebSiteAnnouncement

    if not (request.web_user and request.web_user.is_admin):
        return JsonResponse({'error': 'Forbidden'}, status=403)

    with get_db_session() as db:
        if request.method == 'POST':
            try:
                data = json.loads(request.body)
            except (json.JSONDecodeError, ValueError):
                return JsonResponse({'error': 'Invalid JSON'}, status=400)

            title = (data.get('title', '').strip())[:200]
            body_md = (data.get('body_md') or '').strip()[:10000]
            category = data.get('category', 'update')
            if category not in ('update', 'event', 'maintenance', 'feature'):
                category = 'update'
            is_pinned = bool(data.get('is_pinned', False))

            from app.questlog_web.helpers import _is_valid_giphy_url
            game_tag_name = (data.get('game_tag_name') or '')[:200] or None
            game_tag_steam_id = safe_int(data.get('game_tag_steam_id'), None)

            # Multi-media: list of {url, type} - no limit for admins
            raw_items = data.get('media_items') or []
            media_items_clean = []
            for item in raw_items[:50]:
                url = (item.get('url') or '').strip()[:500]
                mtype = (item.get('type') or '').strip()
                if mtype == 'gif' and _is_valid_giphy_url(url):
                    media_items_clean.append({'url': url, 'type': 'gif'})
                elif mtype == 'image' and url.startswith('/media/uploads/'):
                    media_items_clean.append({'url': url, 'type': 'image'})
            # Legacy single-media compat
            media_url = media_items_clean[0]['url'] if media_items_clean else None
            media_type = media_items_clean[0]['type'] if media_items_clean else None

            if not title or (not body_md and not media_items_clean):
                return JsonResponse({'error': 'Title and body or media required'}, status=400)

            now = int(time.time())
            ann = WebSiteAnnouncement(
                author_id=request.web_user.id,
                title=title,
                body_md=body_md or '',
                category=category,
                is_pinned=is_pinned,
                media_url=media_url,
                media_type=media_type,
                media_items=json.dumps(media_items_clean) if media_items_clean else None,
                game_tag_name=game_tag_name,
                game_tag_steam_id=game_tag_steam_id,
                created_at=now,
                updated_at=now,
            )
            db.add(ann)
            db.commit()
            return JsonResponse({'ok': True, 'id': ann.id})

        # GET - list all
        items = db.query(WebSiteAnnouncement).order_by(
            WebSiteAnnouncement.is_pinned.desc(),
            WebSiteAnnouncement.created_at.desc()
        ).all()
        return JsonResponse({'announcements': [
            {
                'id': a.id,
                'title': a.title,
                'body_md': a.body_md,
                'category': a.category,
                'is_pinned': a.is_pinned,
                'created_at': a.created_at,
            }
            for a in items
        ]})


@require_http_methods(['GET', 'PUT', 'DELETE'])
@add_web_user_context
def api_admin_announcement_detail(request, ann_id):
    """Admin: get, update, or delete a specific announcement."""
    from .models import WebSiteAnnouncement

    if not (request.web_user and request.web_user.is_admin):
        return JsonResponse({'error': 'Forbidden'}, status=403)

    with get_db_session() as db:
        ann = db.query(WebSiteAnnouncement).filter_by(id=ann_id).first()
        if not ann:
            return JsonResponse({'error': 'Not found'}, status=404)

        if request.method == 'DELETE':
            db.delete(ann)
            db.commit()
            return JsonResponse({'ok': True})

        if request.method == 'PUT':
            try:
                data = json.loads(request.body)
            except (json.JSONDecodeError, ValueError):
                return JsonResponse({'error': 'Invalid JSON'}, status=400)

            if 'title' in data:
                ann.title = data['title'].strip()[:200]
            if 'body_md' in data:
                ann.body_md = data['body_md'].strip()[:10000]
            if 'category' in data and data['category'] in ('update', 'event', 'maintenance', 'feature'):
                ann.category = data['category']
            if 'is_pinned' in data:
                ann.is_pinned = bool(data['is_pinned'])
            from app.questlog_web.helpers import _is_valid_giphy_url
            if 'media_items' in data:
                raw_items = data.get('media_items') or []
                media_items_clean = []
                for item in raw_items[:50]:
                    url = (item.get('url') or '').strip()[:500]
                    mtype = (item.get('type') or '').strip()
                    if mtype == 'gif' and _is_valid_giphy_url(url):
                        media_items_clean.append({'url': url, 'type': 'gif'})
                    elif mtype == 'image' and url.startswith('/media/uploads/'):
                        media_items_clean.append({'url': url, 'type': 'image'})
                ann.media_items = json.dumps(media_items_clean) if media_items_clean else None
                ann.media_url = media_items_clean[0]['url'] if media_items_clean else None
                ann.media_type = media_items_clean[0]['type'] if media_items_clean else None
            if 'game_tag_name' in data:
                ann.game_tag_name = (data['game_tag_name'] or '')[:200] or None
                ann.game_tag_steam_id = safe_int(data.get('game_tag_steam_id'), None)
            ann.updated_at = int(time.time())
            db.commit()
            return JsonResponse({'ok': True})

        raw_items = json.loads(ann.media_items) if ann.media_items else (
            [{'url': ann.media_url, 'type': ann.media_type}] if ann.media_url else []
        )
        return JsonResponse({
            'id': ann.id,
            'title': ann.title,
            'body_md': ann.body_md,
            'category': ann.category,
            'is_pinned': ann.is_pinned,
            'media_items': raw_items,
            'game_tag_name': ann.game_tag_name or '',
            'game_tag_steam_id': ann.game_tag_steam_id or 0,
            'created_at': ann.created_at,
        })


@require_http_methods(['GET'])
@add_web_user_context
def api_announcements_latest(request):
    """Public: latest announcements for sidebar widget."""
    from .models import WebSiteAnnouncement
    with get_db_session() as db:
        items = db.query(WebSiteAnnouncement).order_by(
            WebSiteAnnouncement.is_pinned.desc(),
            WebSiteAnnouncement.created_at.desc()
        ).limit(5).all()
        now = int(time.time())
        seven_days = 7 * 86400
        return JsonResponse({'announcements': [
            {
                'id': a.id,
                'title': a.title,
                'category': a.category,
                'is_pinned': a.is_pinned,
                'is_new': (now - a.created_at) < seven_days,
                'created_at': a.created_at,
            }
            for a in items
        ]})


# ---------------------------------------------------------------------------
# Site Feedback
# ---------------------------------------------------------------------------

@require_http_methods(['POST'])
@api_login_required
@add_web_user_context
@ratelimit(key='ip', rate='5/h', block=True)
def api_submit_feedback(request):
    """Submit feedback from a registered, signed-in user."""
    import requests as _requests
    from .models import WebSiteFeedback, WebSiteConfig

    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    category = data.get('category', 'general')
    if category not in ('bug', 'feature', 'suggestion', 'general'):
        category = 'general'
    subject = sanitize_text((data.get('subject') or '').strip(), max_length=200)
    body = sanitize_text((data.get('body') or '').strip(), max_length=2000)

    if not subject or not body:
        return JsonResponse({'error': 'Subject and body required'}, status=400)

    from .helpers import _is_valid_giphy_url
    gif_url = (data.get('gif_url') or '').strip()[:500]
    image_url = (data.get('image_url') or '').strip()[:500]
    media_url = None
    media_type = None
    if gif_url and _is_valid_giphy_url(gif_url):
        media_url = gif_url
        media_type = 'gif'
    elif image_url and image_url.startswith('/media/uploads/'):
        media_url = image_url
        media_type = 'image'

    now = int(time.time())
    user_id = request.web_user.id

    CATEGORY_COLORS = {
        'bug': 0xef4444,
        'feature': 0x6366f1,
        'suggestion': 0xf59e0b,
        'general': 0x6b7280,
    }

    with get_db_session() as db:
        fb = WebSiteFeedback(
            user_id=user_id,
            category=category,
            subject=subject,
            body=body,
            media_url=media_url,
            media_type=media_type,
            status='new',
            created_at=now,
        )
        db.add(fb)
        db.commit()
        fb_id = fb.id

        # Read routing config
        fluxer_channel_cfg = db.query(WebSiteConfig).filter_by(key='feedback_fluxer_channel_id').first()
        discord_webhook_cfg = db.query(WebSiteConfig).filter_by(key='feedback_discord_webhook_url').first()
        fluxer_channel_id = fluxer_channel_cfg.value if fluxer_channel_cfg else None
        discord_webhook_url = read_webhook_secret(
            discord_webhook_cfg.value if discord_webhook_cfg else None
        )

    author_name = request.web_user.display_name or request.web_user.username

    admin_url = f'https://questlog.casual-heroes.com/admin/?tab=feedback'
    routing_label = category.upper()
    embed = {
        'title': f'[{routing_label}] {subject}',
        'description': body[:2000],
        'color': CATEGORY_COLORS.get(category, 0x6b7280),
        'fields': [
            {'name': 'From', 'value': author_name, 'inline': True},
            {'name': 'Category', 'value': category.capitalize(), 'inline': True},
            {'name': 'ID', 'value': f'#{fb_id}', 'inline': True},
            {'name': 'Review', 'value': f'[Open in Admin]({admin_url})', 'inline': False},
        ],
        'timestamp': time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime(now)),
    }
    if media_url:
        full_media_url = media_url if media_url.startswith('http') else f'https://questlog.casual-heroes.com{media_url}'
        embed['image'] = {'url': full_media_url}

    # Send to Fluxer channel via pending broadcasts queue
    if fluxer_channel_id:
        try:
            with get_db_session() as db2:
                from sqlalchemy import text as _text
                db2.execute(_text(
                    "INSERT INTO fluxer_pending_broadcasts (guild_id, channel_id, payload, created_at) "
                    "VALUES (:g, :c, :p, :t)"
                ), {"g": 0, "c": int(fluxer_channel_id), "p": json.dumps(embed), "t": now})
                db2.commit()
        except Exception:
            pass

    # Send to Discord webhook
    if validate_community_webhook_url(discord_webhook_url, 'discord'):
        try:
            _requests.post(discord_webhook_url, json={'embeds': [embed]}, timeout=5)
        except Exception:
            pass

    return JsonResponse({'ok': True})


@require_http_methods(['GET'])
@web_verified_required
@add_web_user_context
def api_my_feedback(request):
    """Logged-in user: list their own feedback submissions."""
    from .models import WebSiteFeedback
    with get_db_session() as db:
        items = db.query(WebSiteFeedback).filter_by(
            user_id=request.web_user.id
        ).order_by(WebSiteFeedback.created_at.desc()).limit(50).all()
        return JsonResponse({'feedback': [
            {
                'id': f.id,
                'category': f.category,
                'subject': f.subject,
                'body': f.body,
                'media_url': f.media_url or '',
                'media_type': f.media_type or '',
                'status': f.status,
                'admin_note': f.admin_note or '',
                'created_at': f.created_at,
            }
            for f in items
        ]})


@require_http_methods(['GET'])
@add_web_user_context
def api_admin_feedback(request):
    """Admin: list feedback submissions."""
    from .models import WebSiteFeedback
    if not (request.web_user and request.web_user.is_admin):
        return JsonResponse({'error': 'Forbidden'}, status=403)

    status_filter = request.GET.get('status', '')
    with get_db_session() as db:
        q = db.query(WebSiteFeedback)
        if status_filter:
            q = q.filter(WebSiteFeedback.status == status_filter)
        items = q.order_by(WebSiteFeedback.created_at.desc()).limit(100).all()
        return JsonResponse({'feedback': [
            {
                'id': f.id,
                'category': f.category,
                'subject': f.subject,
                'body': f.body,
                'media_url': f.media_url or '',
                'media_type': f.media_type or '',
                'status': f.status,
                'admin_note': f.admin_note or '',
                'created_at': f.created_at,
                'author': (f.user.display_name or f.user.username) if f.user else 'Anonymous',
            }
            for f in items
        ]})


@require_http_methods(['PUT'])
@add_web_user_context
def api_admin_feedback_detail(request, feedback_id):
    """Admin: update feedback status and/or admin note. Notifies user on completed/dismissed."""
    from .models import WebSiteFeedback
    if not (request.web_user and request.web_user.is_admin):
        return JsonResponse({'error': 'Forbidden'}, status=403)
    try:
        data = json.loads(request.body)
    except (json.JSONDecodeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    with get_db_session() as db:
        fb = db.query(WebSiteFeedback).filter_by(id=feedback_id).first()
        if not fb:
            return JsonResponse({'error': 'Not found'}, status=404)
        old_status = fb.status
        valid_statuses = ('new', 'in_review', 'implementing', 'completed', 'dismissed')
        new_status = data.get('status')
        if new_status and new_status in valid_statuses:
            fb.status = new_status
        if 'admin_note' in data:
            fb.admin_note = (data['admin_note'] or '').strip()[:1000] or None
        db.commit()
        # Send notification when status changes to completed or dismissed
        if fb.user_id and new_status and new_status != old_status and new_status in ('completed', 'dismissed'):
            label = 'implemented' if new_status == 'completed' else 'reviewed'
            note_text = fb.admin_note or ''
            msg = f'Your feedback "{fb.subject[:60]}" has been {label}.'
            if note_text:
                msg += f' Note: {note_text[:200]}'
            create_notification(db, fb.user_id, request.web_user.id,
                                'feedback_update', target_type='feedback',
                                target_id=fb.id, message=msg, skip_self=False)
            db.commit()
    return JsonResponse({'ok': True})


@require_http_methods(['GET', 'POST'])
@add_web_user_context
def api_admin_feedback_settings(request):
    """Admin: get/set feedback routing (Fluxer channel + Discord webhook)."""
    from .models import WebSiteConfig
    if not (request.web_user and request.web_user.is_admin):
        return JsonResponse({'error': 'Forbidden'}, status=403)

    with get_db_session() as db:
        if request.method == 'POST':
            try:
                data = json.loads(request.body)
            except (json.JSONDecodeError, ValueError):
                return JsonResponse({'error': 'Invalid JSON'}, status=400)
            now = int(time.time())
            webhook_url = (data.get('discord_webhook_url') or '').strip()
            if webhook_url and not validate_community_webhook_url(webhook_url, 'discord'):
                return JsonResponse({'error': 'Invalid Discord webhook URL'}, status=400)
            updates = [
                ('feedback_fluxer_channel_id', data.get('fluxer_channel_id', '').strip()),
            ]
            if webhook_url:
                updates.append(('feedback_discord_webhook_url', store_webhook_secret(webhook_url)))
            elif data.get('clear_discord_webhook_url') is True:
                updates.append(('feedback_discord_webhook_url', None))
            for key, val in updates:
                cfg = db.query(WebSiteConfig).filter_by(key=key).first()
                if cfg:
                    cfg.value = val or None
                    cfg.updated_at = now
                else:
                    db.add(WebSiteConfig(key=key, value=val or None, updated_at=now))
            db.commit()
            return JsonResponse({'ok': True})

        fluxer_cfg = db.query(WebSiteConfig).filter_by(key='feedback_fluxer_channel_id').first()
        discord_cfg = db.query(WebSiteConfig).filter_by(key='feedback_discord_webhook_url').first()
        return JsonResponse({
            'fluxer_channel_id': fluxer_cfg.value or '' if fluxer_cfg else '',
            'discord_webhook_url': '',
            'discord_webhook_configured': bool(read_webhook_secret(
                discord_cfg.value if discord_cfg else None
            )),
        })


@ensure_csrf_cookie
@add_web_user_context
@require_http_methods(['GET'])
def page_feedback(request):
    """Feedback page; signed-out visitors receive account and support options."""
    return render(request, 'questlog_web/feedback.html', {
        'web_user': request.web_user,
        'active_page': 'feedback',
    })


# =============================================================================
# SOULSLIKE HUB
# =============================================================================

def _safe_json_loads(value, default):
    """Parse JSON safely - returns default on None, empty, or malformed input."""
    if not value:
        return default
    try:
        return json.loads(value)
    except (ValueError, TypeError):
        return default


def _sanitize_rune_inventory(raw_runes: list) -> list:
    """
    Validate rune inventory before saving. Caps copies to max_forge_level from DB
    so clients cannot send copies: 999 to inflate stat bonuses.
    Drops unknown rune names silently.
    """
    if not raw_runes:
        return []
    if len(raw_runes) > 200:
        return []  # reject oversized payloads entirely
    try:
        with get_db_session() as db:
            max_forge_map = {
                r[0]: r[1]
                for r in db.execute(text(
                    "SELECT name, max_forge_level FROM sl_err_binding_runes"
                )).fetchall()
            }
    except Exception:
        logger.warning("_sanitize_rune_inventory: DB unavailable, rejecting payload")
        return []  # fail closed - don't accept unsanitized data

    sanitized = []
    for entry in raw_runes:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get('name', ''))[:200]
        copies = int(entry.get('copies', 0))
        max_copies = max_forge_map.get(name)
        if max_copies is None:
            continue  # unknown rune name - drop it
        sanitized.append({
            **entry,
            'name': name,
            'copies': max(0, min(copies, max_copies)),  # clamp to [0, max_forge_level]
        })
    return sanitized


_ENKINDLE_RARITIES = {'common', 'rare', 'legendary'}
_ENKINDLE_RARITY_TIER = {'common': 1, 'rare': 2, 'legendary': 3}
_ENKINDLE_RARITY_ALIASES = {
    '1': 'common', '1-star': 'common', '1_star': 'common',
    '2': 'rare', '2-star': 'rare', '2_star': 'rare',
    '3': 'legendary', '3-star': 'legendary', '3_star': 'legendary',
}


def _sanitize_enkindling(aow_name, affix_name, rarity, db=None):
    """
    Validate one slot against an actual unnamed Enkindled EquipParamGem row.
    Affix and rarity must exist together on that AoW in the current ERR
    regulation contract; presentation seed tables are not eligibility fallbacks.
    """
    if not aow_name or not affix_name or not rarity:
        return None, None
    rarity = str(rarity).strip().lower()
    rarity = _ENKINDLE_RARITY_ALIASES.get(rarity, rarity)
    if rarity not in _ENKINDLE_RARITIES:
        return None, None
    affix_name = sanitize_text(str(affix_name)[:64])
    verified = _aow_regulation_entries('err').get(
        _normalize_aow_name(aow_name)
    )
    variants = verified[1].get('enkindling_variants', []) if verified else []
    exact = next((
        variant for variant in variants
        if str(variant.get('affix') or '').casefold() == affix_name.casefold()
        and variant.get('rarity') == rarity
    ), None)
    if not exact:
        logger.warning(
            "Rejected Enkindling selection aow=%r affix=%r rarity=%r",
            aow_name, affix_name, rarity,
        )
        return None, None
    return exact['affix'], rarity


_ENKINDLE_SLOTS = ('rh1', 'rh2', 'rh3', 'lh1', 'lh2', 'lh3')


def _enkindling_payload_value(data, key):
    """Read an Enkindling field from current flat payloads or app response shapes."""
    if key in data:
        return True, data.get(key)
    weapons = data.get('weapons')
    if isinstance(weapons, dict) and key in weapons:
        return True, weapons.get(key)
    return False, None


def _build_enkindling_save_data(data, game, db=None):
    """
    Validates all 6 weapon slots' Enkindling selections (ERR only) against
    exact unnamed EquipParamGem variants, keyed by each slot's equipped AoW.
    Returns a dict of {'<slot>_enk_affix': val, '<slot>_enk_rarity': val, ...} ready
    to splice into a params dict - vanilla ER always gets all-None (system doesn't
    exist there).
    """
    out = {}
    for slot in _ENKINDLE_SLOTS:
        if game != 'err':
            out[f'{slot}_enk_provided'] = 0
            out[f'{slot}_enk_affix'] = None
            out[f'{slot}_enk_rarity'] = None
            continue

        affix_found, affix = _enkindling_payload_value(data, f'{slot}_enkindle_affix')
        rarity_found, rarity = _enkindling_payload_value(data, f'{slot}_enkindle_rarity')
        nested = data.get('enkindling') or data.get('enkindle')
        if isinstance(nested, dict) and isinstance(nested.get(slot), dict):
            slot_data = nested[slot]
            if not affix_found and 'affix' in slot_data:
                affix_found, affix = True, slot_data.get('affix')
            if not rarity_found and 'rarity' in slot_data:
                rarity_found, rarity = True, slot_data.get('rarity')

        provided = affix_found or rarity_found
        _, aow_name = _enkindling_payload_value(data, f'{slot}_aow_name')
        if not aow_name:
            _, aow_name = _enkindling_payload_value(data, f'{slot}_aow')
        v_affix, v_rarity = _sanitize_enkindling(
            aow_name, affix, rarity, db=db
        ) if provided else (None, None)
        out[f'{slot}_enk_provided'] = 1 if provided else 0
        out[f'{slot}_enk_affix'] = v_affix
        out[f'{slot}_enk_rarity'] = v_rarity
    return out


def _validate_weapon_aow_loadout(data, game, enkindling, db):
    """Validate weapon/AoW/infusion combinations against regulation data."""
    weapon_ids = {
        slot: safe_int(data.get(f'{slot}_weapon_id'), None, 1)
        for slot in _ENKINDLE_SLOTS
    }
    requested_ids = sorted({value for value in weapon_ids.values() if value})
    if not requested_ids:
        return None

    placeholders = ','.join(f':weapon_{index}' for index in range(len(requested_ids)))
    params = {f'weapon_{index}': value for index, value in enumerate(requested_ids)}
    params['game'] = game
    rows = db.execute(text(
        "SELECT id, name, weapon_type, special_ability, is_locked_skill "
        "FROM sl_weapons WHERE game=:game AND id IN (" + placeholders + ")"
    ), params).fetchall()
    weapons = {
        int(row[0]): {
            'name': row[1], 'type': row[2], 'default_skill': row[3] or '',
            'db_locked': bool(row[4]),
        }
        for row in rows
    }
    aow_entries = _aow_regulation_entries(game)
    weapon_rules = _weapon_aow_regulation_entries(game)

    for slot, weapon_id in weapon_ids.items():
        if not weapon_id:
            continue
        weapon = weapons.get(weapon_id)
        if not weapon:
            return f'{slot.upper()}: weapon is not part of the selected game'
        rule = weapon_rules.get(_builder_name_key(weapon['name'])) or {}
        native_skill = rule.get('native_skill') or {}
        default_skill = native_skill.get('name') or weapon['default_skill']
        aow_name = sanitize_text(str(data.get(f'{slot}_aow_name') or '')[:200])
        if not aow_name or _normalize_aow_name(aow_name) == _normalize_aow_name(
            default_skill
        ):
            continue

        verified = aow_entries.get(_normalize_aow_name(aow_name))
        if not verified:
            return f'{slot.upper()}: unknown or weapon-locked Ash of War'
        aow = verified[1]
        weapon_aow_types = set(_weapon_aow_types(weapon['type']))

        variants = (
            _current_err_weapon_variants(weapon['name'])
            if game == 'err'
            else _current_vanilla_weapon_variants(weapon['name'])
        ) or {}
        base_variant = variants.get('Standard')
        if base_variant is None and variants:
            base_variant = next(iter(variants.values()))
        is_somber_upgrade = bool(
            base_variant and base_variant.get('max_upgrade') == 10
        )

        locked = bool(rule.get('disable_gem_attr', weapon['db_locked']))
        ordinary = bool(rule.get('can_equip_standard_aow', not locked))
        legendary_override = bool(
            is_somber_upgrade
            and rule.get('can_equip_legendary_enkindled_aow', False)
        )
        if not weapon_aow_types.intersection(
            aow.get('compatible_weapon_types') or []
        ):
            return (
                f'{slot.upper()}: {aow_name} cannot be used on this '
                f'{weapon["type"]}'
            )
        # A build may be saved while unfinished. If a player supplies an
        # Enkindling for a fixed-skill Somber replacement, it must be the exact
        # compatible Legendary variant; an omitted Enkindling remains a valid
        # partial build rather than blocking the save.
        if not ordinary:
            if game != 'err' or not legendary_override:
                return f'{slot.upper()}: this weapon has a fixed skill'
            selected_enkindling = bool(
                enkindling.get(f'{slot}_enk_affix')
                or enkindling.get(f'{slot}_enk_rarity')
            )
            if selected_enkindling and (
                not enkindling.get(f'{slot}_enk_affix')
                or enkindling.get(f'{slot}_enk_rarity') != 'legendary'
            ):
                return (
                    f'{slot.upper()}: a replacement Ash of War on this Somber '
                    'weapon must be Legendary Enkindled'
                )

        if game == 'err':
            affix_found, raw_affix = _enkindling_payload_value(
                data, f'{slot}_enkindle_affix'
            )
            rarity_found, raw_rarity = _enkindling_payload_value(
                data, f'{slot}_enkindle_rarity'
            )
            nested = data.get('enkindling') or data.get('enkindle')
            if isinstance(nested, dict) and isinstance(nested.get(slot), dict):
                slot_data = nested[slot]
                if not affix_found and 'affix' in slot_data:
                    affix_found, raw_affix = True, slot_data.get('affix')
                if not rarity_found and 'rarity' in slot_data:
                    rarity_found, raw_rarity = True, slot_data.get('rarity')
            meaningful_enkindling = bool(
                str(raw_affix or '').strip() or str(raw_rarity or '').strip()
            )
            if meaningful_enkindling and (
                not enkindling.get(f'{slot}_enk_affix')
                or not enkindling.get(f'{slot}_enk_rarity')
            ):
                return (
                    f'{slot.upper()}: that Enkindling affix and rarity are not '
                    f'an exact ERR regulation variant for {aow_name}'
                )
            exact_enkindling = next((
                variant for variant in aow.get('enkindling_variants', [])
                if variant.get('affix') == enkindling.get(f'{slot}_enk_affix')
                and variant.get('rarity') == enkindling.get(f'{slot}_enk_rarity')
                and weapon_aow_types.intersection(
                    variant.get('compatible_weapon_types') or []
                )
            ), None)
            if enkindling.get(f'{slot}_enk_affix') and not exact_enkindling:
                return (
                    f'{slot.upper()}: that Enkindling affix and rarity cannot '
                    f'be used on this {weapon["type"]}'
                )

        selected_affinity = sanitize_text(
            str(data.get(f'{slot}_affinity') or '')[:50]
        )
        # A one-variant unique weapon has a fixed affinity effect rather than a
        # player-selected infusion. Validate only genuinely infusable weapons.
        if selected_affinity and len(variants) > 1:
            if selected_affinity not in variants:
                return f'{slot.upper()}: affinity is not available on this weapon'
            allowed = set(aow.get('allowed_affinities') or [])
            if allowed and selected_affinity not in allowed:
                return f'{slot.upper()}: affinity is not available with {aow_name}'
    return None


_ENKINDLE_SET_CLAUSE = ", ".join(
    f"{slot}_enkindle_affix=CASE WHEN :{slot}_enk_provided=1 "
    f"THEN :{slot}_enk_affix ELSE {slot}_enkindle_affix END, "
    f"{slot}_enkindle_rarity=CASE WHEN :{slot}_enk_provided=1 "
    f"THEN :{slot}_enk_rarity ELSE {slot}_enkindle_rarity END"
    for slot in _ENKINDLE_SLOTS
)
_ENKINDLE_INSERT_COLS = ", ".join(
    f"{slot}_enkindle_affix, {slot}_enkindle_rarity" for slot in _ENKINDLE_SLOTS
)
_ENKINDLE_INSERT_VALS = ", ".join(
    f":{slot}_enk_affix, :{slot}_enk_rarity" for slot in _ENKINDLE_SLOTS
)


def _enkindle_select_cols(table):
    """SELECT-clause fragment for enkindling columns - real columns for sl_err_builds,
    NULL placeholders for sl_er_builds (vanilla ER doesn't have this system/columns)."""
    if table == 'sl_err_builds':
        return ", ".join(f"b.{slot}_enkindle_affix, b.{slot}_enkindle_rarity" for slot in _ENKINDLE_SLOTS)
    return ", ".join(f"NULL as {slot}_enkindle_affix, NULL as {slot}_enkindle_rarity" for slot in _ENKINDLE_SLOTS)


def _empty_soulslike_stats():
    return {
        'total_runs': 0,
        'active_runs': 0,
        'total_deaths': 0,
        'bosses_killed': 0,
        'items_collected': 0,
        'total_builds': 0,
        'leaderboard': 0,
    }


def _load_soulslike_stats(game='all'):
    """Load public Soulslike activity for all games or one supported game."""
    stats = _empty_soulslike_stats()
    from .soulslike_games import get_soulslike_community_games
    supported_games = {
        item['key'] for item in get_soulslike_community_games()
        if item.get('available', True)
    }
    if game not in {'all', *supported_games}:
        return stats

    try:
        with get_db_session() as db:
            available_tables = {
                row[0]
                for row in db.execute(text("""
                    SELECT TABLE_NAME
                    FROM information_schema.TABLES
                    WHERE TABLE_SCHEMA=DATABASE()
                      AND TABLE_NAME IN (
                          'sl_collection_sessions',
                          'sl_session_bosses',
                          'sl_collection_item_status',
                          'sl_er_builds',
                          'sl_err_builds',
                          'sl_builds_v2',
                          'ms2_builds',
                          'r2_builds',
                          'r2_runs',
                          'sl_leaderboard_entries'
                      )
                """)).fetchall()
            }
            # Only count public non-archived runs from non-banned users
            PUBLIC = "JOIN web_users u ON u.id = s.user_id WHERE s.is_public=1 AND u.is_banned=0 AND (s.is_archived=0 OR s.is_archived IS NULL)"
            game_filter = ''
            if game == 'elden_ring':
                game_filter = " AND s.game='elden_ring' AND (s.game_mode IS NULL OR s.game_mode != 'err')"
            elif game == 'err':
                game_filter = " AND (s.game='err' OR s.game_mode='err')"
            elif game in {'nrftw', 'mortal_shell_2', 'remnant_2', 'crimson_desert'}:
                game_filter = " AND s.game=:stats_game"
            query_params = {
                'stats_game': game,
            } if game_filter == " AND s.game=:stats_game" else {}
            if 'sl_collection_sessions' in available_tables:
                stats['total_runs'] = db.execute(text(
                    f'SELECT COUNT(*) FROM sl_collection_sessions s {PUBLIC}{game_filter}'
                ), query_params).scalar() or 0
                stats['active_runs'] = db.execute(text(
                    f'SELECT COUNT(*) FROM sl_collection_sessions s {PUBLIC}{game_filter} AND s.ended_at IS NULL'
                ), query_params).scalar() or 0
                stats['total_deaths'] = db.execute(text(
                    f'SELECT COALESCE(SUM(s.death_count),0) FROM sl_collection_sessions s {PUBLIC}{game_filter}'
                ), query_params).scalar() or 0
                if 'sl_session_bosses' in available_tables:
                    stats['bosses_killed'] = db.execute(text(
                        f'SELECT COUNT(*) FROM sl_session_bosses sb '
                        f'JOIN sl_collection_sessions s ON s.id=sb.session_id {PUBLIC}{game_filter} AND sb.is_defeated=1'
                    ), query_params).scalar() or 0
                if 'sl_collection_item_status' in available_tables:
                    stats['items_collected'] = db.execute(text(
                        f'SELECT COUNT(*) FROM sl_collection_item_status si '
                        f'JOIN sl_collection_sessions s ON s.id=si.session_id {PUBLIC}{game_filter} AND si.is_collected=1'
                    ), query_params).scalar() or 0
            if game in {'all', 'elden_ring'} and 'sl_er_builds' in available_tables:
                stats['total_builds'] += db.execute(text(
                    'SELECT COUNT(*) FROM sl_er_builds WHERE is_public=1'
                )).scalar() or 0
            if game in {'all', 'err'} and 'sl_err_builds' in available_tables:
                stats['total_builds'] += db.execute(text(
                    'SELECT COUNT(*) FROM sl_err_builds WHERE is_public=1'
                )).scalar() or 0
            if game in {'all', 'nrftw'} and 'sl_builds_v2' in available_tables:
                stats['total_builds'] += db.execute(text(
                    "SELECT COUNT(*) FROM sl_builds_v2 "
                    "WHERE game_key='no_rest_for_the_wicked' AND is_public=1"
                )).scalar() or 0
            if game in {'all', 'mortal_shell_2'} and 'ms2_builds' in available_tables:
                stats['total_builds'] += db.execute(text(
                    'SELECT COUNT(*) FROM ms2_builds WHERE is_public=1'
                )).scalar() or 0
            if game in {'all', 'remnant_2'} and 'r2_builds' in available_tables:
                stats['total_builds'] += db.execute(text(
                    'SELECT COUNT(*) FROM r2_builds WHERE is_public=1'
                )).scalar() or 0
            if 'sl_collection_sessions' in available_tables:
                stats['leaderboard'] = db.execute(text(
                    'SELECT COUNT(DISTINCT s.user_id) '
                    'FROM sl_collection_sessions s '
                    'JOIN web_users u ON u.id=s.user_id '
                    'WHERE s.is_public=1 AND u.is_banned=0 '
                    'AND (s.is_archived=0 OR s.is_archived IS NULL)'
                    f'{game_filter}'
                ), query_params).scalar() or 0
            if game in {'all', 'remnant_2'} and 'r2_runs' in available_tables:
                r2 = db.execute(text("""
                    SELECT COUNT(*) AS total_runs,
                           COALESCE(SUM(CASE WHEN r.is_active=1 THEN 1 ELSE 0 END),0) AS active_runs,
                           COALESCE(SUM(r.death_count),0) AS total_deaths,
                           COALESCE(SUM(r.bosses_killed),0) AS bosses_killed,
                           COALESCE(SUM(r.items_found),0) AS items_collected,
                           COUNT(DISTINCT r.user_id) AS leaderboard
                    FROM r2_runs r
                    JOIN web_users u ON u.id=r.user_id
                    WHERE r.is_public=1 AND u.is_banned=0
                """)).mappings().first()
                for key in (
                    'total_runs', 'active_runs', 'total_deaths',
                    'bosses_killed', 'items_collected', 'leaderboard',
                ):
                    stats[key] += int((r2 or {}).get(key) or 0)
    except Exception as e:
        logger.warning('soulslike stats query failed for %s: %s', game, e)
    return stats


@ensure_csrf_cookie
@add_web_user_context
def soulslike_hub(request):
    """Journey-first SoulsLike landing page with live member context."""
    stats = _load_soulslike_stats('all')
    from .soulslike_games import (
        get_soulslike_community_games,
        get_soulslike_games,
    )

    active_journey = None
    if request.web_user:
        try:
            with get_db_session() as db:
                row = db.execute(text("""
                    SELECT s.session_token, s.build_name, s.game,
                           COALESCE(s.game_mode, 'vanilla') AS game_mode,
                           COALESCE(s.death_count, 0) AS deaths,
                           COALESCE(s.longest_life_sec, 0) AS longest_life,
                           (SELECT COUNT(*) FROM sl_session_bosses sb
                            WHERE sb.session_id=s.id
                              AND sb.is_defeated=1) AS bosses_killed,
                           (SELECT COUNT(*) FROM sl_session_bosses sb
                            WHERE sb.session_id=s.id) AS bosses_total,
                           (SELECT COUNT(*) FROM sl_collection_item_status si
                            WHERE si.session_id=s.id
                              AND si.is_collected=1) AS items_found,
                           (SELECT COUNT(*) FROM sl_collection_item_status si
                            WHERE si.session_id=s.id) AS items_total
                    FROM sl_user_preferences pref
                    JOIN sl_collection_sessions s
                      ON s.session_token
                         = pref.featured_run_token
                           COLLATE utf8mb4_general_ci
                     AND s.user_id=pref.user_id
                    WHERE pref.user_id=:user_id AND s.ended_at IS NULL
                      AND COALESCE(s.is_archived, 0) != 2
                    LIMIT 1
                """), {'user_id': request.web_user.id}).mappings().first()
                if row:
                    active_journey = dict(row)
                    active_journey['game_label'] = {
                        ('elden_ring', 'err'): 'Elden Ring Reforged',
                        ('elden_ring', 'vanilla'): 'Elden Ring',
                        ('nrftw', 'early_access'): 'No Rest for the Wicked',
                        ('mortal_shell_2', 'retail'): 'Mortal Shell II',
                    }.get(
                        (row.get('game'), row.get('game_mode')),
                        str(row.get('game') or 'SoulsLike').replace('_', ' ').title(),
                    )
                    total = int(row.get('items_total') or 0)
                    found = int(row.get('items_found') or 0)
                    active_journey['collection_percent'] = (
                        round(found * 100 / total) if total else None
                    )
                    from .soulslike_intelligence import (
                        load_owned_boss_wall_analysis,
                    )
                    analysis = load_owned_boss_wall_analysis(
                        db,
                        request.web_user.id,
                        row['session_token'],
                    ) or {}
                    wall = analysis.get('primary_wall')
                    active_journey['current_fight'] = wall
        except SQLAlchemyError as exc:
            logger.warning('SoulsLike Hub journey unavailable: %s', exc)

    soulslike_games = get_soulslike_games()
    activity_game_names = [game.name for game in soulslike_games]
    activity_feed_url = '/feed/?' + urlencode(
        [('game', name) for name in activity_game_names]
    )
    return render(request, 'questlog_web/soulslike_hub.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_hub',
        'stats': stats,
        'community_has_activity': any(int(value or 0) for value in stats.values()),
        'active_journey': active_journey,
        'soulslike_games': soulslike_games,
        'community_games': get_soulslike_community_games(),
        'activity_game_names': activity_game_names,
        'activity_feed_url': activity_feed_url,
    })


_SOULSLIKE_LIVE_GAME_PAGES = {
    'elden_ring': {
        'active_page': 'soulslike_elden_ring',
        'mode': 'elden_ring',
        'theme': 'er',
        'hero_icon': 'fa-ring',
        'builder_enabled': True,
        'show_community_stats': True,
        'eyebrow': 'The Lands Between',
        'headline': 'Your Tarnished journey, remembered.',
        'intro': 'Plan the build, track every boss and death, complete the collection, and keep the whole journey connected from first grace to final victory.',
        'dashboard_title': 'Continue through the Lands Between',
        'dashboard_items': (
            ('Character', 'Build', 'Attributes, equipment, and attack rating'),
            ('Progress', 'Bosses', 'Defeated, fighting, and deaths'),
            ('Collection', 'Manifest', 'Items found and still needed'),
            ('Live', 'EldenTracker', 'Live save tracking and stream overlays'),
        ),
        'features': (
            ('Build Planner', 'Create and share regulation-backed builds with attributes, equipment, attack rating, and derived stats.', 'fa-shield-halved', 'builder'),
            ('Death Tracker', 'Record deaths, focus bosses, follow survival time, and keep a complete history of the run.', 'fa-skull', 'runs'),
            ('Journey Collection', 'See the items and bosses recorded in each journey, what you found, and what remains for that character.', 'fa-list-check', 'runs'),
            ('EldenTracker', 'Sync runs, bosses, deaths, and live save-tracked item collections to QuestLog and stream overlays.', 'fa-display', 'tracker'),
        ),
    },
    'err': {
        'active_page': 'soulslike_err',
        'mode': 'err',
        'theme': 'err',
        'hero_icon': 'fa-wand-sparkles',
        'builder_enabled': True,
        'show_community_stats': True,
        'eyebrow': 'Elden Ring Reforged',
        'headline': 'A Reforged world needs a Reforged QuestLog.',
        'intro': 'Build around Reforged systems, track its expanded boss journey, survive Hollow, and keep affinities, fortunes, curios, and Enkindling tied to the run.',
        'dashboard_title': 'Continue your Reforged journey',
        'dashboard_items': (
            ('Character', 'Reforged Build', 'Affinities, Enkindling, and calculations'),
            ('Survival', 'Hollow', 'Deaths, recovery, and boss victories'),
            ('Progress', 'Reforged Bosses', 'Expanded encounters and history'),
            ('Live', 'EldenTracker', 'Live save tracking and stream overlays'),
        ),
        'features': (
            ('Build Planner', 'Plan with Reforged classes, affinities, Enkindling, fortunes, curios, and regulation-backed values.', 'fa-wand-sparkles', 'builder'),
            ('Death Tracker', 'Track deaths, Tarnished Fury, Hollow state, focused bosses, survival time, and recovery through the run.', 'fa-skull', 'runs'),
            ('Journey Collection', 'Track Reforged equipment, fortunes, curios, spells, and the items still needed by that character.', 'fa-list-check', 'runs'),
            ('EldenTracker', 'Sync Reforged runs, bosses, deaths, Hollow state, and live save-tracked item collections to QuestLog and stream overlays.', 'fa-display', 'tracker'),
        ),
    },
    'nrftw': {
        'active_page': 'soulslike_wicked',
        'mode': 'nrftw',
        'theme': 'nrftw',
        'hero_icon': 'fa-fire-flame-curved',
        'builder_enabled': True,
        'show_community_stats': False,
        'eyebrow': 'No Rest for the Wicked',
        'headline': 'Your journey through Sacra, remembered.',
        'intro': 'Plan a build, explore equipment and world data, track the encounters that stopped you, and keep the whole journey together.',
        'dashboard_title': 'Continue through Sacra',
        'dashboard_items': (
            ('Character', 'Build Planner', 'Attributes, equipment, runes, and gems'),
            ('Explore', 'Game Database', 'Items, weapons, armor, bosses, and world data'),
            ('Progress', 'Journeys', 'Encounters, discoveries, and run history'),
            ('Together', 'Find Players', 'Plan co-op and share the journey'),
        ),
        'features': (
            ('Build Planner', 'Create a character using the active game version’s attributes, equipment, runes, gems, and calculated values.', 'fa-shield-halved', 'builder'),
            ('Game Database', 'Search the Sacra catalog without repeating it across a separate landing page.', 'fa-table-list', 'database'),
            ('My Journeys', 'Keep sessions, encounters, discoveries, and build changes attached to the character that earned them.', 'fa-route', 'runs'),
            ('Find Players', 'Find other No Rest for the Wicked players when the journey calls for co-op.', 'fa-user-group', 'lfg'),
        ),
    },
    'mortal_shell_2': {
        'active_page': 'soulslike_mortal_shell_2',
        'mode': 'mortal_shell_2',
        'theme': 'ms2',
        'hero_icon': 'fa-mask-face',
        'builder_enabled': True,
        'show_community_stats': False,
        'eyebrow': 'Mortal Shell II',
        'headline': 'Every Shell. Every fight. One journey.',
        'intro': 'Plan your loadout, compare weapons and Tarstones, track bosses and sessions, and keep every revision tied to the run.',
        'dashboard_title': 'Continue your Mortal Shell II journey',
        'dashboard_items': (
            ('Character', 'Build Planner', 'Shells, weapons, Tarstones, and upgrades'),
            ('Explore', 'Game Database', 'Combat values, bosses, and equipment'),
            ('Progress', 'Journeys', 'Sessions, encounters, and victories'),
            ('Loadouts', 'My Builds', 'Saved ideas and revision history'),
        ),
        'features': (
            ('Build Planner', 'Build around Shells, weapons, Tarstones, and their supported upgrade paths.', 'fa-mask-face', 'builder'),
            ('Game Database', 'Browse Mortal Shell II equipment and encounters in the same focused database used by every game.', 'fa-table-list', 'database'),
            ('My Journeys', 'Track the sessions, bosses, and loadout revisions that shaped the run.', 'fa-route', 'runs'),
            ('Community Builds', 'See the loadouts other players are testing and the journey evidence attached to them.', 'fa-users', 'community_builds'),
        ),
    },
    'remnant_2': {
        'active_page': 'soulslike_remnant_2',
        'mode': 'remnant_2',
        'theme': 'remnant',
        'hero_icon': 'fa-gem',
        'builder_enabled': True,
        'show_community_stats': False,
        'eyebrow': 'Remnant 2',
        'headline': 'The World Stone remembers every journey.',
        'intro': 'Explore the version-pinned catalog and assemble a complete loadout from its gear and effects.',
        'dashboard_title': 'Remnant 2 on QuestLog',
        'dashboard_items': (
            ('Data', 'Game Database', 'The public home for the refreshed catalog'),
            ('Loadout', 'Build Planner', 'Archetypes, skills, gear, Relics, and traits'),
            ('Community', 'Player Builds', 'Save and share complete loadouts'),
            ('Matchups', 'Boss Matchups', 'Build-aware equipment comparisons'),
        ),
        'features': (
            ('Build Planner', 'Choose Archetypes, skills, weapons, mods, mutators, armor, rings, an amulet, a Relic, fragments, and traits.', 'fa-shield-halved', 'builder'),
            ('Game Database', 'Browse the complete player-facing Remnant 2 catalog.', 'fa-table-list', 'database'),
            ('Community Builds', 'Save and share Remnant 2 loadouts with the QuestLog community.', 'fa-users', 'community_builds'),
            ('Find Players', 'Connect with Remnant 2 players through QuestLog’s shared group finder.', 'fa-user-group', 'lfg'),
        ),
    },
    'dragons_dogma_2': {
        'active_page': 'soulslike_dragons_dogma_2',
        'mode': 'dragons_dogma_2',
        'theme': 'dd2',
        'hero_icon': 'fa-dragon',
        'builder_enabled': True,
        'show_community_stats': False,
        'eyebrow': "Dragon's Dogma 2",
        'headline': 'Every Arisen. Every Pawn. One journey.',
        'intro': 'Plan an Arisen or Main Pawn build, follow quests and discoveries, and keep every objective connected to the journey you are playing.',
        'dashboard_title': "Continue your Dragon's Dogma 2 journey",
        'dashboard_items': (
            ('Character', 'Build Planner', 'Vocations, equipment, skills, and augments'),
            ('Explore', 'Game Database', 'Quests, characters, monsters, and locations'),
            ('Progress', 'Journeys', 'Objectives, notes, and discoveries'),
            ('Together', 'Community', 'Builds, posts, and other players'),
        ),
        'features': (
            ('Build Planner', 'Plan an Arisen, Main Pawn, or party using vocation-compatible equipment, skills, augments, and upgrade paths.', 'fa-shield-halved', 'builder'),
            ('Game Database', 'Search quests, equipment, characters, monsters, merchants, and locations from one connected database.', 'fa-table-list', 'database'),
            ('My Journeys', 'Keep current objectives, next steps, saved records, notes, and builds attached to the playthrough.', 'fa-route', 'runs'),
            ('Find Players', 'Share discoveries, browse community builds, and find other Dragon\'s Dogma 2 players.', 'fa-user-group', 'lfg'),
        ),
    },
}


def _render_soulslike_live_game(request, game_key):
    """Render one game's home while shared tools stay reusable underneath it."""
    from .soulslike_games import get_soulslike_game

    page = _SOULSLIKE_LIVE_GAME_PAGES[game_key]
    database_urls = {
        'elden_ring': '/soulslike/database/elden-ring/',
        'err': '/soulslike/database/elden-ring-reforged/',
        'nrftw': '/soulslike/database/no-rest-for-the-wicked/',
        'mortal_shell_2': '/soulslike/database/mortal-shell-2/',
        'remnant_2': '/soulslike/database/remnant-2/',
        'dragons_dogma_2': '/soulslike/database/dragons-dogma-2/',
    }
    return render(request, 'questlog_web/soulslike_game_home.html', {
        'web_user': request.web_user,
        'active_page': page['active_page'],
        'game_profile': get_soulslike_game(
            'no_rest_for_the_wicked' if game_key == 'nrftw' else game_key
        ),
        'game_page': page,
        'game_home_database_url': database_urls[game_key],
        'game_home_builder_url': (
            f'/soulslike/builder/?game={page["mode"]}'
            if page.get('builder_enabled') else ''
        ),
        'stats': _load_soulslike_stats(game_key),
        'stats_scope': game_key,
    })


@ensure_csrf_cookie
@add_web_user_context
def soulslike_elden_ring(request):
    """Elden Ring destination with its own identity and supported tools."""
    return _render_soulslike_live_game(request, 'elden_ring')


@ensure_csrf_cookie
@add_web_user_context
def soulslike_err(request):
    """Elden Ring Reforged destination with its mod-specific systems."""
    return _render_soulslike_live_game(request, 'err')


@ensure_csrf_cookie
@add_web_user_context
def soulslike_nrftw_home(request):
    """No Rest for the Wicked destination using the shared game-home UI."""
    return _render_soulslike_live_game(request, 'nrftw')


@ensure_csrf_cookie
@add_web_user_context
def soulslike_mortal_shell_2_home(request):
    """Mortal Shell II destination using the shared game-home UI."""
    return _render_soulslike_live_game(request, 'mortal_shell_2')


@ensure_csrf_cookie
@add_web_user_context
def soulslike_remnant_2_home(request):
    """Remnant 2 destination using the shared game-home UI."""
    return _render_soulslike_live_game(request, 'remnant_2')


@ensure_csrf_cookie
@add_web_user_context
def soulslike_dragons_dogma_2_home(request):
    """Dragon's Dogma 2 destination using the shared game-home UI."""
    return _render_soulslike_live_game(request, 'dragons_dogma_2')


@ensure_csrf_cookie
@add_web_user_context
def soulslike_mortal_shell_2(request):
    """Mortal Shell II player dashboard and compact build lab."""
    from .mortal_shell_2_builds import present_snapshot, snapshot_from_row
    from .mortal_shell_2_reference import build_reference_data
    from .mortal_shell_2_releases import (
        integration_status, mortal_shell_2_boss_registry,
    )
    from .soulslike_games import get_soulslike_game

    integration = integration_status()
    references = build_reference_data(integration.get('release'))
    recent_runs = []
    latest_ms2_build = None
    if request.web_user:
        try:
            with get_db_session() as db:
                rows = db.execute(text("""
                    SELECT session_token, build_name, started_at, ended_at,
                           COALESCE(death_count, 0)
                    FROM sl_collection_sessions
                    WHERE user_id=:user_id
                      AND game='mortal_shell_2'
                      AND game_mode='retail'
                      AND COALESCE(is_archived, 0) != 2
                    ORDER BY CASE WHEN ended_at IS NULL THEN 0 ELSE 1 END,
                             started_at DESC
                    LIMIT 3
                """), {'user_id': request.web_user.id}).fetchall()
            recent_runs = [
                {
                    'token': row[0],
                    'name': row[1] or 'Mortal Shell II Run',
                    'started_label': time.strftime(
                        '%b %d, %Y', time.localtime(int(row[2]))
                    ) if row[2] else 'Date unavailable',
                    'is_active': row[3] is None,
                    'deaths': int(row[4] or 0),
                }
                for row in rows
            ]
        except SQLAlchemyError as exc:
            logger.warning('Mortal Shell II recent runs unavailable: %s', exc)

        try:
            with get_db_session() as db:
                build_row = db.execute(text("""
                    SELECT id, share_token, name, snapshot_json, updated_at
                    FROM ms2_builds
                    WHERE user_id=:user_id
                    ORDER BY updated_at DESC, id DESC
                    LIMIT 1
                """), {'user_id': request.web_user.id}).mappings().first()
            if build_row:
                loadout = present_snapshot(
                    snapshot_from_row(build_row), integration.get('release'),
                )
                latest_ms2_build = {
                    'id': int(build_row['id']),
                    'token': build_row['share_token'],
                    'name': loadout['name'],
                    'shell': (
                        loadout['shell']['name']
                        if loadout.get('shell') else 'No shell chosen'
                    ),
                    'primary': (
                        loadout['primary']['name']
                        if loadout.get('primary') else 'No primary weapon'
                    ),
                    'sidearm': (
                        loadout['sidearm']['name']
                        if loadout.get('sidearm') else 'No second weapon'
                    ),
                }
        except SQLAlchemyError as exc:
            logger.warning('Mortal Shell II latest build unavailable: %s', exc)

    hub_weapons = [{
        'id': weapon['source_id'],
        'name': weapon['name'],
        'kind': weapon['kind'],
        'metrics': [{
            'label': metric['label'],
            'mode': metric['display_mode'],
            'levels': metric['display_levels'],
        } for metric in weapon.get('enabled_metrics', [])],
        'tarstoneCount': len(weapon.get('compatible_upgrades', [])),
    } for weapon in references['weapons']]

    bosses = mortal_shell_2_boss_registry()
    boss_count = sum(1 for boss in bosses if boss.get('tier') == 'Boss')
    miniboss_count = sum(
        1 for boss in bosses if boss.get('tier') == 'Miniboss'
    )
    combat_profile_count = sum(
        bool(boss.get('combat_profile_available')) for boss in bosses
    )
    featured_bosses = sorted(
        (
            boss for boss in bosses
            if boss.get('tier') == 'Boss' and boss.get('health') is not None
        ),
        key=lambda boss: (-boss['health'], boss['name'].casefold()),
    )[:3]

    return render(request, 'questlog_web/soulslike_mortal_shell_2.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_mortal_shell_2',
        'game_profile': get_soulslike_game('mortal_shell_2'),
        'integration': integration,
        'recent_runs': recent_runs,
        'active_ms2_run': next(
            (run for run in recent_runs if run['is_active']), None,
        ),
        'latest_ms2_build': latest_ms2_build,
        'hub_weapons': hub_weapons,
        'shell_count': len(references['shells']),
        'weapon_count': len(references['weapons']),
        'tarstone_count': len({
            stone['source_id']
            for weapon in references['weapons']
            for stone in weapon.get('compatible_upgrades', [])
        } | {
            stone['source_id'] for stone in references['support_tarstones']
        }),
        'permanent_pickup_count': len(
            (references.get('permanent_pickups') or {}).get('items') or []
        ),
        'boss_count': boss_count,
        'miniboss_count': miniboss_count,
        'combat_profile_count': combat_profile_count,
        'featured_bosses': featured_bosses,
    })


@ensure_csrf_cookie
@add_web_user_context
def mortal_shell_2_data(request):
    """Staff-only diagnostics for the build-scoped MS2 data."""
    from django.core.paginator import Paginator
    from .mortal_shell_2_releases import (
        integration_status,
        installed_releases,
        reference_catalog,
    )

    if not (request.web_user and request.web_user.is_admin):
        return redirect('questlog_web_soulslike_mortal_shell_2')

    integration = integration_status()
    release = integration.get('release')
    active_release_public = None
    if release:
        summary = release.get('dataset_summary') or {}
        active_release_public = {
            'release_id': release.get('release_id'),
            'imported_at': release.get('imported_at'),
            'artifact_count': int(release.get('artifact_count') or 0),
            'dataset_files': int(summary.get('file_count') or 0),
            'dataset_rows': int(summary.get('row_count') or 0),
        }

    catalog_query = str(request.GET.get('q') or '').strip()[:100]
    catalog = reference_catalog(release)
    if catalog_query:
        needle = catalog_query.casefold()
        catalog = [
            row for row in catalog
            if needle in str(row.get('dataset') or '').casefold()
            or needle in str(row.get('source_table') or '').casefold()
        ]
    catalog_page = Paginator(catalog, 25).get_page(request.GET.get('page'))

    return render(request, 'questlog_web/mortal_shell_2_data.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_mortal_shell_2_data',
        'integration': integration,
        'active_release': active_release_public,
        'installed_release_count': len(installed_releases()),
        'catalog_query': catalog_query,
        'catalog_page': catalog_page,
        'catalog_result_count': len(catalog),
        'phases': (
            {
                'title': 'Reference library',
                'description': 'Weapons and their exact level 0–20 progression, then shells, upgrades, tarstones, seals, items, shops, quests, lore, achievements, bosses, and minibosses.',
            },
            {
                'title': 'Build tracker',
                'description': 'Save the whole loadout, preserve every meaningful revision, and compare what changed without rewriting an older setup.',
            },
            {
                'title': 'Run evidence',
                'description': 'Connect sessions, deaths, boss attempts, clears, survival, and the exact build revision used during each stretch of a run.',
            },
            {
                'title': 'Player intelligence',
                'description': 'Find boss walls and show whether a shell, weapon, or upgrade change actually helped - with evidence strength instead of guesses.',
            },
        ),
    })


@ensure_csrf_cookie
@add_web_user_context
def mortal_shell_2_weapons(request):
    """Verified current-build Mortal Shell II weapon roster."""
    from .mortal_shell_2_reference import build_reference_data
    from .mortal_shell_2_releases import (
        integration_status, mortal_shell_2_boss_registry,
    )

    integration = integration_status()
    refs = build_reference_data(integration.get('release'))
    weapon_type = str(request.GET.get('type') or 'all')[:16]
    if weapon_type not in {'all', 'melee', 'sidearm', 'support'}:
        weapon_type = 'all'
    query = str(request.GET.get('q') or '').strip()[:80]
    weapons = refs['weapons']
    if weapon_type != 'all':
        weapons = [row for row in weapons if row['kind'] == weapon_type]
    if query:
        needle = query.casefold()
        weapons = [row for row in weapons if needle in row['name'].casefold()]
    for weapon in weapons:
        weapon['primary_gain_percent'] = None
        weapon['primary_end_display'] = None
        weapon['primary_end_suffix'] = ''
        if weapon.get('enabled_metrics'):
            metric = weapon['enabled_metrics'][0]
            start, end = metric.get('level_0'), metric.get('level_max')
            if isinstance(start, (int, float)) and start and isinstance(end, (int, float)):
                weapon['primary_gain_percent'] = ((end / start) - 1) * 100
            weapon['primary_end_display'] = metric.get(
                'display_level_max', metric.get('level_max')
            )
            weapon['primary_end_suffix'] = metric.get('suffix') or ''
    return render(request, 'questlog_web/mortal_shell_2_weapons.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_mortal_shell_2_weapons',
        'integration': integration,
        'weapons': weapons,
        'weapon_type': weapon_type,
        'query': query,
        'total_weapon_count': len(refs['weapons']),
        'melee_count': len([row for row in refs['weapons'] if row['kind'] == 'melee']),
        'sidearm_count': len([row for row in refs['weapons'] if row['kind'] == 'sidearm']),
    })


@ensure_csrf_cookie
@add_web_user_context
def mortal_shell_2_bosses(request):
    """Mortal Shell II encounter roster joined to the player's run evidence."""
    from .mortal_shell_2_releases import (
        integration_status,
        mortal_shell_2_boss_registry,
    )
    from .soulslike_intelligence import load_owned_boss_wall_analysis

    integration = integration_status()
    encounters = mortal_shell_2_boss_registry()
    boss_query = str(request.GET.get('q') or '').strip()[:80]
    latest_run = None
    boss_analysis = None
    if request.web_user:
        try:
            with get_db_session() as db:
                latest_run = db.execute(text("""
                    SELECT session_token, build_name, ended_at
                    FROM sl_collection_sessions
                    WHERE user_id=:user_id
                      AND game='mortal_shell_2'
                      AND game_mode='retail'
                      AND COALESCE(is_archived, 0) != 2
                    ORDER BY CASE WHEN ended_at IS NULL THEN 0 ELSE 1 END,
                             started_at DESC
                    LIMIT 1
                """), {'user_id': request.web_user.id}).mappings().first()
                if latest_run:
                    latest_run = dict(latest_run)
                    latest_run['is_active'] = latest_run.get('ended_at') is None
                    boss_analysis = load_owned_boss_wall_analysis(
                        db, request.web_user.id, latest_run['session_token'],
                    )
        except SQLAlchemyError as exc:
            logger.warning('Mortal Shell II boss progress unavailable: %s', exc)

    progress_by_key = {}
    progress_by_name = {}
    if boss_analysis:
        progress_rows = (
            list(boss_analysis.get('walls') or [])
            + list(boss_analysis.get('conquered') or [])
        )
        for progress in progress_rows:
            key = str(progress.get('boss_key') or '').strip().casefold()
            name = str(progress.get('name') or '').strip().casefold()
            if key:
                progress_by_key[key] = progress
            if name:
                progress_by_name[name] = progress
    for encounter in encounters:
        progress = (
            progress_by_key.get(encounter['key'].casefold())
            or progress_by_name.get(encounter['name'].casefold())
        )
        encounter['progress'] = progress

    bosses = [row for row in encounters if row['tier'] == 'Boss']
    minibosses = [row for row in encounters if row['tier'] == 'Miniboss']
    profiled = [
        row for row in encounters if row.get('combat_profile_available')
    ]
    highest_health = max(
        profiled, key=lambda row: row.get('health') or 0, default=None,
    )
    return render(request, 'questlog_web/mortal_shell_2_bosses.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_mortal_shell_2_bosses',
        'integration': integration,
        'bosses': bosses,
        'minibosses': minibosses,
        'encounters': encounters,
        'latest_run': latest_run,
        'boss_analysis': boss_analysis,
        'known_reward_count': sum(bool(row['gloom_reward']) for row in encounters),
        'total_known_gloom': f"{sum(row['gloom_reward'] for row in encounters):,}",
        'combat_profile_count': len(profiled),
        'highest_health': highest_health,
        'boss_query': boss_query,
    })


@ensure_csrf_cookie
@add_web_user_context
@require_http_methods(['GET'])
def mortal_shell_2_boss_detail(request, source_id):
    """MS2-native boss matchup using the activated normalized release."""
    from .mortal_shell_2_builds import BUILD_TABLE, snapshot_from_row
    from .mortal_shell_2_matchup import build_matchup_context
    from .mortal_shell_2_releases import (
        integration_status,
        mortal_shell_2_boss_registry,
    )

    integration = integration_status()
    encounter = next((
        row for row in mortal_shell_2_boss_registry()
        if row.get('source_id') == source_id
    ), None)
    if not encounter:
        raise Http404('Mortal Shell II encounter not found')

    requested_build = _sl_public_share_token(
        request.GET.get('build'), max_length=64,
    )
    selected_build = None
    saved_builds = []
    try:
        with get_db_session() as db:
            if request.web_user:
                saved_builds = [dict(row) for row in db.execute(text(f"""
                    SELECT id, name, share_token, snapshot_json
                    FROM {BUILD_TABLE}
                    WHERE user_id=:user_id
                    ORDER BY updated_at DESC LIMIT 50
                """), {'user_id': request.web_user.id}).mappings().all()]
            if requested_build:
                params = {'token': requested_build}
                ownership = "is_public=1"
                if request.web_user:
                    ownership = "(is_public=1 OR user_id=:user_id)"
                    params['user_id'] = request.web_user.id
                selected_build = db.execute(text(f"""
                    SELECT * FROM {BUILD_TABLE}
                    WHERE share_token=:token AND {ownership}
                    LIMIT 1
                """), params).mappings().first()
    except SQLAlchemyError as exc:
        logger.warning('Mortal Shell II matchup builds unavailable: %s', exc)

    snapshot = snapshot_from_row(selected_build) if selected_build else {}
    requested_preview = str(request.GET.get('preview') or '').strip()[:64]
    preview_build_id = None
    if requested_preview and not selected_build:
        preview = (request.session.get('ms2_matchup_previews') or {}).get(
            requested_preview,
        )
        if (
            isinstance(preview, dict)
            and preview.get('boss_id') == encounter.get('source_id')
            and isinstance(preview.get('snapshot'), dict)
        ):
            snapshot = preview['snapshot']
            preview_build_id = safe_int(preview.get('build_id'), None, 1)
    if not snapshot and request.GET.get('weapon'):
        snapshot = {
            'name': 'Manual matchup',
            'character_level': safe_int(
                request.GET.get('character_level'), 1, 1, 160,
            ),
            'shell_id': str(request.GET.get('shell') or '')[:100],
            'primary_weapon_id': str(request.GET.get('weapon') or '')[:100],
            'primary_weapon_level': safe_int(
                request.GET.get('level'), 20, 0, 20,
            ),
        }
    matchup = build_matchup_context(
        encounter, snapshot, integration.get('release'),
        ng_plus=safe_int(request.GET.get('ng_plus'), 0, 0),
    )
    selected_build_id = None
    if selected_build and request.web_user:
        if int(selected_build.get('user_id') or 0) == int(request.web_user.id):
            selected_build_id = int(selected_build['id'])
    if selected_build_id is None and request.web_user:
        requested_editor_build_id = (
            safe_int(request.GET.get('edit_build'), None, 1)
            or preview_build_id
        )
        owned_build_ids = {int(row['id']) for row in saved_builds}
        if requested_editor_build_id in owned_build_ids:
            selected_build_id = requested_editor_build_id
        elif requested_preview and snapshot:
            # Previews created before build IDs were attached can still recover
            # an unchanged owned build by its complete saved snapshot.
            matching_build = next((
                row for row in saved_builds
                if snapshot_from_row(row) == snapshot
            ), None)
            if matching_build:
                selected_build_id = int(matching_build['id'])
    builder_params = {
        'game': 'mortal_shell_2',
        'boss': encounter['source_id'],
    }
    if selected_build and requested_build:
        # Carry the exact matchup build. The builder resolves an owned token
        # back to the editable record and a public token to a populated draft.
        builder_params['load'] = requested_build
    elif selected_build_id:
        builder_params['build'] = selected_build_id
    return render(request, 'questlog_web/mortal_shell_2_boss_detail.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_mortal_shell_2_bosses',
        'integration': integration,
        'boss': encounter,
        'selected_build': dict(selected_build) if selected_build else None,
        'selected_build_id': selected_build_id,
        'selected_build_token': requested_build,
        'builder_url': f"/soulslike/builder/?{urlencode(builder_params)}",
        'saved_builds': saved_builds,
        **matchup,
    })


@ensure_csrf_cookie
@add_web_user_context
def mortal_shell_2_shells(request):
    """Source-verified shell roster and memory coverage."""
    from .mortal_shell_2_reference import shell_reference_rows
    from .mortal_shell_2_releases import (
        integration_status, memory_achievement_reference,
    )

    integration = integration_status()
    shells = shell_reference_rows(integration.get('release'))
    memory_achievements = memory_achievement_reference(
        integration.get('release')
    )
    highest_cost = max(
        (row['total_memory_cost'] for row in shells), default=1,
    ) or 1
    highest_health = max(
        (row.get('shell_health') or 0 for row in shells), default=1,
    ) or 1
    highest_resistance = max(
        (row.get('resistance_average') or 0 for row in shells), default=1,
    ) or 1
    for shell in shells:
        shell['memory_achievements'] = [
            row for row in memory_achievements
            if row['shell'].casefold() == shell['name'].casefold()
        ]
        shell['memory_cost_percent'] = round(
            shell['total_memory_cost'] / highest_cost * 100,
        )
        shell['health_percent'] = round(
            (shell.get('shell_health') or 0) / highest_health * 100,
        )
        shell['resistance_percent'] = round(
            (shell.get('resistance_average') or 0)
            / highest_resistance * 100,
        )
    return render(request, 'questlog_web/mortal_shell_2_shells.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_mortal_shell_2_shells',
        'integration': integration,
        'shells': shells,
        'highest_health': int(highest_health),
        'highest_resistance': highest_resistance,
        'average_health': round(
            sum(row.get('shell_health') or 0 for row in shells)
            / max(1, len(shells)), 1,
        ),
        'upgrade_count': sum(row.get('upgrade_count') or 0 for row in shells),
    })


@ensure_csrf_cookie
@add_web_user_context
def mortal_shell_2_tarstones(request):
    """Source-verified Tarstone catalog."""
    from .mortal_shell_2_reference import tarstone_reference_rows
    from .mortal_shell_2_releases import integration_status

    integration = integration_status()
    stones = tarstone_reference_rows(integration.get('release'))
    return render(request, 'questlog_web/mortal_shell_2_tarstones.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_mortal_shell_2_tarstones',
        'integration': integration,
        'melee_stones': [row for row in stones if row['category'] == 'melee'],
        'sidearm_stones': [row for row in stones if row['category'] == 'sidearm'],
        'support_stones': [row for row in stones if row['category'] == 'support'],
    })


@ensure_csrf_cookie
@add_web_user_context
def mortal_shell_2_items(request):
    """Localized shop offerings and potion ingredients from the active build."""
    from .mortal_shell_2_reference import (
        item_reference_rows, permanent_pickup_reference, seal_reference,
    )
    from .mortal_shell_2_releases import integration_status

    integration = integration_status()
    items = item_reference_rows(integration.get('release'))
    permanent_pickups = permanent_pickup_reference()
    seals = seal_reference()
    return render(request, 'questlog_web/mortal_shell_2_items.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_mortal_shell_2_items',
        'integration': integration,
        'shop_items': [row for row in items if row['category'] == 'shop'],
        'potion_ingredients': [
            row for row in items if row['category'] == 'potion_ingredient'
        ],
        'permanent_pickups': permanent_pickups.get('items') or [],
        'permanent_pickup_tracking': permanent_pickups.get('tracking') or {},
        'permanent_pickup_boundaries': permanent_pickups.get('boundaries') or [],
        'seals': seals.get('seals') or [],
        'seal_save_warning': seals.get('save_warning') or '',
    })


@ensure_csrf_cookie
@add_web_user_context
def mortal_shell_2_weapon_detail(request, weapon_id):
    """Exact source progression for one current-build Mortal Shell II weapon."""
    from .mortal_shell_2_matchup import build_weapon_combat_context
    from .mortal_shell_2_reference import weapon_reference_detail
    from .mortal_shell_2_releases import integration_status

    integration = integration_status()
    weapon = weapon_reference_detail(weapon_id, integration.get('release'))
    if not weapon:
        raise Http404('Mortal Shell II weapon not found in the active release')
    combat = build_weapon_combat_context(
        weapon,
        integration.get('release'),
        level=safe_int(request.GET.get('level'), 20, 0, 20),
    )
    return render(request, 'questlog_web/mortal_shell_2_weapon_detail.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_mortal_shell_2_weapons',
        'integration': integration,
        'weapon': weapon,
        **combat,
    })


def _mortal_shell_2_builder_context(snapshot=None, integration=None):
    from .mortal_shell_2_reference import (
        TARSTONE_SUPPORT_SLOT_COUNT,
        TARSTONE_WEAPON_SLOT_COLORS,
        build_reference_data,
    )
    from .mortal_shell_2_releases import (
        load_release_artifact_json,
        mortal_shell_2_boss_registry,
    )

    integration = integration or {}
    refs = build_reference_data(integration.get('release'))
    base_hit_payload = load_release_artifact_json(
        'datasets/weapon_combat/weapon_combat_contract.json',
        release=integration.get('release'),
    ) or {}
    final_combat_contract = (
        base_hit_payload.get('dataset') == 'ms2_weapon_combat_contract'
    )
    if not base_hit_payload:
        base_hit_payload = load_release_artifact_json(
            'datasets/base_hit/neutral_base_hit_calculator.json',
            release=integration.get('release'),
        ) or {}
    base_hits = {
        str(row.get('weapon_id') or ''): row
        for row in base_hit_payload.get('weapons', [])
        if isinstance(row, dict) and row.get(
            'neutral_per_hit_ready' if final_combat_contract
            else 'neutral_base_hit_ready'
        ) is True
    }
    snapshot = snapshot or {}
    shells = refs['shells']
    selected_shell = next((
        row for row in shells
        if row['source_id'] == snapshot.get('shell_id')
    ), None)
    selected_bond_tier = snapshot.get('shell_bond_tier') or 0
    selected_character_level = (
        snapshot.get('character_level') or snapshot.get('shell_gloom_level') or 1
    )
    if selected_shell and not selected_shell.get('progression_supported', True):
        selected_character_level = 1
    if not selected_bond_tier and snapshot.get('shell_upgrade_levels'):
        selected_ids = set((snapshot.get('shell_upgrade_levels') or {}).keys())
        selected_bond_tier = max((
            int(upgrade.get('bond_tier') or 1)
            for upgrade in (selected_shell or {}).get('upgrades', [])
            if upgrade['source_id'] in selected_ids
        ), default=0)
    shell_count = max(1, len(shells))
    builder_data = {
        'shells': [{
            'id': row['source_id'],
            'name': row['name'],
            'fullName': row.get('full_name') or row['name'],
            'profileLabel': row.get('profile_label') or '',
            'profileWarning': row.get('profile_warning') or '',
            'progressionSupported': bool(
                row.get('progression_supported', True)
            ),
            'gloomSupported': bool(row.get('gloom_supported', True)),
            'shellPointsSupported': bool(
                row.get('shell_points_supported', True)
            ),
            'bondSupported': bool(row.get('bond_supported', True)),
            'health': row.get('shell_health') or 0,
            'resistanceAverage': row.get('resistance_average') or 0,
            'resistances': [{
                'key': item['key'],
                'label': item['label'],
                'value': item['value'],
                'display': item['display'],
            } for item in row.get('resistances', [])],
            'combatStats': [{
                'key': item['key'],
                'label': item['label'],
                'value': item['value'],
                'display': item['display'],
            } for item in row.get('combat_stats', [])],
            'ability': row.get('ability') or {},
            'edges': row.get('stat_edges', []),
            'upgradeCount': row.get('upgrade_count') or 0,
            'shellPointCapacity': row.get('shell_point_capacity') or 0,
            'upgrades': [{
                'id': upgrade['source_id'],
                'name': upgrade['name'],
                'description': upgrade.get('description') or '',
                'bondTier': upgrade.get('bond_tier') or 1,
                'maxLevel': upgrade.get('max_level') or 0,
                'calculationReady': bool(upgrade.get('calculation_ready')),
                'levels': [{
                    'level': level['level'],
                    'effect': level.get('effect') or '',
                    'metrics': [{
                        'tag': metric['tag'],
                        'label': metric['label'],
                        'value': metric['value'],
                        'display': metric['display'],
                        'calculationKey': metric.get('calculation_key') or '',
                        'calculationOperation': metric.get('calculation_operation') or '',
                    } for metric in level.get('metrics', [])],
                } for level in upgrade.get('levels', [])],
            } for upgrade in row.get('upgrades', [])],
        } for row in shells],
        'shellRoster': {
            'averageHealth': round(
                sum(row.get('shell_health') or 0 for row in shells)
                / shell_count, 1,
            ),
            'averageResistance': round(
                sum(row.get('resistance_average') or 0 for row in shells)
                / shell_count, 1,
            ),
        },
        'shellProgression': {
            'maxGlimpses': refs.get('shell_progression', {}).get(
                'max_glimpses', 27,
            ),
            'tierThresholds': refs.get('shell_progression', {}).get(
                'tier_thresholds', [1, 5, 15, 27],
            ),
        },
        'selectedBondTier': selected_bond_tier,
        'selectedCharacterLevel': selected_character_level,
        'seals': (refs.get('seals') or {}).get('seals') or [],
        'selectedSeal': snapshot.get('seal_id') or '',
        'sealSaveWarning': (refs.get('seals') or {}).get('save_warning') or '',
        'shellHealthRules': refs.get('shell_health_rules') or {},
        'bosses': [{
            'id': row['source_id'],
            'name': row['name'],
            'tier': row.get('tier') or 'Encounter',
            'health': row.get('health'),
            'poise': row.get('poise'),
        } for row in mortal_shell_2_boss_registry()],
        'weapons': [{
            'id': row['source_id'],
            'name': row['name'],
            'kind': row['kind'],
            'maxLevel': row.get('max_level') or 20,
            'baseHit': ({
                'levelMultipliers': base_hits[row['source_id']].get(
                    'damage_multipliers', []
                ),
                'components': [{
                    'id': component.get('weapon_object') or '',
                    'label': str(component.get('weapon_object') or '')
                        .removeprefix('WP_').replace('_', ' '),
                    'baseDamage': component.get('base_damage'),
                } for component in base_hits[row['source_id']].get(
                    'components' if final_combat_contract
                    else 'base_damage_components', []
                )],
            } if row['source_id'] in base_hits else None),
            'metrics': [{
                'label': metric['label'],
                'suffix': metric.get('suffix') or '',
                'mode': metric.get('display_mode') or 'multiplier',
                'levels': metric.get('display_levels') or metric.get('levels') or [],
            } for metric in row.get('enabled_metrics', [])],
            'upgrades': [{
                'id': item['source_id'],
                'name': item['name'],
                'description': item.get('description') or '',
                'category': item.get('category') or '',
                'color': item.get('color') or 'blue',
                'systemClass': item.get('system_class') or 'combat',
                'systemClassLabel': item.get('system_class_label') or 'Tarstone',
                'systemClassDescription': item.get('system_class_description') or '',
                'isFragile': bool(item.get('is_fragile')),
                'fragile': item.get('fragile'),
                'maxLevel': item.get('max_level') or 1,
                'levels': [{
                    'level': level.get('level') or 1,
                    'effect': level.get('effect') or '',
                    'metrics': level.get('metrics') or [],
                } for level in item.get('levels', [])],
            } for item in row.get('compatible_upgrades', [])],
        } for row in refs['weapons']],
        'support': [{
            'id': row['source_id'],
            'name': row['name'],
            'description': row.get('description') or '',
            'color': row.get('color') or 'blue',
            'systemClass': row.get('system_class') or 'support',
            'systemClassLabel': row.get('system_class_label') or 'Support Tarstone',
            'systemClassDescription': row.get('system_class_description') or '',
            'isFragile': bool(row.get('is_fragile')),
            'fragile': row.get('fragile'),
            'maxLevel': row.get('max_level') or 1,
            'levels': [{
                'level': level.get('level') or 1,
                'effect': level.get('effect') or '',
                'metrics': level.get('metrics') or [],
            } for level in row.get('levels', [])],
        } for row in refs['support_tarstones']],
        'selectedShellUpgrades': snapshot.get('shell_upgrade_levels') or {},
        'selectedTarstones': {
            'primary': snapshot.get('primary_tarstone_ids') or [],
            'sidearm': snapshot.get('sidearm_tarstone_ids') or [],
            'support': snapshot.get('support_tarstone_ids') or [],
        },
        'selectedTarstoneLevels': {
            'primary': snapshot.get('primary_tarstone_levels') or {},
            'sidearm': snapshot.get('sidearm_tarstone_levels') or {},
            'support': snapshot.get('support_tarstone_levels') or {},
        },
        'tarstoneSlots': {
            'primary': list(TARSTONE_WEAPON_SLOT_COLORS),
            'sidearm': list(TARSTONE_WEAPON_SLOT_COLORS),
            'support': TARSTONE_SUPPORT_SLOT_COUNT,
        },
        'tarstoneSystem': refs.get('tarstone_system') or {},
        'permanentPickups': [{
            'id': row['item_id'],
            'name': row['name'],
            'description': row.get('description') or '',
            'category': row.get('category') or '',
            'rarity': row.get('rarity') or '',
            'familiarityApplicable': bool(row.get('familiarity_applicable')),
            'thresholds': row.get('familiarity_thresholds') or [],
            'stages': [{
                'stage': stage.get('stage') or 0,
                'foundRequired': stage.get('found_count_required') or 0,
                'activeText': stage.get('active_text') or '',
                'passiveText': stage.get('passive_text') or '',
                'activeStats': stage.get('active_stats') or {},
                'passiveStats': stage.get('passive_stats') or {},
            } for stage in row.get('stages', [])],
            'calculatorReady': bool(row.get('calculator_ready')),
            'purchaseCost': row.get('purchase_cost'),
            'mediaReady': bool(row.get('media_ready')),
            'acquisitionLabel': row.get('acquisition_label') or '',
            'acquisitionCount': row.get('acquisition_count') or 0,
            'acquisitionLocations': row.get('acquisition_locations') or [],
            'calculatorBoundary': row.get('calculator_boundary') or '',
        } for row in (
            refs.get('permanent_pickups') or {}
        ).get('items', [])],
        'permanentPickupTracking': (
            refs.get('permanent_pickups') or {}
        ).get('tracking') or {},
        'permanentPickupBoundaries': (
            refs.get('permanent_pickups') or {}
        ).get('boundaries') or [],
        'selectedPermanentPickups': {
            'ownedCounts': snapshot.get(
                'permanent_pickup_owned_counts'
            ) or {},
            'foundCounts': snapshot.get(
                'permanent_pickup_found_counts'
            ) or {},
            'activeId': snapshot.get('active_permanent_pickup_id') or '',
            'passiveId': snapshot.get('passive_permanent_pickup_id') or '',
        },
        'characterProgression': refs.get('character_progression') or {},
    }
    return {
        'shells': shells,
        'weapons': refs['weapons'],
        'melee_weapons': [row for row in refs['weapons'] if row['kind'] == 'melee'],
        'sidearm_weapons': [row for row in refs['weapons'] if row['kind'] in {'sidearm', 'support'}],
        'support_tarstones': refs['support_tarstones'],
        'builder_data': builder_data,
        'snapshot': snapshot,
        'selected_primary_tarstones': set(snapshot.get('primary_tarstone_ids') or []),
        'selected_sidearm_tarstones': set(snapshot.get('sidearm_tarstone_ids') or []),
        'selected_support_tarstones': set(snapshot.get('support_tarstone_ids') or []),
        'selected_shell_upgrades': snapshot.get('shell_upgrade_levels') or {},
    }


def _requested_build_visibility(post_data):
    """Return explicit save visibility while preserving legacy form posts."""
    publish_action = post_data.get('publish_action')
    if publish_action == 'publish':
        return True
    if publish_action == 'private':
        return False
    return post_data.get('is_public') == '1'


@add_web_user_context
@ensure_csrf_cookie
@require_http_methods(['GET', 'POST'])
def mortal_shell_2_builder(request):
    """Plan MS2 anonymously; require a verified account for cloud writes."""
    import secrets as _secrets
    from .mortal_shell_2_builds import (
        BUILD_TABLE, normalize_snapshot, present_snapshot, record_version,
        snapshot_from_row,
    )
    from .mortal_shell_2_releases import (
        integration_status, mortal_shell_2_boss_registry,
    )
    from .soulslike_run_snapshots import advance_active_run_build_segments

    if request.method == 'POST':
        if not request.web_user:
            return redirect(
                f'/ql/login/?next={quote(request.get_full_path())}'
            )
        if not request.web_user.email_verified:
            separator = '&' if '?' in request.get_full_path() else '?'
            return redirect(
                request.get_full_path() + separator + 'verify_required=1'
            )

    viewer_id = request.web_user.id if request.web_user else 0

    integration = integration_status()
    valid_boss_ids = {
        str(row.get('source_id') or '')
        for row in mortal_shell_2_boss_registry()
    }
    selected_boss_id = str(
        request.POST.get('boss') if request.method == 'POST'
        else request.GET.get('boss') or ''
    )[:160]
    if selected_boss_id not in valid_boss_ids:
        selected_boss_id = ''
    build_id = safe_int(
        request.POST.get('build_id') if request.method == 'POST'
        else request.GET.get('build'),
        None, 1,
    )
    load_token = (
        _sl_public_share_token(request.GET.get('load'), max_length=64)
        if request.method == 'GET' else ''
    )
    existing = None
    source_build = None
    if build_id:
        if not request.web_user:
            raise Http404('Mortal Shell II build not found')
        try:
            with get_db_session() as db:
                existing = db.execute(text(f"""
                    SELECT * FROM {BUILD_TABLE}
                    WHERE id=:build_id AND user_id=:user_id
                """), {
                    'build_id': build_id,
                    'user_id': viewer_id,
                }).mappings().first()
        except SQLAlchemyError:
            existing = None
        if not existing:
            raise Http404('Mortal Shell II build not found')
    elif load_token:
        try:
            with get_db_session() as db:
                source_build = db.execute(text(f"""
                    SELECT * FROM {BUILD_TABLE}
                    WHERE share_token=:token
                      AND (is_public=1 OR user_id=:user_id)
                    LIMIT 1
                """), {
                    'token': load_token,
                    'user_id': viewer_id,
                }).mappings().first()
        except SQLAlchemyError:
            source_build = None
        if not source_build:
            raise Http404('Mortal Shell II build not found')
        if (
            request.web_user
            and int(source_build.get('user_id') or 0) == viewer_id
        ):
            existing = source_build
            build_id = int(source_build['id'])

    snapshot = snapshot_from_row(existing or source_build) if (
        existing or source_build
    ) else {}
    if not (existing or source_build) and request.GET.get('weapon'):
        snapshot['primary_weapon_id'] = str(request.GET['weapon'])[:100]
    if not (existing or source_build) and request.GET.get('shell'):
        snapshot['shell_id'] = str(request.GET['shell'])[:100]

    error = ''
    if request.method == 'POST':
        requested_public = _requested_build_visibility(request.POST)
        payload = {
            'name': request.POST.get('name'),
            'description': request.POST.get('description'),
            'shell_id': request.POST.get('shell_id'),
            'seal_id': request.POST.get('seal_id'),
            'shell_bond_tier': request.POST.get('shell_bond_tier'),
            'character_level': request.POST.get('character_level'),
            'shell_upgrade_levels': request.POST.getlist('shell_upgrade_levels'),
            'primary_weapon_id': request.POST.get('primary_weapon_id'),
            'primary_weapon_level': request.POST.get('primary_weapon_level'),
            'primary_tarstone_ids': request.POST.getlist('primary_tarstone_ids'),
            'primary_tarstone_levels': request.POST.getlist('primary_tarstone_levels'),
            'sidearm_weapon_id': request.POST.get('sidearm_weapon_id'),
            'sidearm_weapon_level': request.POST.get('sidearm_weapon_level'),
            'sidearm_tarstone_ids': request.POST.getlist('sidearm_tarstone_ids'),
            'sidearm_tarstone_levels': request.POST.getlist('sidearm_tarstone_levels'),
            'support_tarstone_ids': request.POST.getlist('support_tarstone_ids'),
            'support_tarstone_levels': request.POST.getlist('support_tarstone_levels'),
            'permanent_pickup_owned_counts': request.POST.getlist(
                'permanent_pickup_owned_counts'
            ),
            'permanent_pickup_found_counts': request.POST.getlist(
                'permanent_pickup_found_counts'
            ),
            'active_permanent_pickup_id': request.POST.get(
                'active_permanent_pickup_id'
            ),
            'passive_permanent_pickup_id': request.POST.get(
                'passive_permanent_pickup_id'
            ),
            'is_public': requested_public,
        }
        try:
            snapshot = normalize_snapshot(payload, integration.get('release'))
            now = int(time.time())
            release_id = str(
                (integration.get('release') or {}).get('release_id') or ''
            )[:160] or None
            with get_db_session() as db:
                if build_id:
                    locked = db.execute(text(f"""
                        SELECT * FROM {BUILD_TABLE}
                        WHERE id=:build_id AND user_id=:user_id FOR UPDATE
                    """), {
                        'build_id': build_id,
                        'user_id': request.web_user.id,
                    }).mappings().first()
                    if not locked:
                        raise ValueError('That build is no longer available.')
                    token = locked['share_token']
                    db.execute(text(f"""
                        UPDATE {BUILD_TABLE}
                        SET name=:name, description=:description,
                            snapshot_json=:snapshot, is_public=:is_public,
                            source_release_id=:release_id, updated_at=:updated_at
                        WHERE id=:build_id AND user_id=:user_id
                    """), {
                        'name': snapshot['name'],
                        'description': snapshot['description'],
                        'snapshot': json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(',', ':')),
                        'is_public': 1 if snapshot['is_public'] else 0,
                        'release_id': release_id,
                        'updated_at': now,
                        'build_id': build_id,
                        'user_id': request.web_user.id,
                    })
                else:
                    count = db.execute(text(f"""
                        SELECT COUNT(*) FROM {BUILD_TABLE} WHERE user_id=:user_id
                    """), {'user_id': request.web_user.id}).scalar() or 0
                    if count >= 50:
                        raise ValueError('You have reached the 50-build limit.')
                    token = _secrets.token_urlsafe(12)
                    db.execute(text(f"""
                        INSERT INTO {BUILD_TABLE}
                            (user_id, name, description, snapshot_json, is_public,
                             share_token, source_release_id, created_at, updated_at)
                        VALUES
                            (:user_id, :name, :description, :snapshot, :is_public,
                             :token, :release_id, :created_at, :updated_at)
                    """), {
                        'user_id': request.web_user.id,
                        'name': snapshot['name'],
                        'description': snapshot['description'],
                        'snapshot': json.dumps(snapshot, ensure_ascii=False, sort_keys=True, separators=(',', ':')),
                        'is_public': 1 if snapshot['is_public'] else 0,
                        'token': token,
                        'release_id': release_id,
                        'created_at': now,
                        'updated_at': now,
                    })
                    build_id = int(db.execute(text('SELECT LAST_INSERT_ID()')).scalar())
                version, saved = record_version(
                    db, build_id, snapshot, now,
                    reason='created' if not existing else 'save',
                )
                if saved:
                    advance_active_run_build_segments(
                        db,
                        user_id=request.web_user.id,
                        game_key='mortal_shell_2',
                        build_id=build_id,
                        build_version=version,
                        payload_json=json.dumps(
                            snapshot, ensure_ascii=False, sort_keys=True,
                            separators=(',', ':'),
                        ),
                        captured_at=now,
                    )
                journey_token = str(
                    request.POST.get('journey_token') or ''
                )[:64]
                if journey_token:
                    from .views_soulslike import attach_owned_journey_build
                    link_result = attach_owned_journey_build(
                        db,
                        user_id=request.web_user.id,
                        token=journey_token,
                        build_id=build_id,
                    )
                    if not link_result['ok']:
                        raise ValueError(link_result['error'])
                db.commit()
            if request.POST.get('builder_action') == 'save_and_test':
                boss_id = str(request.POST.get('matchup_boss') or '')[:160]
                if boss_id in valid_boss_ids:
                    return redirect(
                        '/soulslike/mortal-shell-2/bosses/'
                        f'{quote(boss_id, safe="")}/?build={quote(token, safe="")}'
                    )
            save_status = 'saved' if saved else 'unchanged'
            if request.POST.get('builder_action') == 'start_run':
                return redirect(
                    f'/soulslike/mortal-shell-2/builds/{token}/'
                    f'?{save_status}=1&start=1'
                )
            # A normal save should keep the player in the editor, just like
            # QuestLog's other builders. The build page is a separate summary
            # destination, not the post-save landing page.
            builder_query = urlencode({
                'game': 'mortal_shell_2',
                'build': build_id,
                save_status: 1,
                **({'boss': selected_boss_id} if selected_boss_id else {}),
            })
            return redirect(f'/soulslike/builder/?{builder_query}')
        except ValueError as exc:
            error = str(exc)
        except SQLAlchemyError:
            logger.exception(
                'Could not save MS2 build for user %s', request.web_user.id,
            )
            error = 'QuestLog could not save this build. Please try again.'

    builder_saved_builds = []
    if request.web_user:
        try:
            with get_db_session() as db:
                saved_rows = db.execute(text(f"""
                    SELECT * FROM {BUILD_TABLE}
                    WHERE user_id=:user_id ORDER BY updated_at DESC LIMIT 100
                """), {'user_id': viewer_id}).mappings().all()
            for saved_row in saved_rows:
                loadout = present_snapshot(
                    snapshot_from_row(saved_row), integration.get('release'),
                )
                shell_name = (
                    (loadout.get('shell') or {}).get('name') or 'No Shell'
                )
                primary_name = (
                    (loadout.get('primary') or {}).get('name')
                    or 'No Primary weapon'
                )
                builder_saved_builds.append({
                    'name': loadout.get('name') or 'Untitled build',
                    'load_param': 'build',
                    'load_value': saved_row['id'],
                    'meta': f'{shell_name} · {primary_name}',
                    'is_public': bool(saved_row['is_public']),
                })
        except SQLAlchemyError:
            logger.exception(
                'Could not load MS2 builder saves for user %s',
                viewer_id,
            )

    from .views_soulslike import builder_journey_context
    context = _mortal_shell_2_builder_context(snapshot, integration)
    context.update({
        'web_user': request.web_user,
        'active_page': 'soulslike_mortal_shell_2_builder',
        'integration': integration,
        'build_id': build_id,
        'build_share_token': existing['share_token'] if existing else '',
        'is_editing': bool(existing),
        'error': error,
        'ms2_builder_mode': True,
        'builder_game': 'mortal_shell_2',
        'builder_saved_builds': builder_saved_builds,
        'builder_saved_build_game': 'mortal_shell_2',
        'builder_saved_build_context': (
            urlencode({'boss': selected_boss_id}) if selected_boss_id else ''
        ),
        'builder_my_builds_url': '/soulslike/mortal-shell-2/builds/',
        'builder_public_builds_url': '/soulslike/builds/?game=mortal_shell_2',
        'selected_boss_id': selected_boss_id,
        **builder_journey_context(request, 'mortal_shell_2'),
    })
    return render(request, 'questlog_web/mortal_shell_2_builder.html', context)


@web_verified_required
@require_http_methods(['DELETE', 'POST'])
def mortal_shell_2_build_delete(request, build_id):
    """Delete one account-owned Mortal Shell II build and its revisions."""
    from .mortal_shell_2_builds import BUILD_TABLE, VERSION_TABLE

    build_id = safe_int(build_id, 0, 1)
    if not build_id:
        return JsonResponse({'error': 'Invalid build id'}, status=400)
    now = int(time.time())
    with get_db_session() as db:
        build = db.execute(text(f"""
            SELECT id, name FROM {BUILD_TABLE}
            WHERE id=:build_id AND user_id=:user_id
        """), {
            'build_id': build_id,
            'user_id': request.web_user.id,
        }).mappings().first()
        if not build:
            return JsonResponse({'error': 'Build not found'}, status=404)
        db.execute(text("""
            UPDATE sl_collection_sessions
            SET ended_at=:now, is_archived=1
            WHERE user_id=:user_id AND ended_at IS NULL
              AND game='mortal_shell_2'
              AND (
                build_id=:build_id
                OR (build_id IS NULL AND build_name=:build_name)
              )
        """), {
            'now': now,
            'user_id': request.web_user.id,
            'build_id': build_id,
            'build_name': build['name'],
        })
        db.execute(
            text(f'DELETE FROM {VERSION_TABLE} WHERE build_id=:build_id'),
            {'build_id': build_id},
        )
        result = db.execute(text(f"""
            DELETE FROM {BUILD_TABLE}
            WHERE id=:build_id AND user_id=:user_id
        """), {
            'build_id': build_id,
            'user_id': request.web_user.id,
        })
        db.commit()
    return JsonResponse({'ok': bool(result.rowcount)})


@add_web_user_context
@ensure_csrf_cookie
@require_http_methods(['POST'])
def mortal_shell_2_matchup_preview(request):
    """Calculate an unsaved MS2 loadout without requiring an account."""
    from .mortal_shell_2_builds import normalize_snapshot
    from .mortal_shell_2_matchup import build_matchup_context
    from .mortal_shell_2_releases import (
        active_release, mortal_shell_2_boss_registry,
    )

    try:
        payload = json.loads(request.body.decode('utf-8'))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({'error': 'Invalid matchup request.'}, status=400)
    if not isinstance(payload, dict):
        return JsonResponse({'error': 'Invalid matchup request.'}, status=400)
    boss_id = str(payload.pop('boss_id', '') or '')[:160]
    editor_build_id = safe_int(payload.pop('build_id', None), None, 1)
    encounter = next((
        row for row in mortal_shell_2_boss_registry()
        if str(row.get('source_id') or '') == boss_id
    ), None)
    if not encounter:
        return JsonResponse({'error': 'Choose a valid Mortal Shell II boss.'}, status=400)
    release = active_release()
    raw_leech_stacks = payload.pop('temporary_leech_stacks', 0)
    try:
        snapshot = normalize_snapshot(payload, release)
    except ValueError as exc:
        return JsonResponse({'error': str(exc)}, status=400)
    matchup = build_matchup_context(
        encounter, snapshot, release,
        temporary_state={'leech_stacks': raw_leech_stacks},
    )
    base_hit = matchup['base_hit']
    preview_token = ''
    if hasattr(request, 'session'):
        import secrets as _secrets
        preview_token = _secrets.token_urlsafe(12)
        previews = dict(request.session.get('ms2_matchup_previews') or {})
        previews[preview_token] = {
            'boss_id': boss_id,
            'build_id': editor_build_id,
            'snapshot': snapshot,
        }
        request.session['ms2_matchup_previews'] = dict(
            list(previews.items())[-4:]
        )
    return JsonResponse({
        'boss': {
            'id': encounter.get('source_id'),
            'name': encounter.get('name'),
            'health': matchup['boss'].get('health'),
            'health_display': matchup['boss'].get('health_display'),
            'unmodified_health': matchup['boss'].get('unmodified_health'),
            'health_adjustment_label': matchup['boss'].get(
                'health_adjustment_label'
            ),
            'poise': matchup['boss'].get('poise'),
            'poise_display': matchup['boss'].get('poise_display'),
        },
        'loadout': matchup.get('loadout'),
        'base_hit': base_hit,
        'sidearm_hit': matchup.get('sidearm_hit'),
        'break_matchup': matchup.get('break_matchup'),
        'status_plan': matchup.get('status_plan'),
        'boss_progression': matchup.get('boss_progression'),
        'preview_token': preview_token,
    })


def mortal_shell_2_builder_legacy_redirect(request):
    """Keep old MS2 builder bookmarks working on the canonical builder URL."""
    params = request.GET.copy()
    params['game'] = 'mortal_shell_2'
    target = f"/soulslike/builder/?{params.urlencode()}"
    return redirect(
        target,
        permanent=True,
        preserve_request=request.method not in {'GET', 'HEAD'},
    )


@web_verified_required
@add_web_user_context
def mortal_shell_2_my_builds(request):
    from .mortal_shell_2_builds import BUILD_TABLE, present_snapshot, snapshot_from_row
    from .mortal_shell_2_releases import integration_status

    integration = integration_status()
    rows = []
    try:
        with get_db_session() as db:
            stored = db.execute(text(f"""
                SELECT * FROM {BUILD_TABLE}
                WHERE user_id=:user_id ORDER BY updated_at DESC LIMIT 50
            """), {'user_id': request.web_user.id}).mappings().all()
        for row in stored:
            rows.append({
                **dict(row),
                'loadout': present_snapshot(
                    snapshot_from_row(row), integration.get('release'),
                ),
            })
    except SQLAlchemyError:
        logger.exception('Could not load MS2 builds for user %s', request.web_user.id)
    return render(request, 'questlog_web/mortal_shell_2_builds.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_mortal_shell_2_builds',
        'integration': integration,
        'builds': rows,
    })


@ensure_csrf_cookie
@add_web_user_context
@require_http_methods(['GET'])
def mortal_shell_2_build_detail(request, share_token):
    from .mortal_shell_2_builds import (
        BUILD_TABLE, VERSION_TABLE, present_snapshot, snapshot_from_row,
    )
    from .mortal_shell_2_releases import integration_status

    share_token = _sl_public_share_token(share_token, max_length=64)
    if not share_token:
        raise Http404('Mortal Shell II build not found')
    integration = integration_status()
    with get_db_session() as db:
        build = db.execute(text(f"""
            SELECT * FROM {BUILD_TABLE} WHERE share_token=:token LIMIT 1
        """), {'token': share_token}).mappings().first()
        if not build:
            raise Http404('Mortal Shell II build not found')
        is_owner = bool(request.web_user and request.web_user.id == build['user_id'])
        if not build['is_public'] and not is_owner:
            raise Http404('Mortal Shell II build not found')
        versions = db.execute(text(f"""
            SELECT version_number, snapshot_json, changes_json, created_at
            FROM {VERSION_TABLE}
            WHERE build_id=:build_id ORDER BY version_number DESC
        """), {'build_id': build['id']}).mappings().all()

    accessible_versions = versions if is_owner else versions[:2]
    requested = safe_int(request.GET.get('version'), None, 1)
    selected = next(
        (
            row for row in accessible_versions
            if int(row['version_number']) == requested
        ),
        accessible_versions[0] if accessible_versions else None,
    )
    selected_snapshot = snapshot_from_row(selected) if selected else snapshot_from_row(build)
    version_rows = []
    for index, row in enumerate(versions):
        try:
            changes = json.loads(row['changes_json'] or '[]')
        except (TypeError, ValueError, json.JSONDecodeError):
            changes = []
        version_rows.append({
            'version': int(row['version_number']),
            'created_label': time.strftime(
                '%b %d, %Y at %I:%M %p', time.localtime(int(row['created_at']))
            ),
            'changes': changes,
            'status': 'Current' if index == 0 else ('Old' if index == 1 else 'Archived'),
        })
    return render(request, 'questlog_web/mortal_shell_2_build_detail.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_mortal_shell_2_builds',
        'integration': integration,
        'build': build,
        'loadout': present_snapshot(selected_snapshot, integration.get('release')),
        'versions': version_rows if is_owner else version_rows[:2],
        'selected_version': int(selected['version_number']) if selected else 1,
        'is_owner': is_owner,
        'saved': request.GET.get('saved') == '1',
        'unchanged': request.GET.get('unchanged') == '1',
        'autostart': request.GET.get('start') == '1',
        'run_payload': {
            'game': 'mortal_shell_2',
            'game_mode': 'retail',
            'build_id': int(build['id']),
            'build_name': str(build['name'] or 'Mortal Shell II Build'),
            'timing_mode': 'manual',
            'spoiler_mode': 'blind',
            'items': [],
        } if is_owner else None,
    })


def api_sl_hub_stats(request):
    """Return public activity for all games or one supported game."""
    from .soulslike_games import get_soulslike_community_games
    game = request.GET.get('game', 'all')[:32]
    supported_games = {
        item['key'] for item in get_soulslike_community_games()
        if item.get('available', True)
    }
    if game not in {'all', *supported_games}:
        return JsonResponse({'error': 'unsupported game'}, status=404)
    return JsonResponse(_load_soulslike_stats(game))


# ============================================================================
# SURVIVAL HUB
# ============================================================================

@ensure_csrf_cookie
@add_web_user_context
def survival_hub(request):
    """Survival and hosted-games landing page.

    The hosted-game catalog is driven by the same SiteActivityGame records used
    by Hosted Games. Game-specific analytics live on each game's Realm page.
    """
    from app.models import SiteActivityGame
    from app.views import get_cached_instance_data

    hosted_games = []
    survival_activity_games = []
    try:
        with get_db_session() as db:
            db_games = (
                db.query(SiteActivityGame)
                .filter(
                    SiteActivityGame.is_active == True,
                    SiteActivityGame.display_on.in_(['hosted', 'both']),
                )
                .order_by(SiteActivityGame.sort_order)
                .all()
            )
            survival_activity_games = list(dict.fromkeys(
                game.display_name for game in db_games if game.display_name
            ))
            if 'Palworld' not in survival_activity_games:
                survival_activity_games.append('Palworld')

            # Never hold the initial HTML response open for AMP. Cached status
            # is enough for the first paint; the browser refreshes it after
            # load through the existing status endpoint.
            for game in db_games:
                if not game.amp_instance_id:
                    continue
                cached_status = get_cached_instance_data(game.amp_instance_id) or {}
                status_known = bool(cached_status)
                live_now = bool(cached_status.get('live_now', False))
                hosted_games.append({
                    'id': game.game_key,
                    'name': game.display_name,
                    'steam_appid': game.steam_appid,
                    'steam_header_url': game.steam_header_url,
                    'custom_img': game.custom_img,
                    'online': cached_status.get('online', '-'),
                    'max': cached_status.get('max', '-'),
                    'live_now': live_now,
                    'status_known': status_known,
                    'status_label': cached_status.get('status_label') or (
                        'Online' if live_now else 'Offline' if status_known
                        else 'Checking status'
                    ),
                })

    except Exception as e:
        logger.warning('survival_hub: hosted-game query failed: %s', e)
    return render(request, 'questlog_web/survival_hub.html', {
        'web_user': request.web_user,
        'active_page': 'survival_hub',
        'hosted_games': hosted_games,
        'activity_game_names': survival_activity_games,
        'activity_feed_url': '/feed/?' + urlencode(
            [('game', name) for name in survival_activity_games]
        ),
    })


@ensure_csrf_cookie
@add_web_user_context
def survival_enshrouded(request):
    """ShroudQuest community hub backed by public server and world-save facts."""
    from app.models import SiteActivityGame
    from app.views import get_cached_instance_data
    from .enshrouded_realm import realm_snapshot
    from .models import WebCommunityEvent
    from .realm_status import backup_status_for

    realm = realm_snapshot()
    realm.update({
        'instance_name': None,
        'live': {
            'state': 'unknown', 'label': 'Checking server status',
            'online': None, 'max': realm.get('config', {}).get('slot_count'),
        },
        'backup': {'state': 'unknown', 'label': 'Awaiting backup report'},
    })
    lfg_groups = []
    game_nights = []
    communities = []

    try:
        with get_db_session() as db:
            game = db.query(SiteActivityGame).filter(
                SiteActivityGame.is_active == True,
                or_(
                    func.lower(SiteActivityGame.display_name).like('%enshrouded%'),
                    func.lower(SiteActivityGame.game_key).like('%enshrouded%'),
                    func.lower(SiteActivityGame.amp_instance_id).like('%shroudquest%'),
                ),
            ).order_by(SiteActivityGame.sort_order, SiteActivityGame.id).first()

            if game and game.amp_instance_id:
                realm['instance_name'] = game.amp_instance_id
                cached = get_cached_instance_data(game.amp_instance_id) or {}
                if cached:
                    online = cached.get('online')
                    capacity = cached.get('max')
                    live_now = bool(cached.get('live_now'))
                    realm['live'] = {
                        'state': 'online' if live_now else 'offline',
                        'label': cached.get('status_label') or ('Online now' if live_now else 'Offline'),
                        'online': None if online == '-' else online,
                        'max': (
                            realm.get('config', {}).get('slot_count')
                            if capacity in (None, '-') else capacity
                        ),
                    }
                realm['backup'] = backup_status_for(game.amp_instance_id)

            lfg_rows = db.query(WebLFGGroup).filter(
                func.lower(WebLFGGroup.game_name) == 'enshrouded',
                WebLFGGroup.status.in_(['open', 'full']),
                WebLFGGroup.allow_network_discovery == True,
            ).order_by(
                WebLFGGroup.scheduled_time.asc(), WebLFGGroup.created_at.desc(),
            ).limit(4).all()
            lfg_groups = [{
                'title': group.title,
                'current_size': group.current_size,
                'group_size': group.group_size,
                'scheduled_time': group.scheduled_time,
                'url': f'/lfg/{group.share_token}/' if group.share_token else f'/lfg/{group.id}/',
            } for group in lfg_rows]

            now_ts = int(time.time())
            event_rows = db.query(WebCommunityEvent, WebCommunity).join(
                WebCommunity, WebCommunity.id == WebCommunityEvent.community_id,
            ).filter(
                func.lower(WebCommunityEvent.game_tag_name) == 'enshrouded',
                WebCommunityEvent.is_cancelled == False,
                WebCommunityEvent.starts_at >= now_ts,
                WebCommunity.is_active == True,
                WebCommunity.is_banned == False,
                WebCommunity.allow_discovery == True,
            ).order_by(WebCommunityEvent.starts_at.asc()).limit(4).all()
            game_nights = [{
                'title': event.title,
                'starts_at': event.starts_at,
                'community_name': community.name,
                'community_url': f'/communities/{_community_slug(community.name)}/',
            } for event, community in event_rows]

            community_rows = db.query(WebCommunity).filter(
                WebCommunity.is_active == True,
                WebCommunity.is_banned == False,
                WebCommunity.allow_discovery == True,
                func.lower(WebCommunity.games).like('%enshrouded%'),
            ).order_by(WebCommunity.member_count.desc()).limit(24).all()
            primary_communities = {}
            for community in community_rows:
                platform = getattr(community.platform, 'value', str(community.platform or ''))
                key = (
                    f'group:{community.community_group_id}'
                    if community.community_group_id
                    else f'name:{_community_slug(community.name)}'
                )
                priority = (
                    1 if community.is_primary else 0,
                    1 if platform == 'discord' else 0,
                    int(community.member_count or 0),
                )
                if key not in primary_communities or priority > primary_communities[key][0]:
                    primary_communities[key] = (priority, community)
            rows = sorted(
                (entry[1] for entry in primary_communities.values()),
                key=lambda community: int(community.member_count or 0),
                reverse=True,
            )[:6]
            communities = [{
                'name': community.name,
                'member_count': community.member_count or 0,
                'url': f'/communities/{_community_slug(community.name)}/',
            } for community in rows]
    except Exception as exc:
        logger.warning('survival_enshrouded: hub data unavailable: %s', exc)

    return render(request, 'questlog_web/survival_enshrouded.html', {
        'web_user': request.web_user,
        'active_page': 'survival_enshrouded',
        'realm': realm,
        'enshrouded_lfg_groups': lfg_groups,
        'enshrouded_game_nights': game_nights,
        'enshrouded_communities': communities,
        'activity_game_names': ['Enshrouded'],
        'activity_feed_url': '/feed/?' + urlencode({'game': 'Enshrouded'}),
    })


def _palworld_display_name(character_id: str) -> tuple[str, bool]:
    """Palworld's raw CharacterID is a CamelCase code (e.g. 'KendoFrog',
    'BOSS_LeafMomonga') - not something to show a player directly. Splits
    CamelCase into spaced words and strips the BOSS_ prefix, returning
    (display_name, is_boss) so the template can badge boss variants instead of
    showing an ugly raw prefix."""
    is_boss = character_id.startswith('BOSS_') or character_id.lower().startswith('boss_')
    name = character_id[5:] if is_boss else character_id
    name = re.sub(r'[_-]+', ' ', name)
    # Insert spaces at CamelCase and acronym boundaries, then normalize any
    # remaining internal separators without altering player-entered names.
    spaced = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', name)
    spaced = re.sub(r'(?<=[A-Z])(?=[A-Z][a-z])', ' ', spaced)
    spaced = re.sub(r'\s+', ' ', spaced).strip()
    return spaced, is_boss


_PALWORLD_ELEMENT_LABELS = {
    'aqua': 'Water',
    'dark': 'Dark',
    'dragon': 'Dragon',
    'earth': 'Earth',
    'fire': 'Fire',
    'ice': 'Ice',
    'leaf': 'Grass',
    'normal': 'Neutral',
    'thunder': 'Electric',
}


def _palworld_display_passive(raw_value: str) -> str:
    """Turn a save-file passive ID into readable, factual UI text.

    This intentionally describes the encoded effect family and level rather
    than guessing a localized in-game trait name.  It keeps the snapshot useful
    across game updates while ensuring internal underscores, hyphens, and PAL
    namespace markers never leak into the public page.
    """
    value = str(raw_value or '').strip()
    if not value:
        return ''

    original = value
    value = re.sub(r'^PAL[_-]?', '', value, flags=re.IGNORECASE)
    value = re.sub(r'[_-]?PAL$', '', value, flags=re.IGNORECASE)

    # Element traits encode their level before an optional PAL suffix.
    element_match = re.fullmatch(
        r'Element(Boost|Resist)[_-]([A-Za-z]+)[_-](\d+)',
        value,
        flags=re.IGNORECASE,
    )
    if element_match:
        family, element_code, level = element_match.groups()
        element = _PALWORLD_ELEMENT_LABELS.get(element_code.lower(), element_code.title())
        effect = 'Damage' if family.lower() == 'boost' else 'Damage Reduction'
        return f'{element} {effect} Level {int(level)}'

    # Most scalable traits use Up/Down plus a numeric tier.  Keep negative
    # direction visible where it changes meaning.
    tier_match = re.search(r'[_-]?(up|down)[_-]?(\d+)$', value, flags=re.IGNORECASE)
    direction = None
    level = None
    if tier_match:
        direction = tier_match.group(1).lower()
        level = int(tier_match.group(2))
        value = value[:tier_match.start()]

    normalized_key = re.sub(r'[^a-z0-9]+', '', value.casefold())
    known_labels = {
        'allattack': 'Attack',
        'attackspeed': 'Attack Speed',
        'coolspeed': 'Cooldown Speed',
        'cooltimereduction': 'Cooldown Reduction',
        'craftspeed': 'Work Speed',
        'deffence': 'Defense',
        'defense': 'Defense',
        'fullstomach': 'Hunger',
        'maxinventoryweight': 'Carrying Capacity',
        'movespeed': 'Movement Speed',
        'mutationpalimmortal': 'Immortal',
        'sanity': 'Sanity Drain',
        'shotattack': 'Attack',
        'stamina': 'Stamina',
    }
    label = known_labels.get(normalized_key)
    if not label:
        value = re.sub(r'[_-]+', ' ', value)
        value = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', value)
        value = re.sub(r'(?<=[A-Z])(?=[A-Z][a-z])', ' ', value)
        label = re.sub(r'\s+', ' ', value).strip()
        label = re.sub(r'\bPal\b', '', label, flags=re.IGNORECASE)
        label = re.sub(r'\s+', ' ', label).strip()

    if direction == 'down':
        label += ' Reduction' if label == 'Sanity Drain' else ' Penalty'
    if level is not None:
        label += f' Level {level}'

    # Final guard for unexpected new identifiers introduced by a game update.
    label = re.sub(r'[_-]+', ' ', label)
    label = re.sub(r'\s+', ' ', label).strip()
    return label or re.sub(r'[_-]+', ' ', original)


@ensure_csrf_cookie
@add_web_user_context
def survival_palworld(request):
    """Palworld Realm page backed by save snapshots and QuestControl."""
    from datetime import datetime, timezone

    from .models import WebCommunityEvent
    from .palworld_breeding import planner_payload
    from .realm_status import (
        backup_archive_status,
        backup_status_for,
        find_latest_backup_archive,
        find_palworld_level_save,
        next_schedule_utc,
        palworld_rest_status,
        palworld_watchdog_events,
    )

    context_data = {
        'best_pals': [], 'top_catchers': [], 'top_levels': [],
        'guilds': [], 'breeding_candidates': [], 'snapshot': None,
        'breeding_planner': planner_payload(),
        'realm': {
            'instance_name': None,
            'live': {'state': 'unknown', 'label': 'Status unavailable', 'online': None, 'max': None},
            'world_save': None,
            'backup': {'state': 'unknown', 'label': 'Awaiting backup report'},
            'mirror_backup': {'state': 'unknown', 'label': 'Awaiting mirror report'},
            'next_backup_iso': None,
            'automatic_restart': False,
            'events': [],
        },
        'palworld_lfg_groups': [], 'palworld_game_nights': [],
        'palworld_communities': [],
    }
    try:
        official_live_status = palworld_rest_status()
        if official_live_status:
            context_data['realm']['live'] = official_live_status
    except Exception as exc:
        logger.warning('survival_palworld: live REST status unavailable: %s', exc)
    try:
        with get_db_session() as db:
            config_row = db.execute(text(
                "SELECT instance_name, amp_log_dir, backups_enabled, backup_hour, backup_minute, "
                "       backup_days, backup_wait_after_stop_sec, backup_wait_after_backup_sec, "
                "       backup_wait_after_start_sec "
                "FROM gamebot_configs "
                "WHERE LOWER(game_type) LIKE '%palworld%' OR LOWER(instance_name) LIKE '%palpagos%' "
                "ORDER BY configured DESC, updated_at DESC LIMIT 1"
            )).fetchone()
            instance_name = config_row[0] if config_row else None
            amp_log_dir = config_row[1] if config_row else None
            context_data['realm']['instance_name'] = instance_name

            # Realm operations are supplemental to the save snapshot. Keep each
            # filesystem/status source isolated so an inaccessible backup path,
            # malformed status file, or schedule issue can never suppress the
            # Palworld analytics loaded below.
            if instance_name:
                try:
                    level_save = find_palworld_level_save(instance_name, amp_log_dir)
                    if level_save:
                        saved_at = int(level_save.stat().st_mtime)
                        age_seconds = max(0, int(time.time()) - saved_at)
                        context_data['realm']['world_save'] = {
                            'saved_at': saved_at,
                            'age_seconds': age_seconds,
                            'state': 'fresh' if age_seconds <= 15 * 60 else ('aging' if age_seconds <= 60 * 60 else 'stale'),
                        }
                except Exception as exc:
                    logger.warning('survival_palworld: world-save status unavailable: %s', exc)

                try:
                    context_data['realm']['backup'] = backup_archive_status(
                        find_latest_backup_archive(instance_name, amp_log_dir)
                    )
                except Exception as exc:
                    logger.warning('survival_palworld: backup archive status unavailable: %s', exc)

                try:
                    context_data['realm']['mirror_backup'] = backup_status_for(instance_name)
                except Exception as exc:
                    logger.warning('survival_palworld: mirror backup status unavailable: %s', exc)

                try:
                    context_data['realm']['events'] = palworld_watchdog_events()
                except Exception as exc:
                    logger.warning('survival_palworld: Realm events unavailable: %s', exc)

            if config_row and bool(config_row[2]):
                try:
                    next_backup = next_schedule_utc(
                        hour=int(config_row[3] or 0),
                        minute=int(config_row[4] or 0),
                        raw_days=config_row[5],
                        timezone_name=django_settings.TIME_ZONE,
                        now_utc=datetime.now(timezone.utc),
                    )
                    context_data['realm']['next_backup_iso'] = next_backup.isoformat().replace('+00:00', 'Z')
                    context_data['realm']['automatic_restart'] = True
                except Exception as exc:
                    logger.warning('survival_palworld: backup schedule unavailable: %s', exc)

            snapshot_row = db.execute(text(
                "SELECT id, instance_name, snapshot_date, taken_at, total_players, total_pals, total_guilds "
                "FROM palworld_snapshots WHERE parse_ok = 1 "
                "AND (:instance_name IS NULL OR instance_name = :instance_name) "
                "ORDER BY snapshot_date DESC, taken_at DESC LIMIT 1"
            ), {'instance_name': instance_name}).fetchone()

            if snapshot_row:
                snapshot_id = snapshot_row[0]
                context_data['snapshot'] = {
                    'instance_name': snapshot_row[1], 'snapshot_date': snapshot_row[2],
                    'taken_at': snapshot_row[3], 'total_players': snapshot_row[4],
                    'total_pals': snapshot_row[5], 'total_guilds': snapshot_row[6],
                }

                context_data['snapshot']['avg_level'] = db.execute(text(
                    "SELECT ROUND(AVG(level)) FROM palworld_player_snapshots WHERE snapshot_id = :sid"
                ), {'sid': snapshot_id}).scalar() or 0
                context_data['snapshot']['total_captures'] = db.execute(text(
                    "SELECT COALESCE(SUM(total_captures), 0) "
                    "FROM palworld_player_snapshots WHERE snapshot_id = :sid"
                ), {'sid': snapshot_id}).scalar() or 0

                best_pals = db.execute(text(
                    "SELECT pps.species, pps.level, pps.talent_hp, pps.talent_shot, pps.talent_defense, "
                    "       pps.iv_total, pps.gender, pps.is_rare_pal, plp.player_name "
                    "FROM palworld_pal_snapshots pps "
                    "LEFT JOIN palworld_player_snapshots plp "
                    "       ON pps.owner_player_uid = plp.player_uid AND pps.snapshot_id = plp.snapshot_id "
                    "WHERE pps.snapshot_id = :sid "
                    "ORDER BY pps.iv_total DESC LIMIT 10"
                ), {'sid': snapshot_id}).fetchall()
                def _pal_row(r):
                    display_name, is_boss = _palworld_display_name(r[0])
                    return {'species': display_name, 'is_boss': is_boss, 'level': r[1],
                            'talent_hp': r[2], 'talent_shot': r[3], 'talent_defense': r[4],
                            'iv_total': r[5], 'gender': r[6], 'is_rare_pal': bool(r[7]),
                            'owner_name': r[8] or 'Unowned'}
                context_data['best_pals'] = [_pal_row(r) for r in best_pals]

                breeding_rows = db.execute(text(
                    "SELECT pps.species, pps.level, pps.talent_hp, pps.talent_shot, pps.talent_defense, "
                    "       pps.iv_total, pps.gender, pps.passive_skills, plp.player_name "
                    "FROM palworld_pal_snapshots pps "
                    "LEFT JOIN palworld_player_snapshots plp "
                    "       ON pps.owner_player_uid = plp.player_uid AND pps.snapshot_id = plp.snapshot_id "
                    "WHERE pps.snapshot_id = :sid AND pps.gender IN ('Male', 'Female') "
                    "ORDER BY pps.iv_total DESC LIMIT 12"
                ), {'sid': snapshot_id}).fetchall()

                def _passives(raw):
                    if not raw:
                        return []
                    try:
                        value = json.loads(raw) if isinstance(raw, str) else raw
                        return [
                            label
                            for label in (_palworld_display_passive(item) for item in value[:4])
                            if label
                        ] if isinstance(value, list) else []
                    except (TypeError, json.JSONDecodeError):
                        return []

                context_data['breeding_candidates'] = [
                    {
                        'species': _palworld_display_name(r[0])[0], 'level': r[1],
                        'talent_hp': r[2], 'talent_shot': r[3], 'talent_defense': r[4],
                        'iv_total': r[5], 'gender': r[6], 'passives': _passives(r[7]),
                        'owner_name': r[8] or 'Unowned',
                        'search_text': ' '.join(filter(None, [
                            _palworld_display_name(r[0])[0], r[6], r[8] or 'Unowned',
                            ' '.join(_passives(r[7])),
                        ])).casefold(),
                    }
                    for r in breeding_rows
                ]

                owned_breeding_rows = db.execute(text(
                    "SELECT species, gender, COUNT(*) AS pal_count, MAX(iv_total) AS best_iv "
                    "FROM palworld_pal_snapshots "
                    "WHERE snapshot_id = :sid AND gender IN ('Male', 'Female') "
                    "GROUP BY species, gender"
                ), {'sid': snapshot_id}).fetchall()
                context_data['breeding_planner'] = planner_payload([
                    {
                        'species': _palworld_display_name(row[0])[0],
                        'gender': row[1],
                        'count': row[2],
                        'best_iv': row[3],
                    }
                    for row in owned_breeding_rows
                ])

                top_catchers = db.execute(text(
                    "SELECT player_name, guild_name, total_captures, species_discovered, favorite_species "
                    "FROM palworld_player_snapshots "
                    "WHERE snapshot_id = :sid AND total_captures IS NOT NULL "
                    "ORDER BY total_captures DESC LIMIT 10"
                ), {'sid': snapshot_id}).fetchall()
                context_data['top_catchers'] = [
                    {'player_name': r[0], 'guild_name': r[1], 'total_captures': r[2],
                     'species_discovered': r[3],
                     'favorite_species': _palworld_display_name(r[4])[0] if r[4] else None}
                    for r in top_catchers
                ]

                top_levels = db.execute(text(
                    "SELECT player_name, level, guild_name, boss_kills "
                    "FROM palworld_player_snapshots "
                    "WHERE snapshot_id = :sid "
                    "ORDER BY level DESC LIMIT 10"
                ), {'sid': snapshot_id}).fetchall()
                context_data['top_levels'] = [
                    {'player_name': r[0], 'level': r[1], 'guild_name': r[2], 'boss_kills': r[3]}
                    for r in top_levels
                ]

                guilds = db.execute(text(
                    "SELECT guild_name, COUNT(*) as member_count, MAX(base_camp_level) as base_camp_level, "
                    "       ROUND(AVG(level), 1) as avg_level "
                    "FROM palworld_player_snapshots "
                    "WHERE snapshot_id = :sid AND guild_id IS NOT NULL "
                    "GROUP BY guild_id, guild_name "
                    "ORDER BY member_count DESC, base_camp_level DESC"
                ), {'sid': snapshot_id}).fetchall()
                context_data['guilds'] = [
                    {'guild_name': r[0] or 'Unnamed Guild', 'member_count': r[1],
                     'base_camp_level': r[2], 'avg_level': r[3]}
                    for r in guilds
                ]

            lfg_rows = db.query(WebLFGGroup).filter(
                func.lower(WebLFGGroup.game_name) == 'palworld',
                WebLFGGroup.status.in_(['open', 'full']),
                WebLFGGroup.allow_network_discovery == True,
            ).order_by(WebLFGGroup.scheduled_time.asc(), WebLFGGroup.created_at.desc()).limit(4).all()
            context_data['palworld_lfg_groups'] = [
                {
                    'title': group.title,
                    'current_size': group.current_size,
                    'group_size': group.group_size,
                    'scheduled_time': group.scheduled_time,
                    'url': f'/lfg/{group.share_token}/' if group.share_token else f'/lfg/{group.id}/',
                }
                for group in lfg_rows
            ]

            now_ts = int(time.time())
            event_rows = db.query(WebCommunityEvent, WebCommunity).join(
                WebCommunity, WebCommunity.id == WebCommunityEvent.community_id,
            ).filter(
                func.lower(WebCommunityEvent.game_tag_name) == 'palworld',
                WebCommunityEvent.is_cancelled == False,
                WebCommunityEvent.starts_at >= now_ts,
                WebCommunity.is_active == True,
                WebCommunity.is_banned == False,
                WebCommunity.allow_discovery == True,
            ).order_by(WebCommunityEvent.starts_at.asc()).limit(4).all()
            context_data['palworld_game_nights'] = [
                {
                    'title': event.title,
                    'starts_at': event.starts_at,
                    'community_name': community.name,
                    'community_url': f'/communities/{_community_slug(community.name)}/',
                }
                for event, community in event_rows
            ]

            community_rows = db.query(WebCommunity).filter(
                WebCommunity.is_active == True,
                WebCommunity.is_banned == False,
                WebCommunity.allow_discovery == True,
                func.lower(WebCommunity.games).like('%palworld%'),
            ).order_by(WebCommunity.member_count.desc()).limit(24).all()

            # A community may have separate Discord and Fluxer rows. Present
            # the unified community once, using its configured primary row.
            # Discord is the fallback when legacy rows have no primary flag.
            primary_communities = {}
            for community in community_rows:
                platform = (
                    community.platform.value
                    if hasattr(community.platform, 'value')
                    else str(community.platform or '')
                )
                group_key = (
                    f'group:{community.community_group_id}'
                    if community.community_group_id
                    else f'name:{_community_slug(community.name)}'
                )
                priority = (
                    1 if community.is_primary else 0,
                    1 if platform == 'discord' else 0,
                    int(community.member_count or 0),
                )
                existing = primary_communities.get(group_key)
                if existing is None or priority > existing[0]:
                    primary_communities[group_key] = (priority, community)

            community_rows = sorted(
                (entry[1] for entry in primary_communities.values()),
                key=lambda community: int(community.member_count or 0),
                reverse=True,
            )[:6]
            context_data['palworld_communities'] = [
                {
                    'name': community.name,
                    'member_count': community.member_count or 0,
                    'url': f'/communities/{_community_slug(community.name)}/',
                }
                for community in community_rows
            ]
    except Exception as e:
        logger.warning('survival_palworld: query failed: %s', e)

    return render(request, 'questlog_web/survival_palworld.html', {
        'web_user': request.web_user,
        'active_page': 'survival_palworld',
        **context_data,
    })


@add_web_user_context
def soulslike_listener_download(request):
    """QuestLog Listener download page."""
    return render(request, 'questlog_web/soulslike_listener.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_listener',
        'features': [
            {'icon': 'eye', 'title': 'Auto OCR Detection', 'desc': 'Watches your screen for "YOU DIED" and logs deaths automatically.'},
            {'icon': 'keyboard', 'title': 'Hotkeys', 'desc': 'F9 death, F10 undo, F8 hold reset - works while gaming.'},
            {'icon': 'skull', 'title': 'Rage / Hollow Tracking', 'desc': 'Rage builds with deaths, decays with boss kills. Go HOLLOW, chat reacts.'},
            {'icon': 'stopwatch', 'title': 'True Death/HR', 'desc': 'Survival time between deaths gives accurate deaths per hour.'},
            {'icon': 'dragon', 'title': 'Boss Progress', 'desc': 'Mark bosses defeated via the Web Tracker - rage decays automatically.'},
            {'icon': 'trophy', 'title': 'Leaderboards', 'desc': 'Personal records and community competition - who survives longest?'},
            {'icon': 'tv', 'title': 'Stream Overlays', 'desc': 'Mortality Monitor + Gone Hollow alert widgets for Meld/OBS.'},
            {'icon': 'gamepad', 'title': 'Multi-Game', 'desc': 'Elden Ring, ERR, Dark Souls III. Custom game templates supported.'},
        ],
    })


@ensure_csrf_cookie
@add_web_user_context
def soulslike_tracker(request):
    """EldenTracker download & info page."""
    from app.db import get_db_session as _gds
    from sqlalchemy import text as _t
    import time as _time

    download_count = 0
    try:
        with _gds() as db:
            row = db.execute(_t(
                "SELECT COALESCE(SUM(count),0) FROM web_tracker_download_stats"
            )).scalar()
            download_count = int(row or 0)
    except Exception:
        pass  # table not yet created, show 0

    return render(request, 'questlog_web/soulslike_tracker.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_tracker',
        'download_count': download_count,
        'hotkeys': [
            ('F4',          'Focus boss'),
            ('F5',          'Unfocus boss'),
            ('F8',          'Reset all (hold 3 seconds)'),
            ('F9',          'Add death'),
            ('F10',         'Subtract death'),
            ('F11',         'Defeat focused boss'),
        ],
        'quick_start': [
            'Download and run EldenTracker.exe',
            'Log in with your QuestLog account (one-time SSO login)',
            'Create a new run or select an existing one',
            'Boot Elden Ring - session timer starts when the game is detected',
            'Tap bosses to track fights and kills - logs sync live to the web',
            'Optional: copy overlay URLs from your run page into OBS/Meld',
        ],
    })


@add_web_user_context
def sl_checklist_landing(request):
    """100% Completion Tracker landing page - coming soon."""
    from app.db import get_db_session as _gds
    from sqlalchemy import text as _t

    item_count = 0
    cat_count  = 0
    try:
        with _gds() as db:
            item_count = db.execute(_t(
                "SELECT COUNT(*) FROM sl_checklist_items WHERE game='elden_ring'"
            )).scalar() or 0
            cat_count = db.execute(_t(
                "SELECT COUNT(*) FROM sl_checklist_categories WHERE game='elden_ring'"
            )).scalar() or 0
    except Exception:
        pass

    return render(request, 'questlog_web/sl_checklist_landing.html', {
        'web_user':   request.web_user,
        'active_page': 'sl_checklist',
        'item_count': item_count,
        'cat_count':  cat_count,
    })


@require_http_methods(['GET', 'POST'])
def api_tracker_download(request):
    """Record a tracker download - no auth required, anyone can download."""
    import time as _time
    from app.db import get_db_session as _gds
    from sqlalchemy import text as _t

    platform = (request.POST.get('platform') or request.GET.get('platform') or 'windows')[:20]
    ip = get_client_ip(request)

    try:
        with _gds() as db:
            now = int(_time.time())
            day_start = now - (now % 86400)  # UTC midnight
            # Dedup: one download per IP per calendar day
            existing = db.execute(_t("""
                SELECT id FROM web_tracker_download_stats
                WHERE ip_hash=SHA2(:ip, 256) AND created_at >= :ds
                LIMIT 1
            """), {'ip': ip, 'ds': day_start}).fetchone()
            if not existing:
                db.execute(_t("""
                    INSERT INTO web_tracker_download_stats (platform, ip_hash, created_at)
                    VALUES (:p, SHA2(:ip, 256), :ts)
                """), {'p': platform, 'ip': ip, 'ts': now})
                db.commit()
    except Exception:
        pass

    return JsonResponse({
        'ok': True,
        'url': '/downloads/EldenTracker-1.2.1d.zip',
    })


# =============================================================================
# SOULSLIKE BUILD PLANNER
# =============================================================================

_SL_BUILD_STAT_KEYS = (
    'vigor', 'mind', 'endurance', 'strength',
    'dexterity', 'intelligence', 'faith', 'arcane',
)
_SL_WEAPON_SLOTS = ('rh1', 'rh2', 'rh3', 'lh1', 'lh2', 'lh3')


def _sanitize_weapon_upgrade_levels(data):
    """Return the six persisted weapon levels as a compact, safe mapping."""
    raw = data.get('weapon_upgrade_levels')
    if not isinstance(raw, dict):
        raw = {}
    result = {}
    for slot in _SL_WEAPON_SLOTS:
        value = safe_int(
            raw.get(slot, data.get(f'{slot}_upgrade_level')),
            None,
            0,
            25,
        )
        if value is not None:
            result[slot] = value
    return result


def _sl_class_minimum_profile(db, game, class_id):
    """Return the authoritative starting level/stats for one ER/ERR class."""
    row = db.execute(text(
        "SELECT name, starting_level, vigor, mind, endurance, strength, "
        "dexterity, intelligence, faith, arcane FROM sl_classes "
        "WHERE id=:class_id AND game=:game LIMIT 1"
    ), {
        'class_id': class_id,
        'game': game,
    }).mappings().first()
    if not row:
        return None

    profile = {
        'name': row['name'],
        'level': int(row['starting_level'] or 1),
        **{key: int(row[key] or 1) for key in _SL_BUILD_STAT_KEYS},
    }
    if game in ('elden_ring', 'err'):
        regulation = (
            _err_builder_regulation()
            if game == 'err'
            else _vanilla_builder_regulation()
        )
        current = next((
            value for value in regulation.get('classes', [])
            if str(value.get('name') or '').casefold()
            == str(profile['name'] or '').casefold()
        ), None)
        if current:
            profile.update({
                key: int(current[key])
                for key in ('level', *_SL_BUILD_STAT_KEYS)
            })
    return profile


def _sl_starting_stat_violations(stats, class_profile):
    """Describe submitted attributes that are below their class floor."""
    if not class_profile:
        return {}
    return {
        key: {
            'submitted': int(stats.get(key) or 0),
            'minimum': int(class_profile[key]),
        }
        for key in _SL_BUILD_STAT_KEYS
        if int(stats.get(key) or 0) < int(class_profile[key])
    }


def _sl_validate_build_starting_stats(db, game, class_id, stats):
    """Validate class ownership and immutable ER/ERR starting stat floors."""
    profile = _sl_class_minimum_profile(db, game, class_id)
    if not profile:
        return JsonResponse({
            'error': 'The selected class is not valid for this game.',
        }, status=400)
    violations = _sl_starting_stat_violations(stats, profile)
    if not violations:
        return None
    labels = ', '.join(
        f"{key.replace('_', ' ').title()} {value['minimum']}"
        for key, value in violations.items()
    )
    return JsonResponse({
        'error': (
            f"{profile['name']} attributes cannot go below their starting "
            f"stats: {labels}."
        ),
        'class_name': profile['name'],
        'minimum_stats': {
            key: profile[key] for key in _SL_BUILD_STAT_KEYS
        },
        'invalid_stats': violations,
    }, status=400)

@add_web_user_context
def soulslike_builder(request):
    """Canonical build-planner entry point for every supported SoulsLike game."""
    requested_game = str(
        request.GET.get('game') or request.POST.get('game') or ''
    ).strip().casefold().replace('-', '_')
    if requested_game in {'mortal_shell_2', 'mortal_shell_ii', 'ms2'}:
        return mortal_shell_2_builder(request)
    if requested_game in {'remnant_2', 'remnant_ii', 'r2'}:
        # Remnant 2 has a game-specific workspace, but the public entry point
        # remains the same canonical builder route used by every game.
        from .views_r2 import r2_builder
        return r2_builder(request)
    if requested_game in {'crimson_desert', 'crimsondesert'}:
        from .views_crimson_desert import crimson_desert_builder
        return crimson_desert_builder(request)
    if requested_game in {'dragons_dogma_2', 'dragonsdogma2', 'dd2'}:
        from .views_game_wiki import dd2_builder
        return dd2_builder(request)
    from .views_soulslike import builder_journey_context
    builder_game = (
        requested_game
        if requested_game in {'elden_ring', 'err', 'nrftw'}
        else 'elden_ring'
    )
    return render(request, 'questlog_web/soulslike_builder.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_builder',
        'builder_game': builder_game,
        **builder_journey_context(request, builder_game),
        'stats_list': [
            ('vigor',        'Vigor',        'red'),
            ('mind',         'Mind',         'blue'),
            ('endurance',    'Endurance',    'green'),
            ('strength',     'Strength',     'orange'),
            ('dexterity',    'Dexterity',    'yellow'),
            ('intelligence', 'Intelligence', 'purple'),
            ('faith',        'Faith',        'amber'),
            ('arcane',       'Arcane',       'teal'),
        ],
        'derived_stats': [
            ('hp',     'HP'),
            ('fp',     'FP'),
            ('stam',   'Stamina'),
            ('eqload', 'Equip Load'),
            ('poise',  'Poise'),
            ('weight', 'Weight'),
            ('roll',   'Roll Type'),
        ],
        'weapon_slots': [
            ('rh1', 'Right Hand 1', 'fas fa-sword',      'right'),
            ('rh2', 'Right Hand 2', 'fas fa-sword',      'right'),
            ('rh3', 'Right Hand 3', 'fas fa-sword',      'right'),
            ('lh1', 'Left Hand 1',  'fas fa-shield-alt', 'left'),
            ('lh2', 'Left Hand 2',  'fas fa-shield-alt', 'left'),
            ('lh3', 'Left Hand 3',  'fas fa-shield-alt', 'left'),
        ],
        'armor_slots': [
            ('helm',     'Helm',     'fas fa-hard-hat'),
            ('chest',    'Chest',    'fas fa-tshirt'),
            ('gauntlet', 'Gauntlets','fas fa-mitten'),
            ('leg',      'Legs',     'fas fa-walking'),
        ],
        'talisman_slots': [1, 2, 3, 4],
        'playstyle_tags': [
            ('pve',       'PvE'),
            ('pvp',       'PvP'),
            ('boss_rush', 'Boss Rush'),
            ('challenge', 'Challenge'),
            ('beginner',  'Beginner'),
        ],
    })


@add_web_user_context
def soulslike_builds_browse(request):
    """Public build browsing page - no login required to view."""
    from .soulslike_games import get_soulslike_community_games
    selected_game = str(request.GET.get('game') or 'all')[:32]
    valid_games = {game['key'] for game in get_soulslike_community_games()}
    if selected_game not in {'all', *valid_games}:
        selected_game = 'all'
    return render(request, 'questlog_web/soulslike_builds_browse.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_builds_browse',
        'community_games': get_soulslike_community_games(),
        'selected_game': selected_game,
        'playstyle_tags': [
            ('',          'All'),
            ('pve',       'PvE'),
            ('pvp',       'PvP'),
            ('boss_rush', 'Boss Rush'),
            ('challenge', 'Challenge'),
            ('beginner',  'Beginner'),
        ],
    })


@web_login_required
@add_web_user_context
def sl_my_builds(request):
    """Journey-aware workshop for every supported saved build."""
    uid = request.web_user.id

    def optional_rows(statement, params, label, mappings=False):
        try:
            with get_db_session() as db:
                result = db.execute(text(statement), params)
                return (
                    result.mappings().all()
                    if mappings else result.fetchall()
                )
        except SQLAlchemyError as exc:
            logger.warning("My Builds skipped unavailable %s data: %s", label, exc)
            return []

    er_rows = optional_rows("""
            SELECT id, name, total_level, playstyle_tag, is_public, share_token,
                   created_at, updated_at, 'vanilla' as game_mode
            FROM sl_er_builds WHERE user_id=:uid ORDER BY updated_at DESC
        """, {'uid': uid}, 'Elden Ring build')
    err_rows = optional_rows("""
            SELECT id, name, total_level, playstyle_tag, is_public, share_token,
                   created_at, updated_at, 'err' as game_mode
            FROM sl_err_builds WHERE user_id=:uid ORDER BY updated_at DESC
        """, {'uid': uid}, 'ERR build')
    nrftw_rows = optional_rows("""
            SELECT id, name, playstyle_tag, is_public, share_token,
                   created_at, updated_at, archived_at, payload_json
            FROM sl_builds_v2
            WHERE user_id=:uid AND game_key='no_rest_for_the_wicked'
            ORDER BY updated_at DESC
        """, {'uid': uid}, 'NRFTW build', mappings=True)
    ms2_rows = optional_rows("""
            SELECT id, name, is_public, share_token, created_at, updated_at,
                   snapshot_json
            FROM ms2_builds
            WHERE user_id=:uid
            ORDER BY updated_at DESC
        """, {'uid': uid}, 'Mortal Shell II build', mappings=True)
    cd_rows = optional_rows("""
            SELECT id, name, description, is_public, share_token,
                   created_at, updated_at, snapshot_json
            FROM cd_builds
            WHERE user_id=:uid
            ORDER BY updated_at DESC
        """, {'uid': uid}, 'Crimson Desert build', mappings=True)
    dd2_rows = optional_rows("""
            SELECT id, name, description, is_public, share_token,
                   created_at, updated_at, state_json
            FROM sl_wiki_builds
            WHERE user_id=:uid AND game_id='dragons_dogma_2'
            ORDER BY updated_at DESC
        """, {'uid': uid}, "Dragon's Dogma 2 build", mappings=True)

    journey_rows = optional_rows("""
            SELECT build_id, build_name, session_token, ended_at, game,
                   COALESCE(game_mode, 'vanilla') AS game_mode, started_at
            FROM sl_collection_sessions
            WHERE user_id=:uid AND COALESCE(is_archived, 0) != 2
            ORDER BY started_at DESC
        """, {'uid': uid}, 'journey', mappings=True)

    import datetime

    def game_key(game, game_mode):
        if game == 'nrftw':
            return 'nrftw'
        if game == 'mortal_shell_2':
            return 'mortal_shell_2'
        if game == 'remnant_2':
            return 'remnant_2'
        if game == 'crimson_desert':
            return 'crimson_desert'
        if game == 'dragons_dogma_2':
            return 'dragons_dogma_2'
        return 'err' if game_mode == 'err' else 'elden_ring'

    journeys_by_id = {}
    journeys_by_name = {}
    for journey in journey_rows:
        key = game_key(journey.get('game'), journey.get('game_mode'))
        if journey.get('build_id'):
            journeys_by_id.setdefault((key, journey['build_id']), []).append(journey)
        if journey.get('build_name'):
            journeys_by_name.setdefault((key, journey['build_name']), []).append(journey)

    def build_journeys(key, build_id, name):
        return (
            journeys_by_id.get((key, build_id))
            or journeys_by_name.get((key, name))
            or []
        )

    def date_label(timestamp):
        try:
            return datetime.datetime.utcfromtimestamp(timestamp).strftime(
                '%b %d, %Y'
            )
        except Exception:
            return ''

    def safe_snapshot(value):
        try:
            result = json.loads(value or '{}')
        except (TypeError, ValueError, json.JSONDecodeError):
            return {}
        return result if isinstance(result, dict) else {}

    def finalize_build(
        *, build_id, name, level, playstyle, is_public, share_token,
        updated_at, key, game, game_mode, archived=False,
    ):
        journeys = build_journeys(key, build_id, name)
        active = next((row for row in journeys if row.get('ended_at') is None), None)
        completed = next((row for row in journeys if row.get('ended_at')), None)
        if active:
            status = 'in_use'
            status_label = 'In Use'
            journey = active
        elif completed:
            status = 'tested'
            status_label = 'Completed'
            journey = completed
        elif archived:
            status = 'archived'
            status_label = 'Archived'
            journey = None
        else:
            status = 'draft'
            status_label = 'Draft'
            journey = None
        return {
            'id': build_id,
            'name': name,
            'level': level,
            'playstyle': playstyle or '',
            'is_public': bool(is_public),
            'share_token': share_token or '',
            'updated': date_label(updated_at),
            'updated_at': updated_at or 0,
            'game_key': key,
            'game': game,
            'game_mode': game_mode,
            'game_label': {
                'elden_ring': 'Elden Ring',
                'err': 'Elden Ring Reforged',
                'nrftw': 'No Rest for the Wicked',
                'mortal_shell_2': 'Mortal Shell II',
                'remnant_2': 'Remnant 2',
                'crimson_desert': 'Crimson Desert',
                'dragons_dogma_2': "Dragon's Dogma 2",
            }[key],
            'game_short': {
                'elden_ring': 'ER',
                'err': 'ERR',
                'nrftw': 'NRFTW',
                'mortal_shell_2': 'MS2',
                'remnant_2': 'R2',
                'crimson_desert': 'CD',
                'dragons_dogma_2': 'DD2',
            }[key],
            'status': status,
            'status_label': status_label,
            'run_token': journey.get('session_token') if journey else '',
            'run_is_active': bool(active),
            'journey_count': len(journeys),
            'edit_url': (
                f'/soulslike/builder/?game={key}&build={build_id}'
                if key in {'crimson_desert', 'dragons_dogma_2'}
                else f'/soulslike/builder/?load={share_token}&game={key}'
            ),
            'delete_url': (
                f'/api/soulslike/nrftw/builds/{build_id}/delete/'
                if key == 'nrftw'
                else (
                    f'/api/soulslike/mortal-shell-2/builds/'
                    f'{build_id}/delete/'
                    if key == 'mortal_shell_2'
                    else (
                        f'/api/r2/builds/{build_id}/delete/'
                        if key == 'remnant_2'
                        else (
                        f'/api/soulslike/crimson-desert/builds/{build_id}/delete/'
                        if key == 'crimson_desert'
                        else f'/api/soulslike/dragons-dogma-2/builds/{build_id}/delete/'
                        if key == 'dragons_dogma_2'
                        else (
                        f'/api/soulslike/builds/{build_id}/delete/'
                        f'?game={"err" if key == "err" else "elden_ring"}'
                        if key in {'elden_ring', 'err'} else ''
                        )
                        )
                    )
                )
            ),
        }

    builds = []
    for row, key, game_mode in (
        *((row, 'elden_ring', 'vanilla') for row in er_rows),
        *((row, 'err', 'err') for row in err_rows),
    ):
        builds.append(finalize_build(
            build_id=row[0],
            name=row[1],
            level=row[2] or 1,
            playstyle=row[3] or 'pve',
            is_public=row[4],
            share_token=row[5],
            updated_at=row[7],
            key=key,
            game='elden_ring',
            game_mode=game_mode,
        ))

    for row in nrftw_rows:
        payload = safe_snapshot(row.get('payload_json'))
        builds.append(finalize_build(
            build_id=row['id'],
            name=row['name'],
            level=payload.get('level'),
            playstyle=row.get('playstyle_tag') or 'pve',
            is_public=row.get('is_public'),
            share_token=row.get('share_token'),
            updated_at=row.get('updated_at'),
            key='nrftw',
            game='nrftw',
            game_mode='early_access',
            archived=bool(row.get('archived_at')),
        ))

    for row in ms2_rows:
        snapshot = safe_snapshot(row.get('snapshot_json'))
        shell = snapshot.get('shell') or snapshot.get('shell_name') or ''
        builds.append(finalize_build(
            build_id=row['id'],
            name=row['name'],
            level=None,
            playstyle=f'{shell} shell' if shell else '',
            is_public=row.get('is_public'),
            share_token=row.get('share_token'),
            updated_at=row.get('updated_at'),
            key='mortal_shell_2',
            game='mortal_shell_2',
            game_mode='retail',
        ))

    for row in cd_rows:
        snapshot = safe_snapshot(row.get('snapshot_json'))
        builds.append(finalize_build(
            build_id=row['id'],
            name=row['name'],
            level=None,
            playstyle=(
                row.get('description')
                or snapshot.get('description')
                or 'Saved loadout'
            ),
            is_public=row.get('is_public'),
            share_token=row.get('share_token'),
            updated_at=row.get('updated_at'),
            key='crimson_desert',
            game='crimson_desert',
            game_mode='preview',
        ))

    for row in dd2_rows:
        snapshot = safe_snapshot(row.get('state_json'))
        builds.append(finalize_build(
            build_id=row['id'],
            name=row['name'],
            level=snapshot.get('level'),
            playstyle=row.get('description') or 'Vocation loadout',
            is_public=row.get('is_public'),
            share_token=row.get('share_token'),
            updated_at=row.get('updated_at'),
            key='dragons_dogma_2',
            game='dragons_dogma_2',
            game_mode='vanilla',
        ))

    # R2 builds
    r2_rows = optional_rows("""
        SELECT b.id, b.name, b.share_token, b.is_public, b.playstyle,
               b.updated_at, b.trait_points_json,
               a1.name as primary_arch, a2.name as secondary_arch
        FROM r2_builds b
        LEFT JOIN r2_archetypes a1 ON b.primary_archetype_id = a1.id
        LEFT JOIN r2_archetypes a2 ON b.secondary_archetype_id = a2.id
        WHERE b.user_id = :uid
        ORDER BY b.updated_at DESC
    """, {'uid': uid}, 'Remnant 2 build')

    from .views_r2 import _decode_release_build, _release_archetype_names
    for r in r2_rows:
        primary_arch, secondary_arch, _ = _release_archetype_names(
            _decode_release_build(r[6])
        )
        archetypes = ' / '.join(filter(None, (
            primary_arch or r[7] or '',
            secondary_arch or r[8] or '',
        )))
        builds.append(finalize_build(
            build_id=r[0],
            name=r[1],
            level=None,
            playstyle=archetypes or r[4] or '',
            is_public=r[3],
            share_token=r[2],
            updated_at=r[5],
            key='remnant_2',
            game='remnant_2',
            game_mode='retail',
        ))

    builds.sort(key=lambda build: build['updated_at'], reverse=True)
    in_use_builds = [build for build in builds if build['status'] == 'in_use']
    draft_builds = [build for build in builds if build['status'] == 'draft']
    tested_builds = [build for build in builds if build['status'] == 'tested']
    archived_builds = [build for build in builds if build['status'] == 'archived']

    game_order = (
        'elden_ring', 'err', 'crimson_desert', 'nrftw',
        'mortal_shell_2', 'remnant_2',
        'dragons_dogma_2',
    )

    def group_by_game(rows):
        by_game = {}
        for build in rows:
            by_game.setdefault(build['game_key'], []).append(build)
        return [
            {
                'key': key,
                'label': by_game[key][0]['game_label'],
                'short': by_game[key][0]['game_short'],
                'builds': by_game[key],
            }
            for key in game_order if key in by_game
        ]

    return render(request, 'questlog_web/sl_my_builds.html', {
        'web_user':    request.web_user,
        'active_page': 'sl_my_builds',
        'builds':      builds,
        'in_use_builds': in_use_builds,
        'draft_builds': draft_builds,
        'tested_builds': tested_builds,
        'archived_builds': archived_builds,
        'in_use_groups': group_by_game(in_use_builds),
        'draft_groups': group_by_game(draft_builds),
        'tested_groups': group_by_game(tested_builds),
        'archived_groups': group_by_game(archived_builds),
        'public_build_count': sum(build['is_public'] for build in builds),
        'r2_builds':   [],
    })


@require_http_methods(['GET'])
def api_sl_classes(request):
    game = request.GET.get('game', 'elden_ring')[:32]
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT id, name, starting_level, vigor, mind, endurance, strength, "
            "dexterity, intelligence, faith, arcane FROM sl_classes "
            "WHERE game = :g ORDER BY starting_level"
        ), {'g': game}).fetchall()
    classes = [
        {'id': r[0], 'name': r[1], 'level': r[2],
         'vigor': r[3], 'mind': r[4], 'endurance': r[5], 'strength': r[6],
         'dexterity': r[7], 'intelligence': r[8], 'faith': r[9], 'arcane': r[10]}
        for r in rows
    ]
    response = {'classes': classes}
    if game in ('elden_ring', 'err'):
        # Keep the database IDs because saved builds refer to them, but replace
        # every calculated class value with the current regulation values.
        regulation = (
            _err_builder_regulation()
            if game == 'err'
            else _vanilla_builder_regulation()
        )
        current_by_name = {
            value['name'].casefold(): value for value in regulation['classes']
        }
        current_by_stats = {
            (
                int(value['level']),
                *(int(value[key]) for key in _SL_BUILD_STAT_KEYS),
            ): value
            for value in regulation['classes']
        }
        for value in classes:
            current = None
            if game == 'err':
                current = current_by_stats.get((
                    int(value['level']),
                    *(int(value[key]) for key in _SL_BUILD_STAT_KEYS),
                ))
            if current is None:
                current = current_by_name.get(value['name'].casefold())
            if current:
                value.update({
                    key: current[key]
                    for key in (
                        'name', 'level', 'vigor', 'mind', 'endurance', 'strength',
                        'dexterity', 'intelligence', 'faith', 'arcane'
                    )
                })
                for key in (
                    'regulation_id', 'class_key', 'starting_equipment',
                    'starting_items', 'starting_spells', 'selection_menu',
                ):
                    if key in current:
                        value[key] = current[key]
        response['regulation_version'] = regulation['regulation_version']
        if game == 'elden_ring':
            response['regulation_sha256'] = regulation['regulation_sha256']
    return JsonResponse(response)


@require_http_methods(['GET'])
def api_sl_stat_caps(request):
    game = request.GET.get('game', 'elden_ring')[:32]
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT stat, soft_cap_1, soft_cap_2, soft_cap_3, hard_cap, notes "
            "FROM sl_stat_caps WHERE game = :g"
        ), {'g': game}).fetchall()
    return JsonResponse({'caps': [
        {'stat': r[0], 'soft_cap_1': r[1], 'soft_cap_2': r[2],
         'soft_cap_3': r[3], 'hard_cap': r[4], 'notes': r[5] or ''}
        for r in rows
    ]})


@require_http_methods(['GET'])
def api_sl_derived_curves(request):
    """
    GET /api/soulslike/derived-curves/?game=err
    Exact lookup-table curves for derived stats (HP/FP/Stamina/rune cost) where the
    active game's regulation provides authoritative per-point data.
    """
    game = request.GET.get('game', 'elden_ring')[:32]
    if game in ('elden_ring', 'err'):
        regulation = (
            _err_builder_regulation()
            if game == 'err'
            else _vanilla_builder_regulation()
        )
        response = {
            'curves': regulation['derived_curves'],
            'weight_sources': regulation.get('weight_sources', {}),
        }
        response['regulation_version'] = regulation['regulation_version']
        if game == 'elden_ring':
            response['regulation_sha256'] = regulation['regulation_sha256']
        return JsonResponse(response)
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT stat, curve_json FROM sl_derived_stat_curves WHERE game = :g"
        ), {'g': game}).fetchall()
    return JsonResponse({'curves': {r[0]: json.loads(r[1]) for r in rows}})


@ratelimit(key='ip', rate='600/m', block=True)
@require_GET
def api_er_err_site_media(request, game, asset_key):
    resolved = public_asset(game, asset_key)
    if not resolved:
        raise Http404('Media not found')
    path, receipt = resolved
    etag = str(receipt['sha256'])
    if request.headers.get('If-None-Match', '').strip('W/"') == etag:
        response = HttpResponse(status=304)
    else:
        response = FileResponse(path.open('rb'), content_type='image/webp')
    response['ETag'] = f'"{etag}"'
    response['Cache-Control'] = 'public, max-age=31536000, immutable'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@ensure_csrf_cookie
@add_web_user_context
@require_GET
def er_err_world_map(request, game_slug):
    game = 'err' if game_slug == 'elden-ring-reforged' else 'elden_ring'
    payload = map_payload(game)
    if not payload:
        raise Http404('Map release unavailable')
    # The marker catalog is served by the bounded/filterable API below.  Keep
    # the initial HTML to map metadata instead of embedding several thousand
    # duplicate marker rows into every page load.
    page_payload = {key: value for key, value in payload.items() if key != 'markers'}
    return render(request, 'questlog_web/er_err_world_map.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_database',
        'database_game': game,
        'database_game_label': 'Elden Ring Reforged' if game == 'err' else 'Elden Ring',
        'database_home_url': (
            '/soulslike/database/elden-ring-reforged/'
            if game == 'err' else '/soulslike/database/elden-ring/'
        ),
        'map_payload': page_payload,
    })


_ER_MAP_DATABASE_CATEGORIES = {
    'weapon': 'weapons', 'armor': 'armor', 'talisman': 'talismans',
    'spell': 'spells', 'ash_of_war': 'ashes', 'spirit': 'spirits',
    'crystal': 'tears', 'tear': 'tears', 'boss': 'bosses',
}
_ER_MAP_ICON_CATEGORIES = {
    'weapon': 'weapon', 'armor': 'armor', 'talisman': 'talisman',
    'spell': 'spell', 'ash_of_war': 'ash_of_war', 'item': 'item',
    'spirit': 'item', 'golden': 'item', 'tear': 'item', 'crystal': 'item',
    'greatrune': 'item', 'larval': 'item', 'memory': 'item', 'whetblade': 'item',
}


def _er_map_catalog_url(game, category, name):
    """Link a map marker to the closest supported QuestLog catalog surface."""
    label = str(name or '').strip()
    if not label:
        return ''
    from .views_er_err_catalog import catalog_url_for_name
    if category == 'npc':
        return catalog_url_for_name(game, 'npcs', label)
    if category in {
        'item', 'golden', 'tear', 'crystal', 'greatrune', 'larval',
        'memory', 'whetblade', 'spirit',
    }:
        goods_url = catalog_url_for_name(game, 'goods', label)
        if goods_url:
            return goods_url
    if category == 'weapon':
        return f"/soulslike/database/weapons/{quote(label, safe='')}/?{urlencode({'game': game})}"
    database_category = _ER_MAP_DATABASE_CATEGORIES.get(category)
    if not database_category:
        return ''
    slug = 'elden-ring-reforged' if game == 'err' else 'elden-ring'
    return f"/soulslike/database/{slug}/?{urlencode({'category': database_category, 'q': label})}"


def _present_er_map_marker(game, row):
    marker = dict(row)
    loot = []
    for item in row.get('loot', []):
        presented = dict(item)
        presented['url'] = _er_map_catalog_url(game, item.get('category'), item.get('name'))
        icon_category = _ER_MAP_ICON_CATEGORIES.get(item.get('category'), 'item')
        presented['image_url'] = item_icon_url(game, icon_category, item.get('name'))
        loot.append(presented)
    marker['loot'] = loot
    icon_category = _ER_MAP_ICON_CATEGORIES.get(marker.get('kind'))
    marker['image_url'] = (
        item_icon_url(game, icon_category, marker.get('label')) if icon_category else ''
    )
    if not marker['image_url']:
        marker['image_url'] = next(
            (item['image_url'] for item in loot if item.get('image_url')), ''
        )
    if not marker['image_url']:
        marker['image_url'] = map_kind_icon_url(game, marker.get('kind'))
    marker['url'] = _er_map_catalog_url(game, marker.get('kind'), marker.get('label'))
    if not marker['url']:
        marker['url'] = next((item['url'] for item in loot if item.get('url')), '')
    if not marker['url']:
        slug = 'elden-ring-reforged' if game == 'err' else 'elden-ring'
        marker['url'] = (
            f"/soulslike/database/{slug}/map/?" + urlencode({
                'layer': marker.get('layer', 'lands_between'),
                'x': round(float(marker.get('x', 0))),
                'y': round(float(marker.get('y', 0))),
                'zoom': 6, 'q': marker.get('label', ''),
            })
        )
    return marker


@ratelimit(key='ip', rate='120/m', block=True)
@require_GET
def api_er_err_map(request, game):
    payload = map_payload(game)
    if not payload:
        return JsonResponse({'error': 'Map release unavailable'}, status=404)
    layer = request.GET.get('layer', 'lands_between')[:32]
    allowed_layers = {row['id'] for row in payload.get('layers', [])}
    if layer not in allowed_layers:
        return JsonResponse({'error': 'Unknown map layer'}, status=400)
    try:
        x_min = max(0.0, min(float(request.GET.get('x_min', 0)), 10496.0))
        y_min = max(0.0, min(float(request.GET.get('y_min', 0)), 10496.0))
        x_max = max(0.0, min(float(request.GET.get('x_max', 10496)), 10496.0))
        y_max = max(0.0, min(float(request.GET.get('y_max', 10496)), 10496.0))
    except ValueError:
        return JsonResponse({'error': 'Invalid map bounds'}, status=400)
    if not all(math.isfinite(value) for value in (x_min, y_min, x_max, y_max)):
        return JsonResponse({'error': 'Invalid map bounds'}, status=400)
    if x_min >= x_max or y_min >= y_max:
        return JsonResponse({'error': 'Invalid map bounds'}, status=400)
    requested_kinds = {
        value for value in request.GET.get('kinds', '').split(',')
        if value and len(value) <= 32
    }
    allowed_kinds = {row.get('id') for row in payload.get('kinds', [])}
    if requested_kinds and not requested_kinds <= allowed_kinds:
        return JsonResponse({'error': 'Unknown marker type'}, status=400)
    markers = [
        _present_er_map_marker(game, row) for row in payload.get('markers', [])
        if row.get('layer') == layer
        and (not requested_kinds or requested_kinds.intersection(row.get('kinds', [row.get('kind')])))
        and x_min <= float(row.get('x', -1)) <= x_max
        and y_min <= float(row.get('y', -1)) <= y_max
    ][:10000]
    response = JsonResponse({
        'game': game, 'canvas': payload.get('canvas', 10496),
        'markers': markers,
    })
    response['Cache-Control'] = 'public, max-age=60'
    response['X-Content-Type-Options'] = 'nosniff'
    return response


@require_http_methods(['GET'])
def api_sl_weapons(request):
    game  = request.GET.get('game', 'elden_ring')[:32]
    wtype = request.GET.get('type', '')[:64]
    q     = request.GET.get('q', '')[:100]
    limit = safe_int(request.GET.get('limit', 1000), 1000, 1, 1000)

    with get_db_session() as db:
        base_select = (
            "SELECT w.id, w.name, w.weapon_type, w.physical_damage, w.magic_damage, w.fire_damage, "
            "w.lightning_damage, w.holy_damage, w.critical, w.weight, "
            "w.str_scaling, w.dex_scaling, w.int_scaling, w.fai_scaling, w.arc_scaling, "
            "w.str_requirement, w.dex_requirement, w.int_requirement, w.fai_requirement, w.arc_requirement, "
            "w.is_somber, w.special_ability, w.image_url, "
            # infusable = has more than just Standard affinity in AR data
            "(SELECT COUNT(DISTINCT affinity) FROM sl_weapon_ar_data ar "
            " WHERE ar.weapon_name = w.name AND ar.game = :g) AS aff_count, "
            "w.is_locked_skill, "
            # ERR unique/locked weapons can retain the affinity associated with
            # their fixed skill even though they cannot be infused. This is a
            # different concept from the AR variant affinity above.
            "(SELECT a.affinity FROM sl_err_aow_skills a "
            " WHERE :g = 'err' AND a.affinity IS NOT NULL AND a.affinity <> '' "
            " AND (a.unique_weapon_name = w.name OR a.name = w.special_ability) "
            " ORDER BY CASE WHEN a.unique_weapon_name = w.name THEN 0 ELSE 1 END, a.id "
            " LIMIT 1) AS native_affinity "
            ", (SELECT c.change_text FROM sl_err_vanilla_weapon_changes c "
            " WHERE :g = 'err' AND c.weapon_name = w.name LIMIT 1) AS err_change_text "
            "FROM sl_weapons w WHERE w.game = :g"
        )
        params: dict = {'g': game, 'lim': limit}

        if wtype and q:
            sql = text(base_select + " AND w.weapon_type = :wt AND w.name LIKE :q ORDER BY w.name LIMIT :lim")
            params.update({'wt': wtype, 'q': f'%{q}%'})
        elif wtype:
            sql = text(base_select + " AND w.weapon_type = :wt ORDER BY w.name LIMIT :lim")
            params['wt'] = wtype
        elif q:
            sql = text(base_select + " AND w.name LIKE :q ORDER BY w.name LIMIT :lim")
            params['q'] = f'%{q}%'
        else:
            sql = text(base_select + " ORDER BY w.name LIMIT :lim")

        rows = db.execute(sql, params).fetchall()

        types = db.execute(text(
            "SELECT DISTINCT weapon_type FROM sl_weapons WHERE game = :g ORDER BY weapon_type"
        ), {'g': game}).fetchall()

    weapons = []
    current_builder_weapons = (
        _err_builder_regulation()['weapons']
        if game == 'err'
        else (
            _vanilla_builder_regulation()['weapons']
            if game == 'elden_ring'
            else {}
        )
    )
    weapon_aow_rules = (
        _weapon_aow_regulation_entries(game)
        if game in ('elden_ring', 'err') else {}
    )
    for r in rows:
        display_name = (
            'Erdsteel Dagger'
            if game == 'err' and _builder_name_key(r[1]) == _builder_name_key('Brass Dagger')
            else r[1]
        )
        affinities = _err_weapon_affinities(r[26], r[25]) if game == 'err' else []
        current_variant = None
        if game in ('elden_ring', 'err'):
            current_variants = (
                (_current_err_weapon_variants(r[1]) or {})
                if game == 'err'
                else (_current_vanilla_weapon_variants(r[1]) or {})
            )
            current_variant = current_variants.get('Standard')
            if current_variant is None and current_variants:
                current_variant = next(iter(current_variants.values()))
        current_attack = (current_variant or {}).get('attack', {})
        current_requirements = (current_variant or {}).get('requirements', {})
        current_scaling = (
            _variant_scaling_at_level(
                _err_builder_regulation() if game == 'err' else _vanilla_builder_regulation(),
                current_variant,
                game,
                0,
            )
            if current_variant else None
        )
        aow_rule = weapon_aow_rules.get(_builder_name_key(r[1])) or {}
        native_skill = deepcopy(aow_rule.get('native_skill') or {})
        native_skill_name = native_skill.get('name') or r[21] or ''
        native_skill['name'] = native_skill_name
        available_affinities = list(current_variants) if current_variants else []
        regulation_infusable = len(available_affinities) > 1
        is_somber_upgrade = (
            current_variant.get('max_upgrade') == 10
            if current_variant else bool(r[20])
        )
        disable_gem_attr = bool(aow_rule.get('disable_gem_attr', r[24]))
        can_equip_standard_aow = bool(
            aow_rule.get(
                'can_equip_standard_aow',
                not disable_gem_attr,
            )
        )
        can_equip_legendary_enkindled_aow = bool(
            is_somber_upgrade
            and aow_rule.get('can_equip_legendary_enkindled_aow', False)
        )
        # "Locked" means ordinary Ash replacement is unavailable. ERR may
        # still expose the separate Legendary-Enkindled override for Somber
        # weapons; the client checks that capability independently.
        locked_skill = not can_equip_standard_aow
        weapons.append(
            {'id': r[0], 'name': display_name, 'type': r[2],
             'damage': {
                 'phy': current_attack.get('0', 0) if current_variant else r[3],
                 'mag': current_attack.get('1', 0) if current_variant else r[4],
                 'fir': current_attack.get('2', 0) if current_variant else r[5],
                 'lit': current_attack.get('3', 0) if current_variant else r[6],
                 'hol': current_attack.get('4', 0) if current_variant else r[7],
             },
             'critical': r[8],
             'weight': float((current_variant or {}).get('weight', r[9]) or 0),
             'scaling': (
                 current_scaling['grades'] if current_scaling else
                 {'str': r[10], 'dex': r[11], 'int': r[12], 'fai': r[13], 'arc': r[14]}
             ),
             'scaling_values': current_scaling['values'] if current_scaling else {},
             'requirements': {
                 'str': current_requirements.get('str', 0) if current_variant else r[15],
                 'dex': current_requirements.get('dex', 0) if current_variant else r[16],
                 'int': current_requirements.get('int', 0) if current_variant else r[17],
                 'fai': current_requirements.get('fai', 0) if current_variant else r[18],
                 'arc': current_requirements.get('arc', 0) if current_variant else r[19],
             },
             'is_somber': is_somber_upgrade,
             'max_upgrade': (
                 current_variant.get('max_upgrade')
                 if current_variant else (10 if bool(r[20]) else 25)
             ),
             'special': native_skill_name,
             'image_url': _er_err_icon(game, 'weapon', display_name, r[22]),
             # Infusion and AoW mounting are distinct regulation rules. Affinity
             # variants define infusion availability; EquipParamWeapon defines
             # ordinary and Legendary-Enkindled AoW mounting.
             'is_infusable': regulation_infusable,
             'available_affinities': available_affinities,
             'is_locked_skill': locked_skill,
             'disable_gem_attr': disable_gem_attr,
             'gem_mount_type': aow_rule.get('gem_mount_type'),
             'can_equip_standard_aow': can_equip_standard_aow,
             'can_equip_legendary_enkindled_aow': (
                 can_equip_legendary_enkindled_aow
             ),
             'aow_rules_verified': bool(aow_rule),
             'aow_weapon_types': _weapon_aow_types(r[2]),
             'default_skill': native_skill_name,
             'native_skill': native_skill,
             'native_skill_regulation_verified': bool(
                 native_skill.get('sword_arts_id') is not None
             ),
             'regulation_id': (current_variant or {}).get('regulation_id'),
             'regulation_verified': bool(current_variant),
             'calculation_available': bool(current_variant),
             # ERR fixed affinity effects. `affinity` keeps simple clients
             # compatible; `affinities` preserves multi-affinity weapons.
             'affinity': affinities[0] if affinities else None,
             'affinities': affinities}
        )

    response = {
        'game': game,
        'data_product': game,
        'weapons': weapons,
        'weapon_types': [r[0] for r in types],
        'scaling_tiers': _scaling_tiers_payload(game) if game in ('elden_ring', 'err') else [],
    }
    if game in ('elden_ring', 'err'):
        regulation = (
            _err_builder_regulation()
            if game == 'err' else _vanilla_builder_regulation()
        )
        response['regulation_version'] = regulation['regulation_version']
        if game == 'elden_ring':
            response['regulation_sha256'] = regulation['regulation_sha256']
    return JsonResponse(response)


@require_http_methods(['GET'])
def api_sl_spells(request):
    game  = request.GET.get('game', 'elden_ring')[:32]
    stype = request.GET.get('type', '')[:32]
    q     = request.GET.get('q', '')[:100]
    limit = safe_int(request.GET.get('limit', 1000), 1000, 1, 1000)

    with get_db_session() as db:
        if game == 'err':
            # ERR: UNION of vanilla spells (with ERR rebalancing) + 72 new ERR-exclusive spells.
            # Vanilla spells table uses different column names than sl_err_spells, so we normalise
            # both sides of the UNION to the same shape before filtering/ordering.
            q_filter = "AND name LIKE :q" if q else ""
            type_filter = "AND spell_type = :st" if stype else ""
            # ERR new spells get IDs offset by 10000 to avoid collision with ER spell IDs (max ~213)
            # This ensures ID 99 in sl_err_spells (Volcanic Storm) ≠ ID 99 in sl_spells (Gurrang's Beast Claw)
            sql = text(f"""
                SELECT id, name, spell_type, fp_cost, slots_required AS slots,
                       int_requirement, fai_requirement, arc_requirement, image_url, school
                FROM sl_spells WHERE game = 'elden_ring' {q_filter} {type_filter}
                UNION ALL
                SELECT id + 10000, name, spell_type, COALESCE(fp_cost,0), COALESCE(slots_used,0),
                       COALESCE(int_req,0), COALESCE(fai_req,0), COALESCE(arc_req,0), NULL, school
                FROM sl_err_spells WHERE is_new_to_err = 1 {q_filter} {type_filter}
                ORDER BY spell_type, name LIMIT :lim
            """)
            params = {'lim': limit}
            if q:     params['q']  = f'%{q}%'
            if stype: params['st'] = stype
            rows = db.execute(sql, params).fetchall()
        else:
            conditions = ["game = :g"]
            params = {'g': game, 'lim': limit}
            if stype: conditions.append("spell_type = :st"); params['st'] = stype
            if q:     conditions.append("name LIKE :q");     params['q']  = f'%{q}%'
            where = " AND ".join(conditions)
            rows = db.execute(text(
                f"SELECT id, name, spell_type, fp_cost, slots_required, "
                f"int_requirement, fai_requirement, arc_requirement, image_url, school "
                f"FROM sl_spells WHERE {where} ORDER BY spell_type, name LIMIT :lim"
            ), params).fetchall()

    current_regulation = (
        _err_builder_regulation() if game == 'err'
        else _vanilla_builder_regulation() if game == 'elden_ring'
        else None
    )
    current_magic = {
        _builder_name_key(name): values
        for name, values in (current_regulation or {}).get('magic', {}).items()
    }
    spells = []
    for row in rows:
        current = current_magic.get(_builder_name_key(row[1])) or {}
        current_requirements = current.get('requirements') or {}
        spells.append({
            'id': row[0],
            'name': row[1],
            'type': row[2] or 'Sorcery',
            'fp_cost': current.get('fp_cost', row[3] or 0),
            'stamina_cost': current.get('stamina_cost'),
            'slots': current.get('slots', row[4] or 0),
            'requirements': {
                'int': current_requirements.get('int', row[5] or 0),
                'fai': current_requirements.get('fai', row[6] or 0),
                'arc': current_requirements.get('arc', row[7] or 0),
            },
            'image_url': _er_err_icon(game, 'spell', row[1], row[8]),
            'school': row[9] or '',
            'regulation_id': current.get('regulation_id'),
            'regulation_verified': bool(current),
        })
    response = {
        'spells': spells,
        'resource_scale': 100 if game == 'err' else 10,
        'resource_scale_note': (
            'Elden Ring Reforged intentionally displays FP and stamina on a '
            '100-based scale; values are not divided into vanilla units.'
            if game == 'err' else
            'Values use Elden Ring\'s native displayed FP and stamina scale.'
        ),
    }
    if current_regulation:
        response['regulation_version'] = current_regulation['regulation_version']
        if game == 'elden_ring':
            response['regulation_sha256'] = current_regulation[
                'regulation_sha256'
            ]
    return JsonResponse(response)


@require_http_methods(['GET'])
def api_sl_talismans(request):
    game  = request.GET.get('game', 'elden_ring')[:32]
    q     = request.GET.get('q', '')[:100]
    limit = safe_int(request.GET.get('limit', 1000), 1000, 1, 1000)

    with get_db_session() as db:
        if q:
            rows = db.execute(text(
                "SELECT id, name, effect, weight, image_url "
                "FROM sl_talismans WHERE game = :g AND name LIKE :q "
                "ORDER BY name LIMIT :lim"
            ), {'g': game, 'q': f'%{q}%', 'lim': limit}).fetchall()
        else:
            rows = db.execute(text(
                "SELECT id, name, effect, weight, image_url "
                "FROM sl_talismans WHERE game = :g ORDER BY name LIMIT :lim"
            ), {'g': game, 'lim': limit}).fetchall()

    def _clean_effect(raw, name):
        if not raw:
            return ''
        # Strip wiki boilerplate: "X is a Talisman in Elden Ring. X ..." -> keep after second sentence
        import re
        # Remove "Name is a Talisman in Elden Ring." pattern
        cleaned = re.sub(
            r'^.*?is\s*a\s*Talisman\s*in\s*Elden\s*Ring\.?\s*',
            '',
            raw,
            flags=re.IGNORECASE,
        )
        # Also remove repeated name at start
        if cleaned.startswith(name):
            cleaned = cleaned[len(name):].lstrip()
        # Remove trailing "Players can use Talismans in Elden Ring to boost..." boilerplate
        cleaned = re.sub(
            r'\s*Players\s*can\s*use\s*Talismans.*$',
            '',
            cleaned,
            flags=re.IGNORECASE,
        )
        return cleaned.strip()

    talismans = []
    for r in rows:
        current = (
            _current_err_talisman(r[1])
            if game == 'err'
            else (
                _current_vanilla_talisman(r[1])
                if game == 'elden_ring'
                else None
            )
        )
        cleaned_effect = _clean_effect(r[2], r[1])
        if game == 'err':
            cleaned_effect = (
                _current_err_talisman_effect_text(r[1]) or cleaned_effect
            )
        talismans.append({
            'id': r[0], 'name': r[1], 'effect': cleaned_effect,
            'weight': float((current or {}).get('weight', r[3]) or 0),
            'equip_load_mult': float(
                (current or {}).get(
                    'equip_load_mult',
                    (current or {}).get('modifiers', {}).get('eqload', 1),
                ) or 1
            ),
            'modifiers': _round_display_regulation_values(
                (current or {}).get('modifiers', {})
            ),
            'image_url': _er_err_icon(game, 'talisman', r[1], r[4]),
        })
    response = {'talismans': talismans}
    if game == 'err':
        response['regulation_version'] = _err_builder_regulation()['regulation_version']
    elif game == 'elden_ring':
        regulation = _vanilla_builder_regulation()
        response['regulation_version'] = regulation['regulation_version']
        response['regulation_sha256'] = regulation['regulation_sha256']
    return JsonResponse(response)


@require_http_methods(['GET'])
def api_sl_err_black_cradle_items(request):
    """Return the verified ERR quest/remembrance items from the handoff."""
    regulation = _err_builder_regulation()
    black_cradle = regulation.get('black_cradle', {})
    return JsonResponse({
        'game': 'err',
        'regulation_version': regulation['regulation_version'],
        'items': black_cradle.get('quest_items', []),
        'source_handoff_sha256': black_cradle.get(
            'source_handoff_sha256', ''
        ),
    })


@require_http_methods(['GET'])
def api_sl_aow(request):
    game  = request.GET.get('game', 'elden_ring')[:32]
    q     = request.GET.get('q', '')[:100]
    limit = safe_int(request.GET.get('limit', 1000), 1000, 1, 1000)

    err_description_rows = []
    with get_db_session() as db:
        if q:
            rows = db.execute(text(
                "SELECT id, name, affinity, fp_cost, compatible_weapon_types, image_url, description "
                "FROM sl_ashes_of_war WHERE game = :g AND name LIKE :q "
                "ORDER BY name LIMIT :lim"
            ), {'g': game, 'q': f'%{q}%', 'lim': limit}).fetchall()
        else:
            rows = db.execute(text(
                "SELECT id, name, affinity, fp_cost, compatible_weapon_types, image_url, description "
                "FROM sl_ashes_of_war WHERE game = :g ORDER BY name LIMIT :lim"
            ), {'g': game, 'lim': limit}).fetchall()
        if game == 'err':
            # Regulation params carry costs and equip flags; player-facing
            # skill prose lives in the separate ERR text/content catalog.
            err_description_rows = db.execute(text(
                "SELECT name, effect FROM sl_err_aow_skills "
                "WHERE name != '__GENERAL_CHANGES__' "
                "AND effect IS NOT NULL AND effect <> ''"
            )).fetchall()

    regulation = _aow_regulation_entries(game)
    err_descriptions = {
        _normalize_aow_name(row[0]): row[1] or ''
        for row in err_description_rows
    }
    err_description_aliases = {
        _normalize_aow_name('Barricade Shield'): _normalize_aow_name('Barricade'),
        _normalize_aow_name('The Poison Flower Blooms Twice'):
            _normalize_aow_name('The Rotten Flower Blooms Twice'),
    }
    def _err_aow_description(key, fallback=''):
        lookup = err_description_aliases.get(key, key)
        return err_descriptions.get(lookup) or fallback

    items = {}
    for row in rows:
        key = _normalize_aow_name(row[1])
        verified = regulation.get(key)
        if not verified:
            continue
        item = {
            'id': row[0], 'name': row[1], 'affinity': row[2] or 'standard',
            'fp_cost': row[3] or 0, 'compatible': row[4] or '',
            'image_url': _er_err_icon(game, 'ash_of_war', row[1], row[5]),
            'description': _err_aow_description(key, row[6] or ''),
        }
        items[key] = _with_aow_regulation(item, verified[1] if verified else None)

    # The regulation is the completeness authority. Keep an AoW available even
    # if an older presentation seed omitted it; editorial text can be added
    # without blocking correct compatibility or costs.
    query = q.casefold()
    for key, (name, values) in regulation.items():
        if key in items or (query and query not in name.casefold()):
            continue
        items[key] = _with_aow_regulation({
            'id': None, 'name': name, 'affinity': 'standard',
            'image_url': '', 'description': _err_aow_description(
                key, _AOW_DESCRIPTION_FALLBACKS.get(key, '')
            ),
        }, values)

    ordered = sorted(items.values(), key=lambda item: item['name'].casefold())[:limit]
    response = {
        'aow': ordered,
        'compatibility_source': 'EquipParamGem',
        'fp_cost_source': 'SwordArtsParam',
        'stamina_cost_note': _soulslike_aow_regulation()['notes']['stamina'],
        'resource_scale': 100 if game == 'err' else 10,
        'resource_scale_note': (
            'Elden Ring Reforged intentionally uses its 100-based FP scale.'
            if game == 'err' else
            'Values use Elden Ring\'s native displayed FP scale.'
        ),
    }
    if game == 'err':
        response['regulation_version'] = _err_builder_regulation()[
            'regulation_version'
        ]
    elif game == 'elden_ring':
        regulation = _vanilla_builder_regulation()
        response['regulation_version'] = regulation['regulation_version']
        response['regulation_sha256'] = regulation['regulation_sha256']
    return JsonResponse(response)


@require_http_methods(['GET'])
def api_sl_err_aow_skills(request):
    """GET /api/soulslike/err/aow-skills/ - ERR's full Ashes of War / Skills rebalance table."""
    q     = request.GET.get('q', '')[:100]
    limit = safe_int(request.GET.get('limit', 1000), 1000, 1, 1000)

    with get_db_session() as db:
        sql = (
            "SELECT name, armaments, affinity, effect, scaling_note, acquisition_detail, "
            "is_new_to_err, is_unique_skill, unique_weapon_name "
            "FROM sl_err_aow_skills WHERE name != '__GENERAL_CHANGES__' "
            "AND is_unique_skill = 0"  # unique skills are weapon-locked, never appear in AoW picker
        )
        params = {'lim': limit}
        if q:
            sql += " AND name LIKE :q"
            params['q'] = f'%{q}%'
        sql += " ORDER BY name LIMIT :lim"
        rows = db.execute(text(sql), params).fetchall()

        general = db.execute(text(
            "SELECT effect FROM sl_err_aow_skills WHERE name = '__GENERAL_CHANGES__'"
        )).fetchone()
        vanilla_description_rows = db.execute(text(
            "SELECT name, description FROM sl_ashes_of_war "
            "WHERE game = 'elden_ring' AND description IS NOT NULL AND description <> ''"
        )).fetchall()

    regulation = _aow_regulation_entries('err')
    vanilla_descriptions = {
        _normalize_aow_name(row[0]): row[1] or ''
        for row in vanilla_description_rows
    }
    err_name_aliases = {
        _normalize_aow_name('Barricade'): _normalize_aow_name('Barricade Shield'),
        _normalize_aow_name('The Rotten Flower Blooms Twice'):
            _normalize_aow_name('The Poison Flower Blooms Twice'),
    }
    skills = {}
    for row in rows:
        key = _normalize_aow_name(row[0])
        regulation_key = err_name_aliases.get(key, key)
        verified = regulation.get(regulation_key)
        if not verified:
            # A weapon-locked skill incorrectly marked non-unique in an older
            # content seed is not an equippable Ash of War.
            continue
        item = {
            'name': verified[0], 'armaments': row[1] or '',
            'editorial_armaments': row[1] or '', 'affinity': row[2] or '',
            'effect': row[3] or '', 'description': row[3] or '',
            'scaling_note': row[4] or '', 'acquisition': row[5] or '',
            'is_new': bool(row[6]), 'is_unique_skill': bool(row[7]),
            'unique_weapon_name': row[8] or '',
            'image_url': _er_err_icon('err', 'ash_of_war', verified[0]),
        }
        item = _with_aow_regulation(item, verified[1] if verified else None)
        item['armaments'] = item.get('compatibility_label') or item['armaments']
        skills[regulation_key] = item

    query = q.casefold()
    for key, (name, values) in regulation.items():
        if key in skills or (query and query not in name.casefold()):
            continue
        skills[key] = _with_aow_regulation({
            'name': name, 'armaments': '', 'editorial_armaments': '',
            'affinity': 'standard', 'effect': '', 'description': '',
            'scaling_note': '', 'acquisition': '', 'is_new': False,
            'is_unique_skill': False, 'unique_weapon_name': '',
            'image_url': _er_err_icon('err', 'ash_of_war', name),
        }, values)
        skills[key]['description'] = vanilla_descriptions.get(key, '')
        skills[key]['effect'] = skills[key]['description']
        skills[key]['armaments'] = skills[key]['compatibility_label']

    ordered = sorted(skills.values(), key=lambda item: item['name'].casefold())[:limit]
    return JsonResponse({
        'general_changes': general[0] if general else '',
        'skills': ordered,
        'regulation_version': _err_builder_regulation()['regulation_version'],
        'compatibility_source': 'EquipParamGem',
        'fp_cost_source': 'SwordArtsParam',
        'stamina_cost_note': _soulslike_aow_regulation()['notes']['stamina'],
    })


@require_http_methods(['GET'])
def api_sl_err_curios(request):
    """GET /api/soulslike/err/curios/ - ERR Shadowed Curios system + all 9 curios."""
    with get_db_session() as db:
        system = db.execute(text(
            "SELECT content FROM sl_err_curios WHERE section='system'"
        )).fetchone()
        rows = db.execute(text(
            "SELECT name, trigger_condition, effect_rank1, effect_rank2, effect_rank3, acquisition_detail "
            "FROM sl_err_curios WHERE section='curio' ORDER BY name"
        )).fetchall()

    def choice(value):
        title, separator, description = str(value or '').partition(':')
        return {
            'name': title.strip(),
            'description': description.strip() if separator else title.strip(),
        }

    return JsonResponse({
        'system_overview': system[0] if system else '',
        'curios': [
            {
                'name': r[0], 'trigger': r[1] or '',
                'choices': [choice(value) for value in (r[2], r[3], r[4]) if value],
                # Retained for existing builder clients while they migrate to
                # the correctly named choices contract.
                'effects': [e for e in (r[2], r[3], r[4]) if e],
                'acquisition': r[5] or '',
            }
            for r in rows
        ],
    })


@require_http_methods(['GET'])
def api_sl_err_enkindling(request):
    """
    GET /api/soulslike/err/enkindling/ - ERR Ash of War Enkindling system + all 39 affixes.
    Each affix has 1/2/3-star display text (effect_1_star etc, for UI) and, where the
    tier's effect is a static always-on bonus (not a combat trigger/timed buff), a
    structured static_effect_N JSON the AR/stat calculator can apply directly. NULL
    static_effect_N means that tier's effect is descriptive-only (shown as text, not
    factored into any calculated number) - see populate_enkindling_static_effects.py
    for the full classification rationale.

    static_effect shapes: {"type":"stat_flat","stat":...,"value":N}
      {"type":"stat_flat_multi","stats":{...}}
      {"type":"hp_mult"|"fp_mult"|"stamina_mult"|"equip_load_mult","value":N}
      {"type":"hp_fp_stamina_mult","hp":N,"fp":N,"stamina":N}
      {"type":"poise_flat","value":N}  {"type":"poise_and_equip_load","poise":N,"equip_load_mult":N}
      {"type":"damage_mult","damage_type":...,"value":N}
      {"type":"damage_mult_vs_enemy_type","damage_type":...,"enemy_type":...,"value":N}
        -- the vs_enemy_type ones are always-on passives conditional on enemy category
        (Divine/Undead/Dragon), not timed/triggered - intended to power a "vs this
        enemy type" toggle in the AR display, per user's request, rather than being
        excluded outright.
    """
    with get_db_session() as db:
        system = db.execute(text(
            "SELECT section, content FROM sl_err_enkindling_system ORDER BY section"
        )).fetchall()
        rows = db.execute(text(
            "SELECT name, affinity, effect_1_star, effect_2_star, effect_3_star, "
            "static_effect_1, static_effect_2, static_effect_3 "
            "FROM sl_err_enkindling_affixes ORDER BY name"
        )).fetchall()

    def _parse(raw):
        if not raw:
            return None
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return None

    # Description text remains database-backed, but deterministic calculator
    # values come from the checked-in current regulation contract. This prevents
    # older prose/static_effect seed values from overriding regulation.bin and
    # gives the website and downloadable desktop-app bundle the same numbers.
    deterministic = _err_builder_regulation()['enkindling']['affixes']

    def _static_effect(name, star, raw):
        return deterministic.get(name, {}).get(str(star), _parse(raw))

    return JsonResponse({
        'regulation_version': _err_builder_regulation()['regulation_version'],
        'system_overview': {r[0]: r[1] for r in system},
        'affixes': [
            {
                'name': r[0], 'affinity': r[1],
                'tiers': [
                    {
                        'star': 1, 'text': r[2] or '',
                        'static_effect': _static_effect(r[0], 1, r[5]),
                    },
                    {
                        'star': 2, 'text': r[3] or '',
                        'static_effect': _static_effect(r[0], 2, r[6]),
                    },
                    {
                        'star': 3, 'text': r[4] or '',
                        'static_effect': _static_effect(r[0], 3, r[7]),
                    },
                ],
            }
            for r in rows
        ],
    })


@require_http_methods(['GET'])
def api_sl_err_enkindling_eligible(request):
    """
    GET /api/soulslike/err/enkindling/eligible/?aow=<name>
    Return only affix/rarity combinations represented by actual unnamed
    EquipParamGem rows in the current ERR regulation. Database rows supply
    player-facing effect prose only and never broaden eligibility.
    """
    aow_name = request.GET.get('aow', '').strip()[:200]
    if not aow_name:
        return JsonResponse({'error': 'aow parameter required'}, status=400)

    verified = _aow_regulation_entries('err').get(
        _normalize_aow_name(aow_name)
    )
    if not verified:
        return JsonResponse({
            'aow': aow_name,
            'affixes': [],
            'regulation_verified': False,
            'eligibility_source': 'EquipParamGem',
        }, status=404)

    variants = verified[1].get('enkindling_variants', [])
    with get_db_session() as db:
        rows = db.execute(text("""
            SELECT name, affinity, effect_1_star, effect_2_star, effect_3_star,
                   static_effect_1, static_effect_2, static_effect_3
            FROM sl_err_enkindling_affixes ORDER BY name
        """)).fetchall()

    def _parse(raw):
        if not raw:
            return None
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return None

    prose = {
        row[0]: {
            'affinity': row[1],
            'text': {1: row[2] or '', 2: row[3] or '', 3: row[4] or ''},
            'static': {1: _parse(row[5]), 2: _parse(row[6]), 3: _parse(row[7])},
        }
        for row in rows
    }
    deterministic = _err_builder_regulation()['enkindling']['affixes']
    variants_by_affix = {}
    for variant in variants:
        variants_by_affix.setdefault(variant['affix'], []).append(variant)

    affixes = []
    rarity_order = {'common': 1, 'rare': 2, 'legendary': 3}
    for affix_name, affix_variants in sorted(variants_by_affix.items()):
        affix_variants.sort(key=lambda value: rarity_order[value['rarity']])
        details = prose.get(affix_name, {})
        tiers = []
        for variant in affix_variants:
            star = variant['rarity_star']
            tiers.append({
                'star': star,
                'rarity': variant['rarity'],
                'text': (details.get('text') or {}).get(star, ''),
                'static_effect': deterministic.get(affix_name, {}).get(
                    str(star), (details.get('static') or {}).get(star)
                ),
                'regulation_id': variant['regulation_id'],
                'sp_effect_ids': variant['sp_effect_ids'],
                'affinity': variant['affinity'],
                'compatible_weapon_types': variant['compatible_weapon_types'],
            })
        affixes.append({
            'name': affix_name,
            'affinity': affix_variants[-1]['affinity'],
            'allowed_rarities': [
                variant['rarity'] for variant in affix_variants
            ],
            'tiers': tiers,
        })

    return JsonResponse({
        'aow': verified[0],
        'regulation_version': _err_builder_regulation()['regulation_version'],
        'affixes': affixes,
        'variants': variants,
        'regulation_verified': True,
        'eligibility_source': 'EquipParamGem',
    })


@require_http_methods(['GET'])
def api_sl_err_fortunes(request):
    """GET /api/soulslike/err/fortunes/ - all ERR Fortunes grouped by type."""
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT id, name, fortune_type, description, buffs, drawbacks, "
            "unique_effects, how_to_unlock, minor_effects "
            "FROM sl_err_fortunes ORDER BY fortune_type, name"
        )).fetchall()

    import json as _json
    def _parse(val):
        if not val: return []
        try: return _json.loads(val)
        except Exception: return [val]

    fortune_contract = _err_builder_regulation()['fortune_calculation_contract']
    main_modifiers = fortune_contract['main_fortunes']
    minor_modifiers = fortune_contract['minor_fortune']
    return JsonResponse({
        'regulation_version': _err_builder_regulation()['regulation_version'],
        'fortunes': [
        {
            'id':            r[0],
            'name':          r[1],
            'fortune_type':  r[2] or 'common',
            'description':   r[3] or '',
            'buffs':         _parse(r[4]),
            'drawbacks':     _parse(r[5]),
            'unique_effects': r[6] or '',
            'how_to_unlock': r[7] or '',
            'minor_effects':  r[8] or '',
            'modifiers': main_modifiers.get(r[1], {}),
            'minor_modifiers': minor_modifiers,
        }
        for r in rows
    ]})


@require_http_methods(['GET'])
def api_sl_err_runeforging(request):
    """GET /api/soulslike/err/runeforging/ - ERR Runeforging system + categories + Binding Runes."""
    with get_db_session() as db:
        system = db.execute(text(
            "SELECT content FROM sl_err_runeforging WHERE section='system'"
        )).fetchone()
        categories = db.execute(text(
            "SELECT great_rune_name, rune_category_name, cost_pieces, max_forges, content "
            "FROM sl_err_runeforging WHERE section='category' ORDER BY id"
        )).fetchall()
        runes = db.execute(text(
            "SELECT name, rune_type, effect, max_forge_level, ng_plus_only "
            "FROM sl_err_binding_runes ORDER BY rune_type, name"
        )).fetchall()

    rune_contract = _err_builder_regulation()[
        'binding_rune_calculation_contract'
    ]['runes']
    runes_by_category = {}
    for name, rune_type, effect, max_forge, ng_plus in runes:
        calculation = rune_contract.get(name, {})
        runes_by_category.setdefault(rune_type, []).append({
            'name': name, 'effect': effect or '',
            'max_forge_level': max_forge, 'ng_plus_only': bool(ng_plus),
            'modifiers': calculation,
            'calculation_verified': bool(calculation),
            'calculation_source': (
                'SpEffectParam' if calculation else None
            ),
        })

    return JsonResponse({
        'regulation_version': _err_builder_regulation()['regulation_version'],
        'calculation_scope': (
            'Only Binding Runes with a verified name-to-SpEffectParam tier '
            'chain expose calculator data. Other effect text is descriptive '
            'and is not presented as an exact modifier.'
        ),
        'system_overview': system[0] if system else '',
        'categories': [
            {
                'great_rune': c[0] or '', 'category': c[1], 'cost_pieces': c[2],
                'max_forges': c[3], 'note': c[4] or '',
                'binding_runes': runes_by_category.get(c[1], []),
            }
            for c in categories
        ],
    })


@require_http_methods(['GET'])
def api_sl_err_affinities(request):
    """GET /api/soulslike/err/affinities/ - ERR's reworked + new Affinities."""
    with get_db_session() as db:
        general = db.execute(text(
            "SELECT effect FROM sl_err_affinities WHERE name='__GENERAL__'"
        )).fetchone()
        rows = db.execute(text(
            "SELECT name, whetblade, scaling_increase_stat, damage_type_change, effect, is_new_to_err "
            "FROM sl_err_affinities WHERE name != '__GENERAL__' ORDER BY name"
        )).fetchall()

    return JsonResponse({
        'regulation_version': _err_builder_regulation()['regulation_version'],
        'general_note': general[0] if general else '',
        'affinities': [
            {
                'name': r[0], 'whetblade': r[1] or '', 'scaling_stat': r[2] or '',
                'damage_type_change': r[3] or '', 'effect': r[4] or '', 'is_new': bool(r[5]),
            }
            for r in rows
        ],
    })


@require_http_methods(['GET'])
def api_sl_err_crystal_tears(request):
    """GET /api/soulslike/err/crystal-tears/ - ERR Wondrous Physick Crystal Tears."""
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT name, effect, location, duration_sec, is_new_to_err "
            "FROM sl_err_crystal_tears ORDER BY name"
        )).fetchall()

    return JsonResponse({
        'regulation_version': _err_builder_regulation()['regulation_version'],
        'tears': [
        {
            'name': r[0], 'effect': r[1] or '', 'location': r[2] or '',
            'duration': r[3] or '', 'is_new': bool(r[4]),
        }
        for r in rows
    ]})


@require_http_methods(['GET'])
def api_sl_err_consumables(request):
    """GET /api/soulslike/err/consumables/?category=Grease - ERR Tools/Consumables."""
    category = request.GET.get('category', '')[:32]
    with get_db_session() as db:
        if category:
            rows = db.execute(text(
                "SELECT category, name, effect, duration_sec, is_new_to_err, acquisition "
                "FROM sl_err_consumables WHERE category = :cat ORDER BY name"
            ), {'cat': category}).fetchall()
        else:
            rows = db.execute(text(
                "SELECT category, name, effect, duration_sec, is_new_to_err, acquisition "
                "FROM sl_err_consumables ORDER BY category, name"
            )).fetchall()

    return JsonResponse({'consumables': [
        {
            'category': r[0], 'name': r[1], 'effect': r[2] or '',
            'duration': r[3] or '', 'is_new': bool(r[4]), 'acquisition': r[5] or '',
        }
        for r in rows
    ]})


@require_http_methods(['GET'])
def api_sl_err_armor_passives(request):
    """GET /api/soulslike/err/armor-passives/ - ERR Armor piece + set passive effects."""
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT armor_name, passive_effect, is_set FROM sl_err_armor_passives ORDER BY is_set, armor_name"
        )).fetchall()
        changes = db.execute(text(
            "SELECT armor_name, change_text FROM sl_err_armor_changes ORDER BY armor_name"
        )).fetchall()

    return JsonResponse({
        'passives': [
            {'name': r[0], 'effect': r[1] or '', 'is_set': bool(r[2])}
            for r in rows
        ],
        'new_or_relocated': [
            {'name': r[0], 'note': r[1] or ''} for r in changes
        ],
    })


@require_http_methods(['GET'])
def api_sl_err_weapon_changes(request):
    """GET /api/soulslike/err/weapon-changes/ - ERR weapon stat/behavior changes from vanilla + passives."""
    with get_db_session() as db:
        changes = db.execute(text(
            "SELECT weapon_name, weapon_class, change_text FROM sl_err_vanilla_weapon_changes "
            "ORDER BY weapon_class, weapon_name"
        )).fetchall()
        passives = db.execute(text(
            "SELECT weapon_name, passive_effect, fated_effect, acquisition, description "
            "FROM sl_err_weapon_passives ORDER BY weapon_name"
        )).fetchall()

    return JsonResponse({
        'changes': [
            {'weapon_name': r[0], 'weapon_class': r[1] or '', 'change_text': r[2] or ''}
            for r in changes
        ],
        'passives': [
            {'weapon_name': r[0], 'passive_effect': r[1] or '', 'fated_effect': r[2] or '',
             'acquisition': r[3] or '', 'description': r[4] or ''}
            for r in passives
        ],
    })


@require_http_methods(['GET'])
def api_sl_err_spell_changes(request):
    """GET /api/soulslike/err/spell-changes/ - ERR spell/incantation changes from vanilla."""
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT spell_name, spell_type, school, change_text FROM sl_err_vanilla_spell_changes "
            "ORDER BY school, spell_name"
        )).fetchall()

    return JsonResponse({'changes': [
        {'spell_name': r[0], 'spell_type': r[1] or '', 'school': r[2] or '', 'change_text': r[3] or ''}
        for r in rows
    ]})


@require_http_methods(['GET'])
def api_sl_err_character_changes(request):
    """GET /api/soulslike/err/character-changes/ - ERR character/stat system changes."""
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT section, content FROM sl_err_character_changes ORDER BY section"
        )).fetchall()

    return JsonResponse({'changes': [
        {'section': r[0], 'content': r[1] or ''} for r in rows
    ]})


@require_http_methods(['GET'])
def api_sl_ar_data(request):
    """
    GET /api/soulslike/ar-data/?game=elden_ring
    Returns everything needed for client-side AR calculation:
    - Correction curves (scaling fraction at each stat 0-149), exact game data
    - Attack Element Correct entries (which stats scale which damage type, per AEC id)
    Damage type indices: 0=phy, 1=mag, 2=fire, 3=lit, 4=holy (matches game data order).
    Weapon-specific AR rows are fetched per-weapon via api_sl_weapon_ar_variants.
    """
    game = request.GET.get('game', 'elden_ring')[:32]
    if game in ('elden_ring', 'err'):
        regulation = (
            _err_builder_regulation()
            if game == 'err'
            else _vanilla_builder_regulation()
        )
        response = {
            'curves': regulation['curves'],
            'aec': regulation['aec'],
            'reinforce': regulation['reinforce'],
            'scaling_tiers': _scaling_tiers_payload(game),
        }
        response['regulation_version'] = regulation['regulation_version']
        if game == 'elden_ring':
            response['regulation_sha256'] = regulation['regulation_sha256']
        return JsonResponse(response)

    with get_db_session() as db:
        curve_rows = db.execute(text(
            "SELECT id, curve_json FROM sl_correction_graphs WHERE game = :g"
        ), {'g': game}).fetchall()
        aec_rows = db.execute(text(
            "SELECT id, correct_json FROM sl_attack_element_correct WHERE game = :g"
        ), {'g': game}).fetchall()
        reinforce_rows = db.execute(text(
            "SELECT id, max_attack_mult, max_scaling_mult, max_level FROM sl_reinforce_types WHERE game = :g"
        ), {'g': game}).fetchall()

    def _reinforce_payload(row):
        scaling = json.loads(row[2])
        if game == 'err':
            scaling = _ERR_MAX_SCALING_BY_REINFORCE_TYPE.get(row[0], scaling)
        return {
            'attack': json.loads(row[1]),
            'scaling': scaling,
            'max_level': row[3],
        }

    return JsonResponse({
        'curves': {str(r[0]): json.loads(r[1]) for r in curve_rows},
        'aec': {str(r[0]): json.loads(r[1]) for r in aec_rows},
        # reinforce[typeId] = { attack: {0: mult, ...}, scaling: {str: mult, ...}, max_level: 25 }
        'reinforce': {str(r[0]): _reinforce_payload(r) for r in reinforce_rows},
    })


@require_http_methods(['GET'])
def api_sl_weapon_ar_variants(request, weapon_name):
    """GET /api/soulslike/weapons/<name>/ar-variants/ - all affinity AR data for one weapon."""
    game = request.GET.get('game', 'elden_ring')[:32]
    if game in ('elden_ring', 'err'):
        regulation = (
            _err_builder_regulation()
            if game == 'err'
            else _vanilla_builder_regulation()
        )
        current_variants = (
            _current_err_weapon_variants(weapon_name)
            if game == 'err'
            else _current_vanilla_weapon_variants(weapon_name)
        )
        if current_variants is not None:
            variants = []
            for affinity, values in current_variants.items():
                max_level = int(values.get('max_upgrade', 0) or 0)
                base_scaling = _variant_scaling_at_level(
                    regulation, values, game, 0
                )
                variants.append({
                    'affinity': affinity,
                    'is_dlc': bool(values.get('is_dlc', False)),
                    **values,
                    'scaling_values': base_scaling['values'],
                    'scaling_grades': base_scaling['grades'],
                    'scaling_by_upgrade': [
                        _variant_scaling_at_level(
                            regulation, values, game, level
                        )
                        for level in range(max_level + 1)
                    ],
                })
            response = {
                'variants': variants,
                'scaling_tiers': _scaling_tiers_payload(game),
            }
            if game == 'err':
                response['regulation_version'] = regulation[
                    'regulation_version'
                ]
            else:
                response['regulation_version'] = regulation[
                    'regulation_version'
                ]
                response['regulation_sha256'] = regulation[
                    'regulation_sha256'
                ]
            return JsonResponse(response)
        response = {
            'variants': [],
            'calculation_available': False,
            'regulation_verified': False,
            'reason': (
                'This weapon references calculation data that is not present '
                'in the current verified regulation bundle.'
            ),
            'regulation_version': regulation['regulation_version'],
        }
        if game == 'elden_ring':
            response['regulation_sha256'] = regulation['regulation_sha256']
        return JsonResponse(response)

    with get_db_session() as db:
        rows = db.execute(text("""
            SELECT affinity, is_dlc, requirements_json, attack_json,
                   attribute_scaling_json, attack_element_correct_id, calc_correct_graph_json,
                   reinforce_type_id
            FROM sl_weapon_ar_data WHERE weapon_name = :name AND game = :g
        """), {'name': weapon_name, 'g': game}).fetchall()

    fated_type = None
    if game == 'err':
        fated_type = next((r[7] for r in rows if r[0] == 'Soporific'), None)

    return JsonResponse({'variants': [
        {
            'affinity': r[0],
            'is_dlc': bool(r[1]),
            'requirements': json.loads(r[2]) if r[2] else {},
            'attack': json.loads(r[3]) if r[3] else {},
            'scaling': json.loads(r[4]) if r[4] else {},
            'aec_id': r[5],
            'calc_correct_graph_ids': json.loads(r[6]) if r[6] else {},
            'reinforce_type_id': (
                _effective_err_reinforce_type(r[0], r[7], fated_type)
                if game == 'err' else r[7]
            ),
        }
        for r in rows
    ]})


@require_http_methods(['GET'])
def api_sl_boss_registry(request):
    """GET /api/soulslike/bosses/?game=elden_ring&mode=vanilla - Boss list for mortality tracker."""
    game = request.GET.get('game', 'elden_ring')[:32] or 'elden_ring'
    mode = (request.GET.get('mode', '') or 'vanilla')[:32]
    if game == 'nrftw':
        from .nrftw_releases import nrftw_boss_registry
        bosses = nrftw_boss_registry()
        return JsonResponse({
            'game': game, 'mode': 'early_access', 'total': len(bosses),
            'bosses': bosses,
        })
    if game == 'mortal_shell_2':
        from .mortal_shell_2_releases import mortal_shell_2_boss_registry
        bosses = mortal_shell_2_boss_registry()
        return JsonResponse({
            'game': game, 'mode': 'retail', 'total': len(bosses),
            'bosses': bosses,
        })
    if mode not in ('vanilla', 'err'):
        mode = 'vanilla'
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT boss_key, boss_name, location, region, tier, sort_order "
            "FROM sl_boss_registry WHERE game=:g AND game_mode=:m ORDER BY sort_order"
        ), {'g': game, 'm': mode}).fetchall()
    bosses = [
        {'key': r[0], 'name': r[1], 'location': r[2],
         'region': r[3], 'tier': r[4]}
        for r in rows
    ]
    existing_keys = {boss['key'] for boss in bosses}
    bosses.extend(
        boss for boss in supplemental_bosses(game, mode)
        if boss['key'] not in existing_keys
    )
    return JsonResponse({
        'game': game, 'mode': mode, 'total': len(bosses),
        'bosses': bosses,
    })


@require_http_methods(['GET'])
def api_sl_spirit_ashes(request):
    """GET /api/soulslike/spirit-ashes/?game=elden_ring - Spirit Ashes for the builder."""
    game = request.GET.get('game', 'elden_ring')[:32]
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT name, fp_cost, hp_cost, enrage_fp_cost, summon_type, "
            "passive_behavior, enraged_behavior, acquisition_detail, is_new_to_err "
            "FROM sl_spirit_ashes WHERE game = :g AND name != '__SYSTEM__' ORDER BY name"
        ), {'g': game}).fetchall()
    regulation = (
        _err_builder_regulation()
        if game == 'err' else _vanilla_builder_regulation()
    ) if game in {'err', 'elden_ring'} else {}
    regulation_spirits = regulation.get('spirit_ashes', {})

    def spirit_key(value):
        key = _builder_name_key(value)
        if key.endswith("'s ashes"):
            key = key[:-8]
        elif key.endswith(' ashes'):
            key = key[:-6]
        return key.rstrip()

    regulation_by_key = {
        spirit_key(name): values
        for name, values in regulation_spirits.items()
    }
    ashes = []
    for r in rows:
        current = regulation_by_key.get(spirit_key(r[0])) or {}
        cost_verified = bool(current.get('cost_regulation_verified'))
        fp_cost = current.get('fp_cost') if cost_verified else r[1]
        hp_cost = current.get('hp_cost') if cost_verified else r[2]
        ashes.append({
            'name': r[0], 'fp_cost': fp_cost or 0, 'hp_cost': hp_cost or 0,
            'enrage_fp_cost': r[3] or 0,
            'summon_type': current.get('summon_type') or r[4] or 'grave',
            'passive_behavior': r[5] or '', 'enraged_behavior': r[6] or '',
            'acquisition': r[7] or '', 'is_new_to_err': bool(r[8]),
            'regulation_verified': bool(current),
            'cost_regulation_verified': cost_verified,
            'regulation': current,
        })
    has_regulation_spirits = bool(regulation_spirits)
    return JsonResponse({'ashes': ashes, 'data_scope': (
        'regulation_linked' if has_regulation_spirits else 'catalog_only'
    ),
     'regulation_version': regulation.get('regulation_version'),
     'scope_note': (
         'Summon identity, NPC link, type, base cost, and +0 through +10 '
         'scaling effects come from BuddyParam and EquipParamGoods. Narrative '
         'behavior and acquisition text remain catalog fields.'
         if has_regulation_spirits else
         'This release does not yet contain the same-version BuddyParam and '
         'EquipParamGoods join. Costs and narrative fields remain catalog-only.'
     ), 'resource_scale_note': (
        'Elden Ring Reforged intentionally uses its 100-based FP scale.'
        if game == 'err' else
        'Values use Elden Ring\'s native displayed FP scale.'
    )})


@require_http_methods(['GET'])
def api_sl_crystal_tears(request):
    """GET /api/soulslike/crystal-tears/?game=elden_ring - Crystal Tears for Wondrous Physick."""
    game = request.GET.get('game', 'elden_ring')[:32]
    with get_db_session() as db:
        if game == 'err':
            rows = db.execute(text(
                "SELECT name, effect, location, duration_sec, is_new_to_err "
                "FROM sl_err_crystal_tears ORDER BY name"
            )).fetchall()
            regulation = _err_builder_regulation()
            current_tears = deepcopy(regulation.get('crystal_tears', {}))
            for name, overlay in _ERR_CRYSTAL_TEAR_EXACT_OVERLAYS.items():
                current_tears[name] = {
                    **current_tears.get(name, {}), **deepcopy(overlay),
                }
            tears = []
            seen = set()
            for r in rows:
                regulation_name = _ERR_CRYSTAL_TEAR_NAME_ALIASES.get(
                    r[0], r[0]
                )
                current = deepcopy(current_tears.get(regulation_name) or {})
                duration = current.pop('duration_seconds', None)
                tears.append({
                    'name': r[0],
                    'effect': _ERR_CRYSTAL_TEAR_EFFECT_CORRECTIONS.get(
                        r[0], r[1] or ''
                    ),
                    'location': r[2] or '',
                    'duration': duration if duration is not None else (r[3] or ''),
                    'is_new': bool(r[4]), **current,
                })
                seen.add(regulation_name)
            for name, current_value in current_tears.items():
                if name in seen:
                    continue
                current = deepcopy(current_value)
                duration = current.pop('duration_seconds', None)
                tears.append({
                    'name': name,
                    'effect': ' · '.join(current.get('regulation_effects') or []),
                    'location': '', 'duration': duration,
                    'is_new': int(current.get('regulation_id', 0)) >= 2000000,
                    **current,
                })
            tears.sort(key=lambda value: value['name'])
            return JsonResponse({
                'tears': tears,
                'data_scope': (
                    'regulation_linked' if current_tears else 'catalog_only'
                ),
                'regulation_version': regulation['regulation_version'],
                'scope_note': (
                    'Names and descriptions use the ERR catalog; duration and '
                    'calculation modifiers come only from this ERR release\'s '
                    'EquipParamGoods to SpEffectParam links.'
                    if current_tears else
                    'The active ERR release does not yet include the matching '
                    'EquipParamGoods to SpEffectParam join. No vanilla values '
                    'are substituted.'
                ),
            })
        else:
            # ER vanilla crystal tears - hardcoded since no separate table exists yet
            # Names remain the public catalog; calculable values are overlaid
            # from the supplied Vanilla regulation snapshot below.
            er_tears = [
                {'name': 'Crimson Crystal Tear', 'effect': 'Partially restores HP'},
                {'name': 'Cerulean Crystal Tear', 'effect': 'Partially restores FP'},
                {'name': 'Greenspill Crystal Tear', 'effect': 'Temporarily boosts max Stamina'},
                {'name': 'Opaline Bubbletear', 'effect': 'Negates one lethal attack'},
                {'name': 'Crimsonburst Crystal Tear', 'effect': 'Gradually restores HP for a time'},
                {'name': 'Greenburst Crystal Tear', 'effect': 'Temporarily boosts Stamina recovery speed'},
                {'name': 'Speckled Hardtear', 'effect': 'Temporarily raises all resistances'},
                {'name': 'Stonebarb Cracked Tear', 'effect': 'Temporarily makes it easier to break enemy stances'},
                {'name': 'Thorny Cracked Tear', 'effect': 'Temporarily boosts successive attack power'},
                {'name': 'Winged Crystal Tear', 'effect': 'Temporarily reduces Equip Load to nearly nothing'},
                {'name': 'Strength-knot Crystal Tear', 'effect': 'Temporarily boosts Strength'},
                {'name': 'Dexterity-knot Crystal Tear', 'effect': 'Temporarily boosts Dexterity'},
                {'name': 'Intelligence-knot Crystal Tear', 'effect': 'Temporarily boosts Intelligence'},
                {'name': 'Faith-knot Crystal Tear', 'effect': 'Temporarily boosts Faith'},
                {'name': 'Flame-Shrouding Cracked Tear', 'effect': 'Temporarily boosts Fire attack power'},
                {'name': 'Magic-Shrouding Cracked Tear', 'effect': 'Temporarily boosts Magic attack power'},
                {'name': 'Lightning-Shrouding Cracked Tear', 'effect': 'Temporarily boosts Lightning attack power'},
                {'name': 'Holy-Shrouding Cracked Tear', 'effect': 'Temporarily boosts Holy attack power'},
                {'name': 'Ruptured Crystal Tear', 'effect': 'Causes a massive explosion after a delay'},
                {'name': 'Crimson Bubbletear', 'effect': 'Restores HP when HP falls below a certain level'},
                {'name': 'Crimsonwhorl Bubbletear', 'effect': 'Converts incoming non-physical damage into HP for a short time'},
                {'name': 'Opaline Hardtear', 'effect': 'Temporarily boosts all damage negation'},
                {'name': 'Bloodsucking Cracked Tear', 'effect': 'Temporarily boosts attack power but continuously drains HP'},
                {'name': 'Spiked Cracked Tear', 'effect': 'Temporarily boosts charged attack power'},
                {'name': 'Twiggy Cracked Tear', 'effect': 'Prevents rune loss upon death for a time'},
                {'name': 'Purifying Crystal Tear', 'effect': 'Purifies the Lord of Blood\'s curse'},
                {'name': 'Leaden Hardtear', 'effect': 'Temporarily increases poise'},
                {'name': 'Cerulean Hidden Tear', 'effect': 'Eliminates all FP consumption for a brief time'},
                {'name': 'Deflecting Hardtear', 'effect': 'Temporarily allows attacking without breaking guard'},
                {'name': 'Crimsonspill Crystal Tear', 'effect': 'Temporarily boosts max HP'},
            ]
            regulation = _vanilla_builder_regulation()
            regulation_tears = deepcopy(regulation.get('crystal_tears', {}))
            for name, overlay in _ER_CRYSTAL_TEAR_EXACT_OVERLAYS.items():
                regulation_tears[name] = {
                    **regulation_tears.get(name, {}), **deepcopy(overlay),
                }
            for tear in er_tears:
                current = regulation_tears.get(tear['name']) or {}
                tear.update(deepcopy(current))
                if current.get('duration_seconds') is not None:
                    tear['duration'] = current['duration_seconds']
            existing_names = {tear['name'] for tear in er_tears}
            for name, current_value in regulation_tears.items():
                if name in existing_names:
                    continue
                current = deepcopy(current_value)
                duration = current.pop('duration_seconds', None)
                er_tears.append({
                    'name': name,
                    'effect': ' · '.join(current.get('regulation_effects') or []),
                    'duration': duration,
                    **current,
                })
            er_tears.sort(key=lambda value: value['name'])
            return JsonResponse({
                'tears': er_tears,
                'regulation_sha256': regulation['regulation_sha256'],
            })


@require_http_methods(['GET'])
def api_sl_armor(request):
    game  = request.GET.get('game', 'elden_ring')[:32]
    # ERR retains the ER catalog/IDs used by saved builds, but its regulation
    # changes armor weight and poise. Query the shared catalog and overlay the
    # current regulation values without rewriting the database.
    catalog_game = 'elden_ring' if game == 'err' else game
    q     = request.GET.get('q', '')[:100]
    limit = safe_int(request.GET.get('limit', 1000), 1000, 1, 1000)

    with get_db_session() as db:
        if q:
            rows = db.execute(text(
                "SELECT id, name, armor_type, physical_defense, magic_defense, "
                "fire_defense, lightning_defense, holy_defense, poise, weight, image_url "
                "FROM sl_armor WHERE game = :g AND name LIKE :q ORDER BY name LIMIT :lim"
            ), {'g': catalog_game, 'q': f'%{q}%', 'lim': limit}).fetchall()
        else:
            rows = db.execute(text(
                "SELECT id, name, armor_type, physical_defense, magic_defense, "
                "fire_defense, lightning_defense, holy_defense, poise, weight, image_url "
                "FROM sl_armor WHERE game = :g ORDER BY name LIMIT :lim"
            ), {'g': catalog_game, 'lim': limit}).fetchall()

    armor = []
    catalog_names = set()
    for r in rows:
        catalog_key = _builder_name_key(r[1])
        catalog_names.add(catalog_key)
        # The original presentation seed calls regulation's Chain Gauntlets
        # simply "Gauntlets". Treat it as the same durable catalog row so the
        # regulation overlay does not append an unsaveable duplicate.
        if catalog_key == 'gauntlets':
            catalog_names.add('chain gauntlets')
        current = (
            _current_err_armor(r[1])
            if game == 'err'
            else (
                _current_vanilla_armor(r[1])
                if game == 'elden_ring'
                else None
            )
        )
        current_defense = (current or {}).get('defense', {})
        armor.append({'id': r[0], 'name': r[1], 'type': r[2] or 'set',
         'defense': {
             'phy': float(current_defense.get('phy', r[3]) or 0),
             'mag': float(current_defense.get('mag', r[4]) or 0),
             'fir': float(current_defense.get('fir', r[5]) or 0),
             'lit': float(current_defense.get('lit', r[6]) or 0),
             'hol': float(current_defense.get('hol', r[7]) or 0),
             **{
                 key: float(value or 0)
                 for key, value in current_defense.items()
                 if key not in {'phy', 'mag', 'fir', 'lit', 'hol'}
             },
         },
         'poise': float((current or {}).get('poise', r[8]) or 0),
         'poise_rate': (
             float(current.get('poise_rate'))
             if current and current.get('poise_rate') is not None
             else None
         ),
         'weight': round(float((current or {}).get('weight', r[9]) or 0), 1),
         'resistances': (current or {}).get('resistances', {}),
         'passive_effects': ((current or {}).get('passive') or {}).get(
             'descriptions', []
         ),
         'passive': (current or {}).get('passive'),
         'passive_calculation_ready': bool(
             ((current or {}).get('passive') or {}).get('calculation_ready')
         ),
         'regulation_id': (current or {}).get('regulation_id'),
         'regulation_verified': bool(current),
         'image_url': _er_err_icon(game, 'armor', r[1], r[10])})
    if game in ('elden_ring', 'err'):
        # Newly named regulation equipment may not have a row in an older
        # presentation catalog. The checked-in regulation bundle remains the
        # completeness authority for both ER and ERR.
        query_key = q.casefold()
        current_regulation = (
            _err_builder_regulation()
            if game == 'err' else _vanilla_builder_regulation()
        )
        for name, current in current_regulation.get('armor', {}).items():
            if _builder_name_key(name) in catalog_names:
                continue
            if query_key and query_key not in name.casefold():
                continue
            current_defense = current.get('defense', {})
            armor.append({
                'id': None,
                'name': name,
                'type': current.get('type') or 'set',
                'defense': {
                    key: float(value or 0)
                    for key, value in current_defense.items()
                },
                'poise': float(current.get('poise') or 0),
                'poise_rate': (
                    float(current['poise_rate'])
                    if current.get('poise_rate') is not None else None
                ),
                'weight': round(float(current.get('weight') or 0), 1),
                'resistances': current.get('resistances', {}),
                'passive_effects': (current.get('passive') or {}).get(
                    'descriptions', []
                ),
                'passive': current.get('passive'),
                'passive_calculation_ready': bool(
                    (current.get('passive') or {}).get('calculation_ready')
                ),
                'regulation_id': current.get('regulation_id'),
                'regulation_verified': True,
                'image_url': _er_err_icon(game, 'armor', name),
            })
            if len(armor) >= limit:
                break
    response = {'armor': armor}
    if game == 'err':
        response['regulation_version'] = _err_builder_regulation()['regulation_version']
    elif game == 'elden_ring':
        regulation = _vanilla_builder_regulation()
        response['regulation_version'] = regulation['regulation_version']
        response['regulation_sha256'] = regulation['regulation_sha256']
    return JsonResponse(response)


def _record_sl_build_legacy(db, row, game):
    """Keep one durable profile receipt per saved ER/ERR build."""
    if not row:
        return
    from .legacy_history import record_legacy_history
    game_name = 'Elden Ring Reforged' if game == 'err' else 'Elden Ring'
    record_legacy_history(
        db,
        user_id=row['user_id'],
        record_type='build',
        source_type='soulslike_build',
        source_id=f"{game}:{row['id']}",
        title=row['name'],
        summary=row['description'],
        game_name=game_name,
        record_url=f"/soulslike/builder/?view={row['share_token']}&game={game}",
        occurred_at=row['created_at'],
        is_public=bool(row['is_public']),
        metadata={'level': int(row['total_level'] or 1)},
    )


_SL_EQUIPMENT_REF_FIELDS = {
    'rh1': 'rh1_weapon_id', 'rh2': 'rh2_weapon_id',
    'rh3': 'rh3_weapon_id', 'lh1': 'lh1_weapon_id',
    'lh2': 'lh2_weapon_id', 'lh3': 'lh3_weapon_id',
    'helm': 'helm_id', 'chest': 'chest_id',
    'gauntlet': 'gauntlet_id', 'leg': 'leg_id',
    'talisman1': 'talisman_1_id', 'talisman2': 'talisman_2_id',
    'talisman3': 'talisman_3_id', 'talisman4': 'talisman_4_id',
}


def _sl_validate_equipment_refs(data):
    """Prevent a selected catalog item from being silently saved as empty."""
    refs = data.get('equipment_refs')
    if refs is None:
        # Backwards compatibility for desktop and older browser clients.
        return None
    if not isinstance(refs, dict):
        return 'The equipment manifest is invalid. Refresh and try again.'
    for slot, field in _SL_EQUIPMENT_REF_FIELDS.items():
        selected = refs.get(slot)
        if selected is None:
            continue
        if not isinstance(selected, dict):
            return f'The saved equipment entry for {slot} is invalid.'
        item_id = safe_int(selected.get('id'), None, 1)
        payload_id = safe_int(data.get(field), None, 1)
        if item_id and payload_id == item_id:
            continue
        item_name = sanitize_text(str(selected.get('name') or '')[:200])
        label = item_name or slot.replace('_', ' ')
        return (
            f'{label} does not have a persistent catalog ID and was not saved. '
            'Refresh the builder and select it again.'
        )
    return None


@web_verified_required
@ratelimit(key='user', rate='50/h', block=True)
@require_http_methods(['GET', 'POST'])
def api_sl_builds(request):
    """GET user builds, POST to save a new build."""
    if request.method == 'POST':
        gate = require_verified(request)
        if gate: return gate
    import json as _json
    import secrets as _sec
    game  = request.GET.get('game', 'elden_ring')[:32]
    # Explicit allowlist - never interpolate user input into table names
    _GAME_TABLES = {'elden_ring': 'sl_er_builds', 'err': 'sl_err_builds'}
    table = _GAME_TABLES.get(game)
    if not table:
        return JsonResponse({'error': 'Unsupported game'}, status=400)
    uid   = request.web_user.id

    if request.method == 'GET':
        with get_db_session() as db:
            rows = db.execute(text(
                "SELECT id, name, total_level, playstyle_tag, is_public, "
                "upvotes, share_token, created_at, updated_at "
                f"FROM {table} WHERE user_id = :uid ORDER BY updated_at DESC LIMIT 500"
            ), {'uid': uid}).fetchall()
        return JsonResponse({'builds': [
            {'id': r[0], 'name': r[1], 'level': r[2], 'tag': r[3],
             'is_public': bool(r[4]), 'upvotes': r[5],
             'share_token': r[6], 'created_at': r[7], 'updated_at': r[8]}
            for r in rows
        ]})

    try:
        data = _json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    equipment_error = _sl_validate_equipment_refs(data)
    if equipment_error:
        return JsonResponse({'error': equipment_error}, status=409)

    name = sanitize_text(str(data.get('name', 'Untitled Build'))[:200])
    if not name:
        return JsonResponse({'error': 'Build name required'}, status=400)
    requested_build_id = safe_int(data.get('build_id'), None)
    device_local_import = data.get('device_local_import') is True
    if device_local_import and requested_build_id:
        return JsonResponse(
            {'error': 'A device-local import cannot update an account build'},
            status=400,
        )

    now   = int(time.time())
    token = _sec.token_urlsafe(10)

    def _si(key, default=None, mn=None, mx=None):
        return safe_int(data.get(key, default), default, mn, mx)

    stats = {s: _si(s, 10, 1, 99) for s in _SL_BUILD_STAT_KEYS}

    # Validate spells: must be list of ints, max 20 entries
    _VALID_TAGS = {'pve', 'pvp', 'boss_rush', 'challenge', 'beginner'}
    spell_ids = _sl_spell_ids_for_save(data)

    tag_raw = str(data.get('playstyle_tag', 'pve'))
    validated_tag = tag_raw if tag_raw in _VALID_TAGS else 'pve'

    with get_db_session() as db:
        selected_class_id = _si('class_id')
        if selected_class_id:
            minimum_error = _sl_validate_build_starting_stats(
                db, game, selected_class_id, stats,
            )
            if minimum_error:
                return minimum_error

        enk_data = _build_enkindling_save_data(data, game, db=db)
        weapon_loadout_error = _validate_weapon_aow_loadout(
            data, game, enk_data, db
        )
        if weapon_loadout_error:
            return JsonResponse({'error': weapon_loadout_error}, status=400)

        # A loaded build is identified by its stable ID, not its editable name.
        # Name matching remains only as backwards compatibility for older
        # clients that do not send build_id.
        if requested_build_id:
            existing = db.execute(text(
                f"SELECT * FROM {table} "
                "WHERE id=:bid AND user_id=:uid FOR UPDATE"
            ), {'bid': requested_build_id, 'uid': uid}).mappings().first()
            if not existing:
                return JsonResponse({'error': 'Build not found'}, status=404)
            name_conflict = db.execute(text(
                f"SELECT id FROM {table} "
                "WHERE user_id=:uid AND name=:name AND id<>:bid LIMIT 1"
            ), {
                'uid': uid,
                'name': name,
                'bid': requested_build_id,
            }).fetchone()
            if name_conflict:
                return JsonResponse({
                    'error': 'Another build already uses that name',
                }, status=409)
        elif device_local_import:
            # A browser-only build is always a new private account build. It
            # must never overwrite a same-named build already owned by the
            # signed-in member.
            existing = None
        else:
            existing = db.execute(text(
                f"SELECT * FROM {table} "
                "WHERE user_id=:uid AND name=:name FOR UPDATE"
            ), {'uid': uid, 'name': name}).mappings().first()

        if existing:
            # Update existing build in place - same share_token preserved
            build_id = existing['id']
            existing_token = existing['share_token']
            old_name = existing['name']
            old_snapshot = _sl_build_snapshot_from_row(existing, game)
            saved_spell_ids = _sl_spell_ids_for_save(data, existing)
            _record_sl_build_snapshot(
                db, game, build_id, old_snapshot,
                int(existing.get('updated_at') or existing.get('created_at') or now),
                reason='imported',
            )
            # Validate ERR-only JSON fields
            curio_sel    = None
            rune_inv     = None
            fortune_name = None
            if game == 'err':
                raw_curio = data.get('curio_selections')
                raw_runes = data.get('rune_inventory')
                if isinstance(raw_curio, dict) and len(raw_curio) <= 50: curio_sel = _json.dumps(raw_curio)
                if isinstance(raw_runes, list): rune_inv = _json.dumps(_sanitize_rune_inventory(raw_runes))
                fortune_name = sanitize_text(str(data.get('fortune_name') or '')[:200]) or None
            minor_fortune_name = sanitize_text(str(data.get('minor_fortune_name') or '')[:200]) or None

            # ERR-only extra SET clauses
            err_set = (
                "curio_selections=:curio, rune_inventory=:runes, "
                "fortune_name=:fortune, minor_fortune_name=:mfortune, "
            ) if game == 'err' else ""
            db.execute(text(
                f"UPDATE {table} SET "
                "name=:name, description=:desc, class_id=:cls, "
                "vigor=:vigor, mind=:mind, endurance=:endurance, strength=:strength, "
                "dexterity=:dex, intelligence=:int, faith=:faith, arcane=:arc, "
                "total_level=:level, level_override_enabled=:level_override, "
                "rh1_weapon_id=:rh1, rh1_aow_name=:rh1aow, rh1_affinity=:rh1aff, "
                "rh2_weapon_id=:rh2, rh2_aow_name=:rh2aow, rh2_affinity=:rh2aff, "
                "rh3_weapon_id=:rh3, rh3_aow_name=:rh3aow, rh3_affinity=:rh3aff, "
                "lh1_weapon_id=:lh1, lh1_aow_name=:lh1aow, lh1_affinity=:lh1aff, "
                "lh2_weapon_id=:lh2, lh2_aow_name=:lh2aow, lh2_affinity=:lh2aff, "
                "lh3_weapon_id=:lh3, lh3_aow_name=:lh3aow, lh3_affinity=:lh3aff, "
                "weapon_upgrade_levels=:weapon_upgrades, "
                "helm_id=:helm, chest_id=:chest, gauntlet_id=:gaunt, leg_id=:leg, "
                "talisman_1_id=:t1, talisman_2_id=:t2, talisman_3_id=:t3, talisman_4_id=:t4, "
                "spells=:spells, playstyle_tag=:tag, is_public=:pub, "
                "spirit_ash_name=:ash, spirit_ash_upgrade=:ash_upg, "
                f"tear_1_name=:tear1, tear_2_name=:tear2, scadutree_level=:scadu, "
                f"{err_set}"
                f"{_ENKINDLE_SET_CLAUSE if game == 'err' else ''}"
                f"{',' if game == 'err' else ''} "
                "updated_at=:now "
                f"WHERE id=:bid AND user_id=:uid"
            ), {
                'name': name,
                'desc': sanitize_text(str(data.get('description', ''))[:1000]),
                'cls': _si('class_id'),
                'vigor': stats['vigor'], 'mind': stats['mind'], 'endurance': stats['endurance'],
                'strength': stats['strength'], 'dex': stats['dexterity'],
                'int': stats['intelligence'], 'faith': stats['faith'], 'arc': stats['arcane'],
                'level': _si('total_level', 1, 1, 200 if game == 'err' else 713),
                'level_override': 1 if data.get('level_override_enabled') in (
                    True, 1, '1', 'true', 'True'
                ) else 0,
                'rh1': _si('rh1_weapon_id'), 'rh1aow': sanitize_text(str(data.get('rh1_aow_name') or '')[:200]) or None, 'rh1aff': sanitize_text(str(data.get('rh1_affinity') or '')[:50]) or None,
                'rh2': _si('rh2_weapon_id'), 'rh2aow': sanitize_text(str(data.get('rh2_aow_name') or '')[:200]) or None, 'rh2aff': sanitize_text(str(data.get('rh2_affinity') or '')[:50]) or None,
                'rh3': _si('rh3_weapon_id'), 'rh3aow': sanitize_text(str(data.get('rh3_aow_name') or '')[:200]) or None, 'rh3aff': sanitize_text(str(data.get('rh3_affinity') or '')[:50]) or None,
                'lh1': _si('lh1_weapon_id'), 'lh1aow': sanitize_text(str(data.get('lh1_aow_name') or '')[:200]) or None, 'lh1aff': sanitize_text(str(data.get('lh1_affinity') or '')[:50]) or None,
                'lh2': _si('lh2_weapon_id'), 'lh2aow': sanitize_text(str(data.get('lh2_aow_name') or '')[:200]) or None, 'lh2aff': sanitize_text(str(data.get('lh2_affinity') or '')[:50]) or None,
                'lh3': _si('lh3_weapon_id'), 'lh3aow': sanitize_text(str(data.get('lh3_aow_name') or '')[:200]) or None, 'lh3aff': sanitize_text(str(data.get('lh3_affinity') or '')[:50]) or None,
                'weapon_upgrades': _json.dumps(
                    _sanitize_weapon_upgrade_levels(data)
                ),
                'helm': _si('helm_id'), 'chest': _si('chest_id'), 'gaunt': _si('gauntlet_id'),
                'leg': _si('leg_id'),
                't1': _si('talisman_1_id'), 't2': _si('talisman_2_id'),
                't3': _si('talisman_3_id'), 't4': _si('talisman_4_id'),
                'spells': _json.dumps(saved_spell_ids), 'tag': validated_tag,
                'pub': 1 if data.get('is_public', False) else 0,
                'ash':     sanitize_text(str(data.get('spirit_ash_name') or '')[:200]) or None,
                'ash_upg': safe_int(data.get('spirit_ash_upgrade'), 0, 0, 10),
                'tear1':   sanitize_text(str(data.get('tear_1_name') or '')[:200]) or None,
                'tear2':   sanitize_text(str(data.get('tear_2_name') or '')[:200]) or None,
                'scadu':   safe_int(data.get('scadutree_level'), 0, 0, 20),
                **({'curio': curio_sel, 'runes': rune_inv,
                     'fortune': fortune_name, 'mfortune': minor_fortune_name}
                    if game == 'err' else {}),
                **(enk_data if game == 'err' else {}),
                'now': now, 'bid': build_id, 'uid': uid,
            })
            renamed_runs = _rename_linked_active_runs(
                db, build_id, uid, game, old_name, name
            )
            visibility_synced_runs = _sync_linked_active_run_visibility(
                db, build_id, uid, game, data.get('is_public', False)
            )
            raw_collected_talismans = data.get('collected_talisman_ids')
            item_sync = _sync_linked_run_build_items(
                db,
                build_id,
                uid,
                game,
                name,
                data,
                raw_collected_talismans
                if isinstance(raw_collected_talismans, list) else None,
            )
            updated_row = db.execute(text(
                f"SELECT * FROM {table} WHERE id=:bid AND user_id=:uid"
            ), {'bid': build_id, 'uid': uid}).mappings().first()
            updated_snapshot = _sl_build_snapshot_from_row(updated_row, game)
            history_version, history_saved = _record_sl_build_snapshot(
                db,
                game,
                build_id,
                updated_snapshot,
                now,
                reason=(
                    'restore'
                    if safe_int(data.get('history_restore_version'), None, 1)
                    else 'save'
                ),
            )
            revision_segment_runs = (
                advance_active_run_build_segments(
                    db,
                    user_id=uid,
                    game_key=game,
                    build_id=build_id,
                    build_version=history_version,
                    payload_json=_canonical_sl_build_snapshot(updated_snapshot),
                    captured_at=now,
                )
                if history_saved else 0
            )
            _record_sl_build_legacy(db, updated_row, game)
            db.commit()
            token = existing_token
            logger.info(
                "sl_build_update uid=%s game=%s build_id=%s talisman_runs=%s",
                uid, game, build_id, item_sync['runs'],
            )
            return JsonResponse({
                'ok': True,
                'build_id': build_id,
                'share_token': token,
                'updated': True,
                'renamed': old_name != name,
                'renamed_runs': renamed_runs,
                'visibility_synced_runs': visibility_synced_runs,
                'item_sync': item_sync,
                'talisman_sync': item_sync,
                'history_version': history_version,
                'history_saved': history_saved,
                'active_run_revision_segments': revision_segment_runs,
            })

        # New build - cap at 50
        build_count = db.execute(text(
            f"SELECT COUNT(*) FROM {table} WHERE user_id = :uid"
        ), {'uid': uid}).scalar() or 0
        if build_count >= 50:
            return JsonResponse({'error': 'Build limit reached (50 max)'}, status=429)

        if device_local_import:
            original_name = name
            suffix = 1
            while db.execute(text(
                f"SELECT 1 FROM {table} WHERE user_id=:uid AND name=:name LIMIT 1"
            ), {'uid': uid, 'name': name}).fetchone():
                suffix += 1
                label = f" (device {suffix})"
                name = original_name[:max(1, 200 - len(label))] + label

        def _aow(key):
            return sanitize_text(str(data.get(key) or '')[:200]) or None

        # ERR-only JSON fields
        curio_sel    = None
        rune_inv     = None
        fortune_name = None
        if game == 'err':
            raw_curio = data.get('curio_selections')
            raw_runes = data.get('rune_inventory')
            if isinstance(raw_curio, dict) and len(raw_curio) <= 50: curio_sel = _json.dumps(raw_curio)
            if isinstance(raw_runes, list): rune_inv = _json.dumps(_sanitize_rune_inventory(raw_runes))
            fortune_name = sanitize_text(str(data.get('fortune_name') or '')[:200]) or None
            minor_fortune_name = sanitize_text(str(data.get('minor_fortune_name') or '')[:200]) or None

        _common = {
            'uid': uid, 'name': name,
            'desc': sanitize_text(str(data.get('description', ''))[:1000]),
            'cls': _si('class_id'),
            'vigor': stats['vigor'], 'mind': stats['mind'], 'endurance': stats['endurance'],
            'strength': stats['strength'], 'dex': stats['dexterity'],
            'int': stats['intelligence'], 'faith': stats['faith'], 'arc': stats['arcane'],
            'level': _si('total_level', 1, 1, 200 if game == 'err' else 713),
            'level_override': 1 if data.get('level_override_enabled') in (
                True, 1, '1', 'true', 'True'
            ) else 0,
            'rh1': _si('rh1_weapon_id'), 'rh1aow': _aow('rh1_aow_name'), 'rh1aff': _aow('rh1_affinity'),
            'rh2': _si('rh2_weapon_id'), 'rh2aow': _aow('rh2_aow_name'), 'rh2aff': _aow('rh2_affinity'),
            'rh3': _si('rh3_weapon_id'), 'rh3aow': _aow('rh3_aow_name'), 'rh3aff': _aow('rh3_affinity'),
            'lh1': _si('lh1_weapon_id'), 'lh1aow': _aow('lh1_aow_name'), 'lh1aff': _aow('lh1_affinity'),
            'lh2': _si('lh2_weapon_id'), 'lh2aow': _aow('lh2_aow_name'), 'lh2aff': _aow('lh2_affinity'),
            'lh3': _si('lh3_weapon_id'), 'lh3aow': _aow('lh3_aow_name'), 'lh3aff': _aow('lh3_affinity'),
            'weapon_upgrades': _json.dumps(
                _sanitize_weapon_upgrade_levels(data)
            ),
            'helm': _si('helm_id'), 'chest': _si('chest_id'),
            'gaunt': _si('gauntlet_id'), 'leg': _si('leg_id'),
            't1': _si('talisman_1_id'), 't2': _si('talisman_2_id'),
            't3': _si('talisman_3_id'), 't4': _si('talisman_4_id'),
            'spells': _json.dumps(spell_ids), 'tag': validated_tag,
            'pub': 0 if device_local_import else (1 if data.get('is_public', False) else 0),
            'token': token,
            'ash':     sanitize_text(str(data.get('spirit_ash_name') or '')[:200]) or None,
            'ash_upg': safe_int(data.get('spirit_ash_upgrade'), 0, 0, 10),
            'tear1':   sanitize_text(str(data.get('tear_1_name') or '')[:200]) or None,
            'tear2':   sanitize_text(str(data.get('tear_2_name') or '')[:200]) or None,
            'scadu':   safe_int(data.get('scadutree_level'), 0, 0, 20),
            'now': now,
        }

        if game == 'err':
            db.execute(text(f"""
                INSERT INTO sl_err_builds
                    (user_id, name, description, class_id,
                     vigor, mind, endurance, strength, dexterity, intelligence, faith, arcane,
                     total_level, level_override_enabled,
                     rh1_weapon_id, rh1_aow_name, rh1_affinity,
                     rh2_weapon_id, rh2_aow_name, rh2_affinity,
                     rh3_weapon_id, rh3_aow_name, rh3_affinity,
                     lh1_weapon_id, lh1_aow_name, lh1_affinity,
                     lh2_weapon_id, lh2_aow_name, lh2_affinity,
                     lh3_weapon_id, lh3_aow_name, lh3_affinity,
                     weapon_upgrade_levels,
                     helm_id, chest_id, gauntlet_id, leg_id,
                     talisman_1_id, talisman_2_id, talisman_3_id, talisman_4_id,
                     spells, playstyle_tag, is_public, share_token,
                     spirit_ash_name, spirit_ash_upgrade, tear_1_name, tear_2_name, scadutree_level,
                     curio_selections, rune_inventory, fortune_name, minor_fortune_name,
                     {_ENKINDLE_INSERT_COLS},
                     created_at, updated_at)
                VALUES
                    (:uid, :name, :desc, :cls,
                     :vigor, :mind, :endurance, :strength, :dex, :int, :faith, :arc,
                     :level, :level_override,
                     :rh1, :rh1aow, :rh1aff, :rh2, :rh2aow, :rh2aff, :rh3, :rh3aow, :rh3aff,
                     :lh1, :lh1aow, :lh1aff, :lh2, :lh2aow, :lh2aff, :lh3, :lh3aow, :lh3aff,
                     :weapon_upgrades,
                     :helm, :chest, :gaunt, :leg,
                     :t1, :t2, :t3, :t4,
                     :spells, :tag, :pub, :token,
                     :ash, :ash_upg, :tear1, :tear2, :scadu,
                     :curio, :runes, :fortune, :mfortune,
                     {_ENKINDLE_INSERT_VALS},
                     :now, :now)
            """), {**_common, 'curio': curio_sel, 'runes': rune_inv, 'fortune': fortune_name, 'mfortune': minor_fortune_name, **enk_data})
        else:
            db.execute(text("""
                INSERT INTO sl_er_builds
                    (user_id, name, description, class_id,
                     vigor, mind, endurance, strength, dexterity, intelligence, faith, arcane,
                     total_level, level_override_enabled,
                     rh1_weapon_id, rh1_aow_name, rh1_affinity,
                     rh2_weapon_id, rh2_aow_name, rh2_affinity,
                     rh3_weapon_id, rh3_aow_name, rh3_affinity,
                     lh1_weapon_id, lh1_aow_name, lh1_affinity,
                     lh2_weapon_id, lh2_aow_name, lh2_affinity,
                     lh3_weapon_id, lh3_aow_name, lh3_affinity,
                     weapon_upgrade_levels,
                     helm_id, chest_id, gauntlet_id, leg_id,
                     talisman_1_id, talisman_2_id, talisman_3_id, talisman_4_id,
                     spells, playstyle_tag, is_public, share_token,
                     spirit_ash_name, spirit_ash_upgrade, tear_1_name, tear_2_name, scadutree_level,
                     created_at, updated_at)
                VALUES
                    (:uid, :name, :desc, :cls,
                     :vigor, :mind, :endurance, :strength, :dex, :int, :faith, :arc,
                     :level, :level_override,
                     :rh1, :rh1aow, :rh1aff, :rh2, :rh2aow, :rh2aff, :rh3, :rh3aow, :rh3aff,
                     :lh1, :lh1aow, :lh1aff, :lh2, :lh2aow, :lh2aff, :lh3, :lh3aow, :lh3aff,
                     :weapon_upgrades,
                     :helm, :chest, :gaunt, :leg,
                     :t1, :t2, :t3, :t4,
                     :spells, :tag, :pub, :token,
                     :ash, :ash_upg, :tear1, :tear2, :scadu,
                     :now, :now)
            """), _common)

        build_id = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()
        created_row = db.execute(text(
            f"SELECT * FROM {table} WHERE id=:bid AND user_id=:uid"
        ), {'bid': build_id, 'uid': uid}).mappings().first()
        history_version, _ = _record_sl_build_snapshot(
            db,
            game,
            build_id,
            _sl_build_snapshot_from_row(created_row, game),
            now,
            reason='created',
        )
        _record_sl_build_legacy(db, created_row, game)
        db.commit()

    logger.info("sl_build_save uid=%s game=%s build_id=%s public=%s", uid, game, build_id, data.get('is_public', False))
    return JsonResponse({
        'ok': True,
        'build_id': build_id,
        'share_token': token,
        'history_version': history_version,
        'history_saved': True,
    })


@web_verified_required
@ratelimit(key='user', rate='120/h', block=True)
@require_http_methods(['GET'])
def api_sl_build_history(request, build_id):
    """List or retrieve immutable history for an owned ER/ERR build."""
    game = request.GET.get('game', 'elden_ring')[:32]
    tables = {'elden_ring': 'sl_er_builds', 'err': 'sl_err_builds'}
    table = tables.get(game)
    build_id = safe_int(build_id, 0, 1)
    if not table or not build_id:
        return JsonResponse({'error': 'Invalid build history request'}, status=400)

    requested_version = safe_int(request.GET.get('version'), None, 1)
    now = int(time.time())
    with get_db_session() as db:
        build = db.execute(text(
            f"SELECT * FROM {table} WHERE id=:build_id AND user_id=:uid"
        ), {
            'build_id': build_id,
            'uid': request.web_user.id,
        }).mappings().first()
        if not build:
            return JsonResponse({'error': 'Build not found'}, status=404)

        pruned = _prune_sl_build_history(db, game, build_id, now)
        if pruned:
            db.commit()
        rows = db.execute(text(f"""
            SELECT version_number, payload_json, changes_json,
                   change_reason, created_at
            FROM {SL_BUILD_HISTORY_TABLE}
            WHERE game_key=:game AND build_id=:build_id
            ORDER BY version_number DESC
        """), {'game': game, 'build_id': build_id}).mappings().all()

        # Builds that predate this feature still get a useful Current entry.
        if not rows:
            snapshot = _sl_build_snapshot_from_row(build, game)
            rows = [{
                'version_number': 1,
                'payload_json': json.dumps(
                    snapshot, ensure_ascii=False, sort_keys=True,
                    separators=(',', ':'),
                ),
                'changes_json': '[]',
                'change_reason': 'imported',
                'created_at': int(
                    build.get('updated_at') or build.get('created_at') or now
                ),
            }]

        usage_by_version = _sl_build_version_usage(
            db, request.web_user.id, game, build_id,
        )

    entries = _present_sl_build_history(rows, now)
    snapshots = []
    for row in rows:
        try:
            snapshots.append(json.loads(row['payload_json']))
        except (TypeError, ValueError, json.JSONDecodeError):
            snapshots.append({})
    with get_db_session() as db:
        summaries = _sl_build_snapshot_summaries(db, snapshots)
    for entry, summary in zip(entries, summaries):
        entry['summary'] = summary
        usage = usage_by_version.get(entry['version'], {})
        entry['play_seconds'] = int(usage.get('play_seconds') or 0)
        entry['has_play_time'] = entry['play_seconds'] > 0
        entry['has_recorded_activity'] = bool(usage.get('has_activity'))
        entry['can_delete'] = bool(
            entry['status'] != 'current'
            and not entry['has_recorded_activity']
        )
    response = {
        'ok': True,
        'build_id': build_id,
        'game': game,
        'visibility': 'owner',
        'can_restore': True,
        'retention': {
            'archive_months': 6,
            'protected_archived_versions': 3,
        },
        'versions': entries,
    }
    if requested_version:
        selected = next(
            (
                row for row in rows
                if int(row['version_number']) == requested_version
            ),
            None,
        )
        if not selected:
            return JsonResponse({'error': 'Build version not found'}, status=404)
        try:
            response['snapshot'] = json.loads(selected['payload_json'])
        except (TypeError, ValueError, json.JSONDecodeError):
            return JsonResponse({'error': 'Stored build version is invalid'}, status=500)
        response['selected_version'] = requested_version
    return JsonResponse(response)


def _sl_build_version_usage(db, user_id, game, build_id):
    """Return exact play/evidence totals for each recorded build version."""
    rows = db.execute(text("""
        SELECT seg.build_version,
               COUNT(seg.id) AS segment_count,
               COALESCE(SUM(GREATEST(
                   COALESCE(
                       seg.listener_seconds_end,
                       session.lifetime_playtime_sec,
                       seg.listener_seconds_start
                   ) - seg.listener_seconds_start,
                   0
               )), 0) AS play_seconds,
               COALESCE(SUM(GREATEST(
                   COALESCE(
                       seg.death_count_end,
                       session.death_count,
                       seg.death_count_start
                   ) - seg.death_count_start,
                   0
               )), 0) AS deaths,
               COALESCE(SUM(GREATEST(
                   COALESCE(
                       seg.bosses_defeated_end,
                       boss_totals.bosses_defeated,
                       seg.bosses_defeated_start
                   ) - seg.bosses_defeated_start,
                   0
               )), 0) AS bosses_defeated
        FROM sl_run_build_segments seg
        JOIN sl_collection_sessions session ON session.id=seg.session_id
        LEFT JOIN (
            SELECT session_id, COUNT(*) AS bosses_defeated
            FROM sl_session_bosses
            WHERE is_defeated=1
            GROUP BY session_id
        ) boss_totals ON boss_totals.session_id=session.id
        WHERE session.user_id=:user_id
          AND seg.game_key=:game
          AND seg.build_id=:build_id
          AND seg.build_version IS NOT NULL
        GROUP BY seg.build_version
    """), {
        'user_id': user_id,
        'game': game,
        'build_id': build_id,
    }).mappings().all()
    usage = {}
    for row in rows:
        version = int(row['build_version'])
        play_seconds = int(row.get('play_seconds') or 0)
        deaths = int(row.get('deaths') or 0)
        bosses = int(row.get('bosses_defeated') or 0)
        usage[version] = {
            'segment_count': int(row.get('segment_count') or 0),
            'play_seconds': play_seconds,
            'deaths': deaths,
            'bosses_defeated': bosses,
            'has_activity': bool(play_seconds or deaths or bosses),
        }
    return usage


@web_verified_required
@ratelimit(key='user', rate='60/h', block=True)
@require_http_methods(['DELETE'])
def api_sl_build_history_delete(request, build_id, version):
    """Delete one owner-only revision only when it has no recorded activity."""
    game = request.GET.get('game', 'elden_ring')[:32]
    tables = {'elden_ring': 'sl_er_builds', 'err': 'sl_err_builds'}
    table = tables.get(game)
    build_id = safe_int(build_id, 0, 1)
    version = safe_int(version, 0, 1)
    if not table or not build_id or not version:
        return JsonResponse({'error': 'Invalid build revision'}, status=400)

    with get_db_session() as db:
        build = db.execute(text(
            f"SELECT id FROM {table} WHERE id=:build_id AND user_id=:uid"
        ), {
            'build_id': build_id,
            'uid': request.web_user.id,
        }).first()
        if not build:
            return JsonResponse({'error': 'Build not found'}, status=404)

        versions = [
            int(row[0]) for row in db.execute(text(f"""
                SELECT version_number FROM {SL_BUILD_HISTORY_TABLE}
                WHERE game_key=:game AND build_id=:build_id
                ORDER BY version_number DESC
            """), {'game': game, 'build_id': build_id}).fetchall()
        ]
        if version not in versions:
            return JsonResponse({'error': 'Build revision not found'}, status=404)
        if version == max(versions):
            return JsonResponse({
                'error': (
                    'The current revision represents the build as it is now. '
                    'It can be replaced by the next saved change.'
                ),
            }, status=409)

        usage = _sl_build_version_usage(
            db, request.web_user.id, game, build_id,
        ).get(version, {})
        if usage.get('has_activity'):
            return JsonResponse({
                'error': 'This revision has recorded play and cannot be deleted.',
            }, status=409)

        db.execute(text(f"""
            DELETE FROM {SL_BUILD_HISTORY_TABLE}
            WHERE game_key=:game AND build_id=:build_id
              AND version_number=:version
        """), {
            'game': game, 'build_id': build_id, 'version': version,
        })
        db.execute(text("""
            DELETE FROM sl_run_build_segments
            WHERE game_key=:game AND build_id=:build_id
              AND build_version=:version
        """), {
            'game': game, 'build_id': build_id, 'version': version,
        })
        db.execute(text("""
            UPDATE sl_run_build_snapshots SET build_version=NULL
            WHERE game_key=:game AND build_id=:build_id
              AND build_version=:version
        """), {
            'game': game, 'build_id': build_id, 'version': version,
        })
        db.commit()
    return JsonResponse({'ok': True, 'deleted_version': version})


def _sl_build_intelligence_performance(trends, build_id, left_version, right_version):
    """Return usage and telemetry for two exact immutable build revisions."""
    performance = (trends or {}).get('build_version_performance') or {}
    wanted_keys = {f'version:{left_version}', f'version:{right_version}'}
    versions = [
        version for version in performance.get('versions') or []
        if int(version.get('build_id') or 0) == int(build_id)
        and version.get('version_key') in wanted_keys
    ]
    transitions = [
        transition for transition in performance.get('transitions') or []
        if int(transition.get('build_id') or 0) == int(build_id)
        and transition.get('from_version_key') == f'version:{left_version}'
        and transition.get('to_version_key') == f'version:{right_version}'
    ]

    by_key = {version.get('version_key'): version for version in versions}

    def usage(version_number):
        version = by_key.get(f'version:{version_number}') or {}
        return {
            'version': version_number,
            'has_recorded_activity': bool(
                version.get('has_recorded_activity')
                or version.get('tracked_play_seconds')
                or version.get('total_deaths')
                or version.get('bosses_defeated')
            ),
            'last_used_at': version.get('last_used_at'),
            'tracked_play_seconds': int(
                version.get('tracked_play_seconds') or 0
            ),
            'deaths': int(version.get('total_deaths') or 0),
            'bosses_defeated': int(version.get('bosses_defeated') or 0),
            'segment_count': int(version.get('segment_count') or 0),
            'run_count': int(version.get('run_count') or 0),
        }

    left_usage = usage(left_version)
    right_usage = usage(right_version)
    both_used = (
        left_usage['has_recorded_activity']
        and right_usage['has_recorded_activity']
    )
    metric_changes = []
    votes = []
    left_record = by_key.get(f'version:{left_version}') or {}
    right_record = by_key.get(f'version:{right_version}') or {}
    if both_used:
        for metric, label, lower_is_better, unit in (
            (
                'average_deaths_per_tracked_hour',
                'Deaths per tracked hour', True, 'rate',
            ),
            (
                'average_deaths_per_clear',
                'Deaths per boss clear', True, 'rate',
            ),
            (
                'average_bosses_per_tracked_hour',
                'Boss clears per tracked hour', False, 'rate',
            ),
        ):
            before = left_record.get(metric)
            after = right_record.get(metric)
            if before is None or after is None:
                continue
            change = round(float(after) - float(before), 2)
            favorable = change < 0 if lower_is_better else change > 0
            direction = (
                'same' if change == 0 else 'better' if favorable else 'worse'
            )
            if direction != 'same':
                votes.append(direction)
            metric_changes.append({
                'metric': metric,
                'label': label,
                'before': before,
                'after': after,
                'change': change,
                'direction': direction,
                'unit': unit,
            })

    better = votes.count('better')
    worse = votes.count('worse')
    transition_directions = [
        transition.get('direction') for transition in transitions
        if transition.get('direction') in {'better', 'worse', 'mixed'}
    ]
    if metric_changes and better > worse:
        status = 'better'
        title = 'The newer revision is trending better so far'
    elif metric_changes and worse > better:
        status = 'worse'
        title = 'The newer revision is struggling so far'
    elif metric_changes:
        status = 'mixed'
        title = 'The revision changed the shape of the run'
    elif transition_directions and all(
        direction == 'better' for direction in transition_directions
    ):
        status = 'better'
        title = 'The newer revision is trending better so far'
    elif transition_directions and all(
        direction == 'worse' for direction in transition_directions
    ):
        status = 'worse'
        title = 'The newer revision is struggling so far'
    elif transition_directions:
        status = 'mixed'
        title = 'The revision changed the shape of the run'
    elif both_used:
        status = 'insufficient'
        title = 'Both revisions were used, but the comparison is still thin'
    elif right_usage['has_recorded_activity']:
        status = 'insufficient'
        title = (
            f'Version {right_version} has play data; '
            f'Version {left_version} was not played'
        )
    elif left_usage['has_recorded_activity']:
        status = 'insufficient'
        title = f'Version {right_version} has not been played yet'
    else:
        status = 'insufficient'
        title = 'Neither selected revision has recorded play yet'

    if both_used and metric_changes:
        body = (
            'QuestLog attributed activity to each revision from the moment it '
            'was saved until the next revision replaced it. Route, boss '
            'difficulty, and time played still matter; this does not prove the '
            'build caused the result.'
        )
    elif both_used:
        body = (
            'Both revisions have recorded activity, but QuestLog does not yet '
            'have the same normalized rate on both sides. More tracked time or '
            'a boss clear will make the comparison useful.'
        )
    elif right_usage['has_recorded_activity']:
        body = (
            f'Version {left_version} was replaced before tracked time, deaths, '
            f'or boss clears were recorded under it. Version {right_version} '
            'has real activity and is shown below, but there is no fair '
            'before-and-after comparison yet.'
        )
    elif left_usage['has_recorded_activity']:
        body = (
            f'QuestLog recorded activity under Version {left_version}. Play '
            f'the linked run after saving Version {right_version} to create '
            'the other side of the comparison.'
        )
    else:
        body = (
            'Saving creates the revision boundary. QuestLog marks it as used '
            'only after the linked run records tracked time, a death, or a '
            'boss clear under that revision.'
        )
    return {
        'status': status,
        'title': title,
        'body': body,
        'versions': versions,
        'usage': {'left': left_usage, 'right': right_usage},
        'metric_changes': metric_changes,
        'transitions': transitions,
        'has_head_to_head_evidence': bool(
            (both_used and metric_changes) or transition_directions
        ),
        'has_direct_revision_transition': bool(transitions),
    }


@web_verified_required
@ratelimit(key='user', rate='120/h', block=True)
@require_http_methods(['GET'])
def api_sl_build_intelligence(request, build_id):
    """Compare two owned ER/ERR revisions and attach exact in-run evidence."""
    game = request.GET.get('game', 'elden_ring')[:32]
    tables = {'elden_ring': 'sl_er_builds', 'err': 'sl_err_builds'}
    table = tables.get(game)
    build_id = safe_int(build_id, 0, 1)
    if not table or not build_id:
        return JsonResponse({'error': 'Invalid build comparison request'}, status=400)

    with get_db_session() as db:
        build = db.execute(text(
            f"SELECT * FROM {table} WHERE id=:build_id AND user_id=:uid"
        ), {
            'build_id': build_id,
            'uid': request.web_user.id,
        }).mappings().first()
        if not build:
            return JsonResponse({'error': 'Build not found'}, status=404)

        rows = db.execute(text(f"""
            SELECT version_number, payload_json, change_reason, created_at
            FROM {SL_BUILD_HISTORY_TABLE}
            WHERE game_key=:game AND build_id=:build_id
            ORDER BY version_number ASC
        """), {'game': game, 'build_id': build_id}).mappings().all()
        if not rows:
            snapshot = _sl_build_snapshot_from_row(build, game)
            rows = [{
                'version_number': 1,
                'payload_json': json.dumps(snapshot),
                'change_reason': 'imported',
                'created_at': int(build.get('updated_at') or build.get('created_at') or time.time()),
            }]

        valid_rows = []
        snapshots = []
        for row in rows:
            try:
                snapshot = json.loads(row['payload_json'])
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            valid_rows.append(row)
            snapshots.append(snapshot)
        if not valid_rows:
            return JsonResponse({'error': 'Stored build history is invalid'}, status=500)

        summaries = _sl_build_snapshot_summaries(db, snapshots)
        usage_by_version = _sl_build_version_usage(
            db, request.web_user.id, game, build_id,
        )
        available = [{
            'version': int(row['version_number']),
            'created_at': int(row['created_at'] or 0),
            'reason': row.get('change_reason') or 'save',
            'summary': summary,
            'play_seconds': int(
                usage_by_version.get(
                    int(row['version_number']), {}
                ).get('play_seconds') or 0
            ),
        } for row, summary in zip(valid_rows, summaries)
          if int(
              usage_by_version.get(
                  int(row['version_number']), {}
              ).get('play_seconds') or 0
          ) > 0]

        by_version = {
            int(row['version_number']): (row, snapshot, summary)
            for row, snapshot, summary in zip(valid_rows, snapshots, summaries)
            if int(
                usage_by_version.get(
                    int(row['version_number']), {}
                ).get('play_seconds') or 0
            ) > 0
        }
        version_numbers = sorted(by_version)
        if not version_numbers:
            return JsonResponse({
                'ok': True,
                'schema_version': 'soulslike.build-comparison.v1',
                'game': game,
                'build_id': build_id,
                'available_versions': [],
                'comparison_ready': False,
                'left': None,
                'right': None,
                'changes': [],
                'stat_deltas': [],
                'performance': {
                    'status': 'insufficient',
                    'title': 'No played revisions yet',
                    'body': (
                        'Play this journey and QuestLog will add that build '
                        'version here.'
                    ),
                    'versions': [],
                    'transitions': [],
                    'has_head_to_head_evidence': False,
                },
            })
        default_left = version_numbers[-2] if len(version_numbers) > 1 else version_numbers[0]
        default_right = version_numbers[-1]
        left_version = safe_int(request.GET.get('left'), default_left, 1)
        right_version = safe_int(request.GET.get('right'), default_right, 1)
        if left_version not in by_version or right_version not in by_version:
            return JsonResponse({'error': 'Build version not found'}, status=404)
        if left_version == right_version and len(version_numbers) > 1:
            return JsonResponse({'error': 'Choose two different build versions'}, status=400)
        if left_version > right_version:
            left_version, right_version = right_version, left_version

        left_row, left_snapshot, left_summary = by_version[left_version]
        right_row, right_snapshot, right_summary = by_version[right_version]
        changes = (
            _compare_sl_build_snapshots(db, game, left_snapshot, right_snapshot)
            if left_version != right_version else []
        )
        stat_deltas = []
        for stat in ('vigor', 'mind', 'endurance', 'strength', 'dexterity',
                     'intelligence', 'faith', 'arcane'):
            before = safe_int(left_snapshot.get(stat), 0)
            after = safe_int(right_snapshot.get(stat), 0)
            stat_deltas.append({
                'stat': stat,
                'label': stat.title(),
                'before': before,
                'after': after,
                'change': after - before,
            })

        trends = owned_run_trends(
            db,
            request.web_user.id,
            game_mode='err' if game == 'err' else 'vanilla',
            window=20,
        )
        performance = (
            _sl_build_intelligence_performance(
                trends, build_id, left_version, right_version,
            )
            if left_version != right_version else {
                'status': 'insufficient',
                'title': 'Save another revision to start comparing',
                'body': 'Your next meaningful build change will become Version 2.',
                'versions': [],
                'transitions': [],
                'has_head_to_head_evidence': False,
            }
        )

    return JsonResponse({
        'ok': True,
        'schema_version': 'soulslike.build-comparison.v1',
        'game': game,
        'build_id': build_id,
        'available_versions': available,
        'comparison_ready': len(available) > 1,
        'left': {
            'version': left_version,
            'created_at': int(left_row['created_at'] or 0),
            'summary': left_summary,
        },
        'right': {
            'version': right_version,
            'created_at': int(right_row['created_at'] or 0),
            'summary': right_summary,
        },
        'changes': changes,
        'stat_deltas': stat_deltas,
        'performance': performance,
        'definitions': {
            'revision': 'A saved version of this build, not a separate run.',
            'performance': (
                'Activity recorded on each side of this revision boundary '
                'inside the same run. It is evidence, not proof of cause.'
            ),
        },
    })


@ratelimit(key='ip', rate='120/h', block=True)
@require_http_methods(['GET'])
def api_sl_public_build_history(request, share_token):
    """Expose Current and the previous public version of a shared build."""
    share_token = _sl_public_share_token(share_token)
    if not share_token:
        return JsonResponse({'error': 'Invalid build token'}, status=400)
    game = request.GET.get('game', 'elden_ring')[:32]
    tables = {'elden_ring': 'sl_er_builds', 'err': 'sl_err_builds'}
    table = tables.get(game)
    if not table:
        return JsonResponse({'error': 'Unsupported game'}, status=400)

    now = int(time.time())
    with get_db_session() as db:
        build = db.execute(text(
            f"SELECT * FROM {table} "
            "WHERE share_token=:token AND is_public=1 LIMIT 1"
        ), {'token': share_token}).mappings().first()
        if not build:
            return JsonResponse(
                {'error': 'Build not found or private'}, status=404,
            )

        rows = db.execute(text(f"""
            SELECT version_number, payload_json, changes_json,
                   change_reason, created_at
            FROM {SL_BUILD_HISTORY_TABLE}
            WHERE game_key=:game AND build_id=:build_id
            ORDER BY version_number DESC
        """), {'game': game, 'build_id': build['id']}).mappings().all()
        if not rows:
            snapshot = _sl_build_snapshot_from_row(build, game)
            rows = [{
                'version_number': 1,
                'payload_json': json.dumps(
                    snapshot, ensure_ascii=False, sort_keys=True,
                    separators=(',', ':'),
                ),
                'changes_json': '[]',
                'change_reason': 'imported',
                'created_at': int(
                    build.get('updated_at') or build.get('created_at') or now
                ),
            }]

        public_rows = []
        public_snapshots = []
        for row in rows:
            try:
                snapshot = json.loads(row['payload_json'])
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            # Historical snapshots saved while the build was private are never
            # exposed after the owner later makes the current build public.
            if not snapshot.get('is_public'):
                continue
            public_rows.append(row)
            public_snapshots.append(snapshot)
            if len(public_rows) == 2:
                break

        if not public_rows:
            current_snapshot = _sl_build_snapshot_from_row(build, game)
            public_rows = [{
                'version_number': 1,
                'payload_json': json.dumps(current_snapshot),
                'changes_json': '[]',
                'change_reason': 'imported',
                'created_at': int(build.get('updated_at') or now),
            }]
            public_snapshots = [current_snapshot]

        entries = _present_sl_build_history(public_rows, now)
        summaries = _sl_build_snapshot_summaries(db, public_snapshots)
        for entry, summary in zip(entries, summaries):
            entry['summary'] = summary
            entry['changes'] = []
        if len(entries) == 2:
            entries[0]['changes'] = _compare_sl_build_snapshots(
                db, game, public_snapshots[1], public_snapshots[0],
            )

    return JsonResponse({
        'ok': True,
        'build_id': build['id'],
        'game': game,
        'visibility': 'public',
        'can_restore': False,
        'versions': entries,
    })


@web_verified_required
@require_http_methods(['DELETE'])
def api_sl_build_delete(request, build_id):
    """DELETE /api/soulslike/builds/<id>/delete/ - delete own build.
    Also archives any active runs linked to this build - a run without its build is an orphan.
    """
    game = request.GET.get('game', 'elden_ring')[:32]
    _GAME_TABLES = {'elden_ring': 'sl_er_builds', 'err': 'sl_err_builds'}
    if game not in _GAME_TABLES:
        return JsonResponse({'error': 'Unsupported game'}, status=400)
    table = _GAME_TABLES[game]
    uid = request.web_user.id
    bid = int(build_id) if str(build_id).isdigit() else 0
    if not bid:
        return JsonResponse({'error': 'Invalid build id'}, status=400)
    now = int(time.time())
    with get_db_session() as db:
        build = db.execute(text(
            f"SELECT name FROM {table} WHERE id=:bid AND user_id=:uid"
        ), {'bid': bid, 'uid': uid}).fetchone()
        if not build:
            return JsonResponse({'error': 'Build not found'}, status=404)
        build_name = build[0]
        result = db.execute(text(
            f"DELETE FROM {table} WHERE id = :bid AND user_id = :uid"
        ), {'bid': bid, 'uid': uid})
        if result.rowcount:
            db.execute(text(
                f"DELETE FROM {SL_BUILD_HISTORY_TABLE} "
                "WHERE game_key=:game AND build_id=:bid"
            ), {'game': game, 'bid': bid})
            db.execute(text(
                "DELETE FROM sl_build_votes WHERE game=:game AND build_id=:bid"
            ), {'game': game, 'bid': bid})
            db.execute(text(
                "DELETE FROM sl_build_comments WHERE game=:game AND build_id=:bid"
            ), {'game': game, 'bid': bid})
            # End any active runs that were linked to this build
            db.execute(text("""
                UPDATE sl_collection_sessions
                SET ended_at=:now, is_archived=1
                WHERE user_id=:uid AND ended_at IS NULL AND game_mode=:mode
                  AND (build_id=:bid OR (build_id IS NULL AND build_name=:name))
            """), {
                'bid': bid,
                'uid': uid,
                'now': now,
                'mode': 'err' if game == 'err' else 'vanilla',
                'name': build_name,
            })
            from .legacy_history import archive_legacy_history_source
            archive_legacy_history_source(
                db,
                user_id=uid,
                source_type='soulslike_build',
                source_id=f'{game}:{bid}',
            )
        db.commit()
    if result.rowcount:
        logger.info("sl_build_delete uid=%s build_id=%s game=%s", uid, bid, game)
        return JsonResponse({'ok': True})
    return JsonResponse({'error': 'Build not found'}, status=404)


@csrf_exempt
@require_http_methods(['POST'])
def api_sl_build_delete_desktop(request, build_id):
    """
    POST /api/soulslike/desktop/builds/<id>/delete/?game=elden_ring
    Header: X-Listener-Key: ql_xxx
    Desktop app build delete - API key auth, POST method (some HTTP clients struggle with DELETE).
    Also archives any active runs linked to this build.
    """
    gate = _check_app_version(request)
    if gate: return gate
    user = _resolve_api_key_user(request)
    if not user:
        return JsonResponse({'error': 'Invalid or missing API key'}, status=401)
    uid, _ = user

    game = request.GET.get('game', 'elden_ring')[:32]
    if game not in {'elden_ring', 'err'}:
        return JsonResponse({'error': 'Unsupported game'}, status=400)
    bid = int(build_id) if str(build_id).isdigit() else 0
    if not bid:
        return JsonResponse({'error': 'Invalid build id'}, status=400)

    now = int(time.time())
    with get_db_session() as db:
        table = 'sl_err_builds' if game == 'err' else 'sl_er_builds'
        build = db.execute(text(
            f"SELECT name FROM {table} WHERE id=:bid AND user_id=:uid"
        ), {'bid': bid, 'uid': uid}).fetchone()
        if not build:
            return JsonResponse({'error': 'Build not found'}, status=404)
        build_name = build[0]
        if game == 'err':
            result = db.execute(text(
                "DELETE FROM sl_err_builds WHERE id=:bid AND user_id=:uid"
            ), {'bid': bid, 'uid': uid})
        else:
            result = db.execute(text(
                "DELETE FROM sl_er_builds WHERE id=:bid AND user_id=:uid"
            ), {'bid': bid, 'uid': uid})
        if result.rowcount:
            db.execute(text(
                f"DELETE FROM {SL_BUILD_HISTORY_TABLE} "
                "WHERE game_key=:game AND build_id=:bid"
            ), {'game': game, 'bid': bid})
            db.execute(text(
                "DELETE FROM sl_build_votes WHERE game=:game AND build_id=:bid"
            ), {'game': game, 'bid': bid})
            db.execute(text(
                "DELETE FROM sl_build_comments WHERE game=:game AND build_id=:bid"
            ), {'game': game, 'bid': bid})
            db.execute(text("""
                UPDATE sl_collection_sessions
                SET ended_at=:now, is_archived=1
                WHERE user_id=:uid AND ended_at IS NULL AND game_mode=:mode
                  AND (build_id=:bid OR (build_id IS NULL AND build_name=:name))
            """), {
                'bid': bid,
                'uid': uid,
                'now': now,
                'mode': 'err' if game == 'err' else 'vanilla',
                'name': build_name,
            })
            from .legacy_history import archive_legacy_history_source
            archive_legacy_history_source(
                db,
                user_id=uid,
                source_type='soulslike_build',
                source_id=f'{game}:{bid}',
            )
        db.commit()

    if result.rowcount:
        logger.info("sl_build_delete_desktop uid=%s build_id=%s game=%s", uid, bid, game)
        return JsonResponse({'ok': True})
    return JsonResponse({'error': 'Build not found'}, status=404)


@require_http_methods(['GET'])
def api_sl_build_detail_desktop(request, build_ref):
    """
    GET /api/soulslike/desktop/builds/<id-or-share-token>/?game=elden_ring
    Header: X-Listener-Key: ql_xxx
    Desktop app build detail - same response shape as api_sl_build_detail, with
    API-key ownership enforced. Accept both identifiers because released clients
    have used both the numeric id and share token returned by the desktop list.
    """
    gate = _check_app_version(request)
    if gate: return gate
    user = _resolve_api_key_user(request)
    if not user:
        return JsonResponse({'error': 'Invalid or missing API key'}, status=401)
    uid, _ = user

    game  = request.GET.get('game', 'elden_ring')[:32]
    build_ref = str(build_ref)[:100]
    is_numeric_id = build_ref.isdigit()
    lookup_clause = "b.id = :build_ref" if is_numeric_id else "b.share_token = :build_ref"
    lookup_value = int(build_ref) if is_numeric_id else build_ref
    _GAME_TABLES = {'elden_ring': 'sl_er_builds', 'err': 'sl_err_builds'}
    table = _GAME_TABLES.get(game, 'sl_er_builds')

    with get_db_session() as db:
        row = db.execute(text(
            f"SELECT b.id, b.name, b.description, b.class_id, "
            f"b.vigor, b.mind, b.endurance, b.strength, b.dexterity, b.intelligence, b.faith, b.arcane, "
            f"b.total_level, b.level_override_enabled, "
            f"b.rh1_weapon_id, b.rh1_aow_name, b.rh1_affinity, b.rh2_weapon_id, b.rh2_aow_name, b.rh2_affinity, b.rh3_weapon_id, b.rh3_aow_name, b.rh3_affinity, "
            f"b.lh1_weapon_id, b.lh1_aow_name, b.lh1_affinity, b.lh2_weapon_id, b.lh2_aow_name, b.lh2_affinity, b.lh3_weapon_id, b.lh3_aow_name, b.lh3_affinity, "
            f"b.helm_id, b.chest_id, b.gauntlet_id, b.leg_id, "
            f"b.talisman_1_id, b.talisman_2_id, b.talisman_3_id, b.talisman_4_id, "
            f"b.spells, b.playstyle_tag, b.is_public, b.upvotes, b.share_token, b.created_at, "
            f"u.username, u.avatar_url, "
            f"b.spirit_ash_name, b.spirit_ash_upgrade, b.tear_1_name, b.tear_2_name, b.scadutree_level, "
            f"b.weapon_upgrade_levels, "
            f"{'b.curio_selections, b.rune_inventory' if table == 'sl_err_builds' else 'NULL as curio_selections, NULL as rune_inventory'}, "
            f"{'b.fortune_name, b.minor_fortune_name' if table == 'sl_err_builds' else 'NULL as fortune_name, NULL as minor_fortune_name'}, "
            f"b.user_id AS owner_user_id, "
            f"{_enkindle_select_cols(table)} "
            f"FROM {table} b JOIN web_users u ON u.id = b.user_id "
            f"WHERE {lookup_clause} AND b.user_id = :uid"
        ), {'build_ref': lookup_value, 'uid': uid}).mappings().fetchone()

        if not row:
            return JsonResponse({'error': 'Build not found'}, status=404)

        def _weapon_id_name(wid):
            if not wid: return None
            r = db.execute(text("SELECT id, name, weapon_type FROM sl_weapons WHERE id=:id"), {'id': wid}).fetchone()
            return {'id': r[0], 'name': r[1], 'type': r[2]} if r else None

        def _armor_id_name(aid):
            if not aid: return None
            r = db.execute(text("SELECT id, name, armor_type, weight, poise FROM sl_armor WHERE id=:id"), {'id': aid}).fetchone()
            if not r:
                return None
            current = _current_err_armor(r[1]) if game == 'err' else None
            return {
                'id': r[0], 'name': r[1], 'type': r[2],
                'weight': float((current or {}).get('weight', r[3]) or 0),
                'poise': float((current or {}).get('poise', r[4]) or 0),
            }

        def _talisman_id_name(tid):
            if not tid: return None
            r = db.execute(text("SELECT id, name, effect, weight FROM sl_talismans WHERE id=:id"), {'id': tid}).fetchone()
            return {'id': r[0], 'name': r[1], 'effect': r[2] or '', 'weight': float(r[3] or 0)} if r else None

        spell_ids = json.loads(row.get('spells') or '[]')
        spell_details = []
        for sid in spell_ids:
            if sid >= 10000:
                real_id = sid - 10000
                r = db.execute(text("SELECT id, name, spell_type, fp_cost, slots_used FROM sl_err_spells WHERE id=:id"), {'id': real_id}).fetchone()
                if r:
                    spell_details.append({'id': sid, 'name': r[1], 'type': r[2], 'fp_cost': r[3] or 0, 'slots': r[4] or 1})
            else:
                r = db.execute(text("SELECT id, name, spell_type, fp_cost, slots_required FROM sl_spells WHERE id=:id"), {'id': sid}).fetchone()
                if r:
                    spell_details.append({'id': r[0], 'name': r[1], 'type': r[2], 'fp_cost': r[3] or 0, 'slots': r[4] or 1})

        upgrade_levels = _safe_json_loads(
            row.get('weapon_upgrade_levels'), {}
        )
        return JsonResponse({
            'id': row['id'], 'name': row['name'], 'description': row['description'] or '',
            'author': row['username'], 'author_username': row['username'], 'author_avatar': row['avatar_url'] or '',
            'level': row['total_level'],
            'level_override_enabled': bool(row.get('level_override_enabled')),
            'tag': row['playstyle_tag'],
            'is_public': bool(row['is_public']), 'upvotes': row['upvotes'],
            'share_token': row['share_token'],
            'stats': {s: row[s] for s in ('vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane')},
            'class_id': row.get('class_id'),
            'weapons': {
                'rh1': _weapon_id_name(row.get('rh1_weapon_id')), 'rh1_aow': row.get('rh1_aow_name'), 'rh1_affinity': row.get('rh1_affinity'), 'rh1_upgrade_level': upgrade_levels.get('rh1'),
                'rh1_enkindle_affix': row.get('rh1_enkindle_affix'), 'rh1_enkindle_rarity': row.get('rh1_enkindle_rarity'),
                'rh2': _weapon_id_name(row.get('rh2_weapon_id')), 'rh2_aow': row.get('rh2_aow_name'), 'rh2_affinity': row.get('rh2_affinity'), 'rh2_upgrade_level': upgrade_levels.get('rh2'),
                'rh2_enkindle_affix': row.get('rh2_enkindle_affix'), 'rh2_enkindle_rarity': row.get('rh2_enkindle_rarity'),
                'rh3': _weapon_id_name(row.get('rh3_weapon_id')), 'rh3_aow': row.get('rh3_aow_name'), 'rh3_affinity': row.get('rh3_affinity'), 'rh3_upgrade_level': upgrade_levels.get('rh3'),
                'rh3_enkindle_affix': row.get('rh3_enkindle_affix'), 'rh3_enkindle_rarity': row.get('rh3_enkindle_rarity'),
                'lh1': _weapon_id_name(row.get('lh1_weapon_id')), 'lh1_aow': row.get('lh1_aow_name'), 'lh1_affinity': row.get('lh1_affinity'), 'lh1_upgrade_level': upgrade_levels.get('lh1'),
                'lh1_enkindle_affix': row.get('lh1_enkindle_affix'), 'lh1_enkindle_rarity': row.get('lh1_enkindle_rarity'),
                'lh2': _weapon_id_name(row.get('lh2_weapon_id')), 'lh2_aow': row.get('lh2_aow_name'), 'lh2_affinity': row.get('lh2_affinity'), 'lh2_upgrade_level': upgrade_levels.get('lh2'),
                'lh2_enkindle_affix': row.get('lh2_enkindle_affix'), 'lh2_enkindle_rarity': row.get('lh2_enkindle_rarity'),
                'lh3': _weapon_id_name(row.get('lh3_weapon_id')), 'lh3_aow': row.get('lh3_aow_name'), 'lh3_affinity': row.get('lh3_affinity'), 'lh3_upgrade_level': upgrade_levels.get('lh3'),
                'lh3_enkindle_affix': row.get('lh3_enkindle_affix'), 'lh3_enkindle_rarity': row.get('lh3_enkindle_rarity'),
            },
            'weapon_upgrade_levels': upgrade_levels,
            'armor': {
                'helm':     _armor_id_name(row.get('helm_id')),
                'chest':    _armor_id_name(row.get('chest_id')),
                'gauntlet': _armor_id_name(row.get('gauntlet_id')),
                'leg':      _armor_id_name(row.get('leg_id')),
            },
            'talismans': [
                _talisman_id_name(row.get('talisman_1_id')),
                _talisman_id_name(row.get('talisman_2_id')),
                _talisman_id_name(row.get('talisman_3_id')),
                _talisman_id_name(row.get('talisman_4_id')),
            ],
            'spells': spell_details,
            'created_at': row['created_at'],
            'spirit_ash_name':    row.get('spirit_ash_name'),
            'spirit_ash_upgrade': row.get('spirit_ash_upgrade') or 0,
            'tear_1_name':        row.get('tear_1_name'),
            'tear_2_name':        row.get('tear_2_name'),
            'scadutree_level':    row.get('scadutree_level') or 0,
            'curio_selections':   _safe_json_loads(row.get('curio_selections'), {}),
            'rune_inventory':     _safe_json_loads(row.get('rune_inventory'), []),
            'fortune_name':       row.get('fortune_name') or '',
            'minor_fortune_name': row.get('minor_fortune_name') or '',
        })


@ratelimit(key='ip', rate='120/h', block=True)
@require_http_methods(['GET'])
def api_sl_build_history_desktop(request, build_ref):
    """Return immutable history for one API-key-owned ER/ERR build.

    ``build_ref`` accepts the same numeric ID or share token as the desktop
    detail endpoint.  Supplying ``?version=N`` also returns the exact saved
    payload required to restore or inspect that revision.
    """
    gate = _check_app_version(request)
    if gate:
        return gate
    user = _resolve_api_key_user(request)
    if not user:
        return JsonResponse({'error': 'Invalid or missing API key'}, status=401)
    uid, _ = user

    game = request.GET.get('game', 'elden_ring')[:32]
    table = {'elden_ring': 'sl_er_builds', 'err': 'sl_err_builds'}.get(game)
    if not table:
        return JsonResponse({'error': 'Unsupported game'}, status=400)

    build_ref = str(build_ref)[:100]
    is_numeric_id = build_ref.isdigit()
    lookup_clause = 'id=:build_ref' if is_numeric_id else 'share_token=:build_ref'
    lookup_value = int(build_ref) if is_numeric_id else build_ref
    requested_version = safe_int(request.GET.get('version'), None, 1)
    now = int(time.time())

    with get_db_session() as db:
        build = db.execute(text(
            f"SELECT * FROM {table} "
            f"WHERE {lookup_clause} AND user_id=:uid LIMIT 1"
        ), {'build_ref': lookup_value, 'uid': uid}).mappings().first()
        if not build:
            return JsonResponse({'error': 'Build not found'}, status=404)

        build_id = int(build['id'])
        pruned = _prune_sl_build_history(db, game, build_id, now)
        if pruned:
            db.commit()
        rows = db.execute(text(f"""
            SELECT version_number, payload_json, changes_json,
                   change_reason, created_at
            FROM {SL_BUILD_HISTORY_TABLE}
            WHERE game_key=:game AND build_id=:build_id
            ORDER BY version_number DESC
        """), {'game': game, 'build_id': build_id}).mappings().all()

        # Builds saved before versioning was introduced still expose a useful
        # Current entry without requiring the app to special-case them.
        if not rows:
            snapshot = _sl_build_snapshot_from_row(build, game)
            rows = [{
                'version_number': 1,
                'payload_json': json.dumps(
                    snapshot, ensure_ascii=False, sort_keys=True,
                    separators=(',', ':'),
                ),
                'changes_json': '[]',
                'change_reason': 'imported',
                'created_at': int(
                    build.get('updated_at') or build.get('created_at') or now
                ),
            }]

        snapshots = []
        for row in rows:
            try:
                snapshots.append(json.loads(row['payload_json']))
            except (TypeError, ValueError, json.JSONDecodeError):
                snapshots.append({})
        versions = _present_sl_build_history(rows, now)
        summaries = _sl_build_snapshot_summaries(db, snapshots)
        for version, summary in zip(versions, summaries):
            version['summary'] = summary

        response = {
            'ok': True,
            'build_id': build_id,
            'share_token': build.get('share_token'),
            'game': game,
            'visibility': 'owner',
            'can_restore': True,
            'retention': {
                'archive_months': 6,
                'protected_archived_versions': 3,
            },
            'versions': versions,
        }
        if requested_version:
            selected_index = next(
                (
                    index for index, row in enumerate(rows)
                    if int(row['version_number']) == requested_version
                ),
                None,
            )
            if selected_index is None:
                return JsonResponse(
                    {'error': 'Build version not found'}, status=404,
                )
            snapshot = snapshots[selected_index]
            if not snapshot:
                return JsonResponse(
                    {'error': 'Stored build version is invalid'}, status=500,
                )
            response['snapshot'] = snapshot
            response['selected_version'] = requested_version

    return JsonResponse(response)


_SL_BUILD_TABLES = {
    'elden_ring': 'sl_er_builds',
    'err': 'sl_err_builds',
}


def _sl_public_share_token(value, max_length=128):
    """Validate opaque build identifiers before any database lookup."""
    token = str(value or '')
    if len(token) < 6 or len(token) > max_length:
        return ''
    return token if re.fullmatch(r'[A-Za-z0-9_-]+', token) else ''


def _sl_build_game_and_table(request):
    game = request.GET.get('game', 'elden_ring')[:32]
    return game, _SL_BUILD_TABLES.get(game)


def _sl_public_build_row(db, share_token, game, table):
    if not table:
        return None
    share_token = _sl_public_share_token(share_token)
    if not share_token:
        return None
    return db.execute(text(
        f"SELECT id, user_id, upvotes FROM {table} "
        "WHERE share_token=:token AND is_public=1 LIMIT 1"
    ), {'token': share_token}).mappings().fetchone()


def _sl_build_comment_media(payload, current_image='', current_gif=''):
    """Validate optional build-comment media using the same boundaries as posts."""
    raw_image = str(payload.get('image_url', current_image) or '').strip()[:500]
    raw_gif = str(payload.get('gif_url', current_gif) or '').strip()[:500]
    if raw_image and raw_gif:
        raise ValueError('Choose either an image or a GIF')
    if raw_gif and not _is_valid_giphy_url(raw_gif):
        raise ValueError('Invalid GIF source')
    if raw_image:
        parsed = urlparse(raw_image)
        if parsed.scheme or parsed.netloc or not parsed.path.startswith('/media/uploads/'):
            raise ValueError('Invalid image source')
    return raw_image, raw_gif


@require_http_methods(['GET'])
def api_sl_build_community(request, share_token):
    """Return public vote and comment activity for one shared build."""
    game, table = _sl_build_game_and_table(request)
    if not table:
        return JsonResponse({'error': 'Unsupported game'}, status=400)

    viewer = get_web_user(request)
    viewer_id = viewer.id if viewer else -1
    can_moderate = bool(viewer and (viewer.is_admin or viewer.is_mod))
    with get_db_session() as db:
        build = _sl_public_build_row(db, share_token, game, table)
        if not build:
            return JsonResponse({'error': 'Build not found or private'}, status=404)

        vote_totals = db.execute(text("""
            SELECT
                COALESCE(SUM(CASE WHEN vote=1 THEN 1 ELSE 0 END), 0) AS upvotes,
                COALESCE(SUM(CASE WHEN vote=-1 THEN 1 ELSE 0 END), 0) AS downvotes
            FROM sl_build_votes
            WHERE game=:game AND build_id=:build_id
        """), {'game': game, 'build_id': build['id']}).mappings().fetchone()
        viewer_vote = db.execute(text("""
            SELECT vote FROM sl_build_votes
            WHERE game=:game AND build_id=:build_id AND user_id=:user_id
            LIMIT 1
        """), {
            'game': game,
            'build_id': build['id'],
            'user_id': viewer_id,
        }).scalar()
        comments = db.execute(text("""
            SELECT c.id, c.comment AS body, c.image_url, c.gif_url, c.created_at,
                   COALESCE(c.updated_at, c.created_at) AS updated_at,
                   c.user_id AS author_id,
                   u.username, u.display_name, u.avatar_url
            FROM sl_build_comments c
            JOIN web_users u ON u.id=c.user_id
            WHERE c.game=:game AND c.build_id=:build_id
            ORDER BY c.created_at ASC
            LIMIT 200
        """), {'game': game, 'build_id': build['id']}).mappings().fetchall()

    return JsonResponse({
        'build_id': build['id'],
        'game': game,
        'upvotes': int(vote_totals['upvotes'] or 0),
        'downvotes': int(vote_totals['downvotes'] or 0),
        'viewer_vote': int(viewer_vote) if viewer_vote in (-1, 1) else None,
        'can_interact': viewer_id > 0,
        'comments': [
            {
                'id': row['id'],
                'body': row['body'],
                'image_url': row['image_url'] or '',
                'gif_url': row['gif_url'] or '',
                'created_at': row['created_at'],
                'updated_at': row['updated_at'],
                'author': {
                    'username': row['username'],
                    'display_name': row['display_name'] or row['username'],
                    'avatar_url': row['avatar_url'] or '',
                },
                'is_mine': viewer_id == row['author_id'],
                'can_edit': viewer_id == row['author_id'],
                'can_delete': viewer_id == row['author_id'] or can_moderate,
            }
            for row in comments
        ],
    })


@web_verified_required
@ratelimit(key='user', rate='120/h', block=True)
@require_http_methods(['POST'])
def api_sl_build_vote(request, share_token):
    """Set, change, or clear one signed-in user's vote on a public build."""
    game, table = _sl_build_game_and_table(request)
    if not table:
        return JsonResponse({'error': 'Unsupported game'}, status=400)
    try:
        payload = json.loads(request.body or '{}')
        vote = int(payload.get('vote', 0))
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'error': 'Invalid vote'}, status=400)
    if vote not in (-1, 0, 1):
        return JsonResponse({'error': 'Vote must be -1, 0, or 1'}, status=400)

    now = int(time.time())
    user_id = request.web_user.id
    with get_db_session() as db:
        build = _sl_public_build_row(db, share_token, game, table)
        if not build:
            return JsonResponse({'error': 'Build not found or private'}, status=404)

        if vote == 0:
            db.execute(text("""
                DELETE FROM sl_build_votes
                WHERE game=:game AND build_id=:build_id AND user_id=:user_id
            """), {
                'game': game,
                'build_id': build['id'],
                'user_id': user_id,
            })
        else:
            db.execute(text("""
                INSERT INTO sl_build_votes
                    (game, build_id, user_id, vote, created_at, updated_at)
                VALUES (:game, :build_id, :user_id, :vote, :now, :now)
                ON DUPLICATE KEY UPDATE
                    vote=VALUES(vote), updated_at=VALUES(updated_at)
            """), {
                'game': game,
                'build_id': build['id'],
                'user_id': user_id,
                'vote': vote,
                'now': now,
            })

        vote_totals = db.execute(text("""
            SELECT
                COALESCE(SUM(CASE WHEN vote=1 THEN 1 ELSE 0 END), 0) AS upvotes,
                COALESCE(SUM(CASE WHEN vote=-1 THEN 1 ELSE 0 END), 0) AS downvotes
            FROM sl_build_votes
            WHERE game=:game AND build_id=:build_id
        """), {'game': game, 'build_id': build['id']}).mappings().fetchone()
        db.execute(text(
            f"UPDATE {table} SET upvotes=:upvotes WHERE id=:build_id"
        ), {'upvotes': int(vote_totals['upvotes'] or 0), 'build_id': build['id']})
        db.commit()

    return JsonResponse({
        'upvotes': int(vote_totals['upvotes'] or 0),
        'downvotes': int(vote_totals['downvotes'] or 0),
        'vote': vote or None,
    })


@web_verified_required
@ratelimit(key='user', rate='30/h', block=True)
@require_http_methods(['POST'])
def api_sl_build_comment(request, share_token):
    """Add a text, image, or GIF comment to a public build."""
    game, table = _sl_build_game_and_table(request)
    if not table:
        return JsonResponse({'error': 'Unsupported game'}, status=400)
    try:
        payload = json.loads(request.body or '{}')
    except json.JSONDecodeError:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    body = sanitize_text(str(payload.get('body', '')).strip())[:2000]
    try:
        image_url, gif_url = _sl_build_comment_media(payload)
    except ValueError as error:
        return JsonResponse({'error': str(error)}, status=400)
    if not body and not image_url and not gif_url:
        return JsonResponse({'error': 'Comment cannot be empty'}, status=400)

    now = int(time.time())
    with get_db_session() as db:
        build = _sl_public_build_row(db, share_token, game, table)
        if not build:
            return JsonResponse({'error': 'Build not found or private'}, status=404)
        result = db.execute(text("""
            INSERT INTO sl_build_comments
                (game, build_id, user_id, comment, image_url, gif_url,
                 created_at, updated_at)
            VALUES (:game, :build_id, :author_id, :body, :image_url, :gif_url,
                    :now, :now)
        """), {
            'game': game,
            'build_id': build['id'],
            'author_id': request.web_user.id,
            'body': body,
            'image_url': image_url,
            'gif_url': gif_url,
            'now': now,
        })
        comment_id = result.lastrowid
        db.commit()

    return JsonResponse({
        'id': comment_id,
        'body': body,
        'image_url': image_url,
        'gif_url': gif_url,
        'created_at': now,
        'updated_at': now,
        'author': {
            'username': request.web_user.username,
            'display_name': request.web_user.display_name or request.web_user.username,
            'avatar_url': request.web_user.avatar_url or '',
        },
        'is_mine': True,
        'can_edit': True,
        'can_delete': True,
    }, status=201)


@web_verified_required
@require_http_methods(['PUT', 'DELETE'])
def api_sl_build_comment_delete(request, comment_id):
    """Edit one's own build comment or delete one the viewer may moderate."""
    with get_db_session() as db:
        comment = db.execute(text("""
            SELECT id, user_id AS author_id, comment AS body, image_url, gif_url
            FROM sl_build_comments WHERE id=:id LIMIT 1
        """), {'id': comment_id}).mappings().fetchone()
        if not comment:
            return JsonResponse({'error': 'Comment not found'}, status=404)
        is_author = comment['author_id'] == request.web_user.id
        if request.method == 'PUT':
            if not is_author:
                return JsonResponse({'error': 'Only the author may edit this comment'}, status=403)
            try:
                payload = json.loads(request.body or '{}')
            except json.JSONDecodeError:
                return JsonResponse({'error': 'Invalid JSON'}, status=400)
            body = sanitize_text(str(payload.get('body', '')).strip())[:2000]
            try:
                image_url, gif_url = _sl_build_comment_media(
                    payload,
                    current_image=comment['image_url'] or '',
                    current_gif=comment['gif_url'] or '',
                )
            except ValueError as error:
                return JsonResponse({'error': str(error)}, status=400)
            if not body and not image_url and not gif_url:
                return JsonResponse({'error': 'Comment cannot be empty'}, status=400)
            now = int(time.time())
            db.execute(text("""
                UPDATE sl_build_comments
                SET comment=:body, image_url=:image_url, gif_url=:gif_url,
                    updated_at=:updated_at
                WHERE id=:id
            """), {
                'body': body,
                'image_url': image_url,
                'gif_url': gif_url,
                'updated_at': now,
                'id': comment_id,
            })
            db.commit()
            return JsonResponse({
                'ok': True,
                'body': body,
                'image_url': image_url,
                'gif_url': gif_url,
                'updated_at': now,
            })

        may_moderate = bool(request.web_user.is_admin or request.web_user.is_mod)
        if not is_author and not may_moderate:
            return JsonResponse({'error': 'Forbidden'}, status=403)
        db.execute(text("DELETE FROM sl_build_comments WHERE id=:id"), {'id': comment_id})
        db.commit()
    return JsonResponse({'ok': True})


@require_http_methods(['GET'])
def api_sl_builds_browse(request):
    """
    Public five-game build discovery with game-scoped journey evidence.
    """
    game  = request.GET.get('game', 'all')[:32]
    tag   = request.GET.get('tag', '')[:32]
    evidence_filter = request.GET.get('evidence', '')[:32]
    sort  = request.GET.get('sort', 'recent')[:16]
    q     = request.GET.get('q', '')[:100]
    limit = safe_int(request.GET.get('limit', 30), 30, 1, 100)
    supported_games = {
        'elden_ring', 'err', 'nrftw', 'mortal_shell_2', 'remnant_2',
    }
    if game not in {'all', *supported_games}:
        game = 'all'

    builds = []
    with get_db_session() as db:
        table_names = {
            row[0] for row in db.execute(text("""
                SELECT TABLE_NAME FROM information_schema.TABLES
                WHERE TABLE_SCHEMA=DATABASE()
                  AND TABLE_NAME IN (
                    'sl_er_builds', 'sl_err_builds', 'sl_builds_v2',
                    'ms2_builds', 'r2_builds', 'r2_archetypes',
                    'sl_collection_sessions', 'sl_session_bosses', 'r2_runs',
                    'sl_classes', 'sl_build_comments', 'sl_build_votes'
                  )
            """)).fetchall()
        }
        viewer_id = safe_int(request.session.get('web_user_id'), -1)

        class_names = {}
        if 'sl_classes' in table_names:
            class_names = {
                (row[2], row[0]): row[1]
                for row in db.execute(text(
                    "SELECT id, name, game FROM sl_classes "
                    "WHERE game IN ('elden_ring', 'err')"
                )).fetchall()
            }

        for game_key, table in (
            ('elden_ring', 'sl_er_builds'), ('err', 'sl_err_builds'),
        ):
            if game not in {'all', game_key} or table not in table_names:
                continue
            conditions = ['b.is_public=1', 'u.is_banned=0']
            params = {'viewer_id': viewer_id}
            if tag:
                conditions.append('b.playstyle_tag=:tag')
                params['tag'] = tag
            comment_column = (
                "(SELECT COUNT(*) FROM sl_build_comments c "
                "WHERE c.game=:game_key AND c.build_id=b.id)"
                if 'sl_build_comments' in table_names else '0'
            )
            downvote_column = (
                "(SELECT COUNT(*) FROM sl_build_votes v "
                "WHERE v.game=:game_key AND v.build_id=b.id AND v.vote=-1)"
                if 'sl_build_votes' in table_names else '0'
            )
            viewer_vote_column = (
                "(SELECT v.vote FROM sl_build_votes v "
                "WHERE v.game=:game_key AND v.build_id=b.id "
                "AND v.user_id=:viewer_id LIMIT 1)"
                if 'sl_build_votes' in table_names else 'NULL'
            )
            rows = db.execute(text(f"""
                SELECT b.id, b.user_id, b.name, b.description, b.total_level,
                       b.playstyle_tag, b.upvotes, b.share_token, b.created_at,
                       b.updated_at, b.class_id, u.username, u.avatar_url,
                       {comment_column}, {downvote_column}, {viewer_vote_column}
                FROM {table} b JOIN web_users u ON u.id=b.user_id
                WHERE {' AND '.join(conditions)}
                ORDER BY b.updated_at DESC LIMIT 100
            """), {**params, 'game_key': game_key}).fetchall()
            for row in rows:
                builds.append({
                    'id': row[0], 'user_id': row[1], 'name': row[2],
                    'description': row[3] or '', 'level': row[4],
                    'tag': row[5] or '', 'upvotes': int(row[6] or 0),
                    'share_token': row[7] or '', 'created_at': row[8] or 0,
                    'updated_at': row[9] or row[8] or 0,
                    'class_name': class_names.get((game_key, row[10]), ''),
                    'author': row[11], 'author_avatar': row[12] or '',
                    'game': game_key, 'comment_count': int(row[13] or 0),
                    'downvotes': int(row[14] or 0),
                    'viewer_vote': int(row[15]) if row[15] in (-1, 1) else None,
                    'can_vote': 'sl_build_votes' in table_names,
                })

        if game in {'all', 'nrftw'} and 'sl_builds_v2' in table_names:
            conditions = [
                "b.game_key='no_rest_for_the_wicked'", 'b.is_public=1',
                'b.archived_at IS NULL', 'u.is_banned=0',
            ]
            params = {}
            if tag:
                conditions.append('b.playstyle_tag=:tag')
                params['tag'] = tag
            rows = db.execute(text(f"""
                SELECT b.id, b.user_id, b.name, b.description, b.playstyle_tag,
                       b.upvotes, b.share_token, b.created_at, b.updated_at,
                       b.payload_json, u.username, u.avatar_url
                FROM sl_builds_v2 b JOIN web_users u ON u.id=b.user_id
                WHERE {' AND '.join(conditions)}
                ORDER BY b.updated_at DESC LIMIT 100
            """), params).fetchall()
            for row in rows:
                payload = _safe_json_loads(row[9], {})
                builds.append({
                    'id': row[0], 'user_id': row[1], 'name': row[2],
                    'description': row[3] or '',
                    'level': payload.get('level'), 'tag': row[4] or '',
                    'upvotes': int(row[5] or 0), 'share_token': row[6] or '',
                    'created_at': row[7] or 0, 'updated_at': row[8] or row[7] or 0,
                    'class_name': payload.get('class_name') or payload.get('class') or '',
                    'author': row[10], 'author_avatar': row[11] or '',
                    'game': 'nrftw', 'comment_count': 0, 'downvotes': 0,
                    'viewer_vote': None, 'can_vote': False,
                })

        if game in {'all', 'mortal_shell_2'} and 'ms2_builds' in table_names and not tag:
            conditions = ['b.is_public=1', 'u.is_banned=0']
            params = {}
            rows = db.execute(text(f"""
                SELECT b.id, b.user_id, b.name, b.description, b.share_token,
                       b.created_at, b.updated_at, b.snapshot_json,
                       u.username, u.avatar_url
                FROM ms2_builds b JOIN web_users u ON u.id=b.user_id
                WHERE {' AND '.join(conditions)}
                ORDER BY b.updated_at DESC LIMIT 100
            """), params).fetchall()
            for row in rows:
                snapshot = _safe_json_loads(row[7], {})
                shell = snapshot.get('shell_name') or snapshot.get('shell') or ''
                if isinstance(shell, dict):
                    shell = shell.get('name') or ''
                builds.append({
                    'id': row[0], 'user_id': row[1], 'name': row[2],
                    'description': row[3] or '', 'level': None,
                    'tag': 'shell build', 'upvotes': 0,
                    'share_token': row[4] or '', 'created_at': row[5] or 0,
                    'updated_at': row[6] or row[5] or 0,
                    'class_name': f'{shell} Shell' if shell else '',
                    'author': row[8], 'author_avatar': row[9] or '',
                    'game': 'mortal_shell_2', 'comment_count': 0,
                    'downvotes': 0, 'viewer_vote': None, 'can_vote': False,
                })

        if game in {'all', 'remnant_2'} and 'r2_builds' in table_names:
            conditions = ['b.is_public=1', 'u.is_banned=0']
            params = {}
            if tag:
                conditions.append('b.playstyle=:tag')
                params['tag'] = tag
            archetype_joins = ''
            archetype_columns = "'' AS primary_arch, '' AS secondary_arch"
            if 'r2_archetypes' in table_names:
                archetype_joins = (
                    'LEFT JOIN r2_archetypes a1 ON b.primary_archetype_id=a1.id '
                    'LEFT JOIN r2_archetypes a2 ON b.secondary_archetype_id=a2.id'
                )
                archetype_columns = (
                    "COALESCE(a1.name, '') AS primary_arch, "
                    "COALESCE(a2.name, '') AS secondary_arch"
                )
            rows = db.execute(text(f"""
                SELECT b.id, b.user_id, b.name, b.description, b.playstyle,
                       b.share_token, b.created_at, b.updated_at,
                       u.username, u.avatar_url, {archetype_columns}
                FROM r2_builds b JOIN web_users u ON u.id=b.user_id
                {archetype_joins}
                WHERE {' AND '.join(conditions)}
                ORDER BY b.updated_at DESC LIMIT 100
            """), params).fetchall()
            for row in rows:
                archetypes = ' / '.join(value for value in (row[10], row[11]) if value)
                builds.append({
                    'id': row[0], 'user_id': row[1], 'name': row[2],
                    'description': row[3] or '', 'level': None,
                    'tag': row[4] or '', 'upvotes': 0,
                    'share_token': row[5] or '', 'created_at': row[6] or 0,
                    'updated_at': row[7] or row[6] or 0,
                    'class_name': archetypes, 'author': row[8],
                    'author_avatar': row[9] or '', 'game': 'remnant_2',
                    'comment_count': 0, 'downvotes': 0,
                    'viewer_vote': None, 'can_vote': False,
                })

        evidence_by_id = {}
        evidence_by_name = {}
        if {'sl_collection_sessions', 'sl_session_bosses'} <= table_names:
            evidence_rows = db.execute(text("""
                SELECT s.user_id, s.build_id, s.build_name,
                       CASE
                         WHEN s.game='nrftw' THEN 'nrftw'
                         WHEN s.game='mortal_shell_2' THEN 'mortal_shell_2'
                         WHEN s.game_mode='err' THEN 'err'
                         ELSE 'elden_ring'
                       END AS game_key,
                       COUNT(DISTINCT CASE WHEN s.ended_at IS NULL THEN s.id END),
                       COUNT(DISTINCT CASE WHEN s.ended_at IS NOT NULL THEN s.id END),
                       COUNT(DISTINCT CASE WHEN sb.is_defeated=1 THEN sb.id END)
                FROM sl_collection_sessions s
                LEFT JOIN sl_session_bosses sb ON sb.session_id=s.id
                WHERE s.is_public=1 AND COALESCE(s.is_archived, 0) != 2
                GROUP BY s.user_id, s.build_id, s.build_name, game_key
            """)).fetchall()
            for row in evidence_rows:
                evidence = {
                    'active': int(row[4] or 0),
                    'completed': int(row[5] or 0),
                    'bosses': int(row[6] or 0),
                }
                if row[1]:
                    evidence_by_id[(row[0], row[3], row[1])] = evidence
                if row[2]:
                    evidence_by_name[(row[0], row[3], row[2])] = evidence
        if 'r2_runs' in table_names:
            r2_evidence = db.execute(text("""
                SELECT user_id, build_id, name,
                       SUM(CASE WHEN is_active=1 THEN 1 ELSE 0 END),
                       SUM(CASE WHEN is_active=0 THEN 1 ELSE 0 END),
                       SUM(COALESCE(bosses_killed, 0))
                FROM r2_runs WHERE is_public=1
                GROUP BY user_id, build_id, name
            """)).fetchall()
            for row in r2_evidence:
                evidence = {
                    'active': int(row[3] or 0),
                    'completed': int(row[4] or 0),
                    'bosses': int(row[5] or 0),
                }
                if row[1]:
                    evidence_by_id[(row[0], 'remnant_2', row[1])] = evidence
                if row[2]:
                    evidence_by_name[(row[0], 'remnant_2', row[2])] = evidence

    game_labels = {
        'elden_ring': 'Elden Ring', 'err': 'Elden Ring Reforged',
        'nrftw': 'No Rest for the Wicked', 'mortal_shell_2': 'Mortal Shell II',
        'remnant_2': 'Remnant 2',
    }
    evidence_labels = {
        'theorycrafted': 'Theorycrafted',
        'currently_testing': 'Currently Testing',
        'boss_cleared': 'Boss Cleared',
        'completed_journey': 'Completed Journey',
    }
    for build in builds:
        evidence = (
            evidence_by_id.get((build['user_id'], build['game'], build['id']))
            or evidence_by_name.get((build['user_id'], build['game'], build['name']))
            or {'active': 0, 'completed': 0, 'bosses': 0}
        )
        if evidence['completed']:
            evidence_state = 'completed_journey'
        elif evidence['active'] and evidence['bosses']:
            evidence_state = 'boss_cleared'
        elif evidence['active']:
            evidence_state = 'currently_testing'
        else:
            evidence_state = 'theorycrafted'
        build.update({
            'game_label': game_labels[build['game']],
            'evidence_state': evidence_state,
            'evidence_label': evidence_labels[evidence_state],
            'journey_count': evidence['active'] + evidence['completed'],
            'bosses_cleared': evidence['bosses'],
            'is_returning': build['game'] == 'remnant_2',
        })
        if build['game'] in {'elden_ring', 'err', 'nrftw'}:
            build['detail_url'] = (
                f"/soulslike/builder/?view={build['share_token']}"
                f"&game={build['game']}#build-community"
            )
        elif build['game'] == 'mortal_shell_2':
            build['detail_url'] = (
                f"/soulslike/mortal-shell-2/builds/{build['share_token']}/"
            )
        else:
            build['detail_url'] = '/soulslike/r2/'

    if evidence_filter in evidence_labels:
        builds = [
            build for build in builds
            if build['evidence_state'] == evidence_filter
        ]
    if q:
        query = q.casefold()
        builds = [
            build for build in builds
            if query in ' '.join((
                str(build.get('name') or ''),
                str(build.get('description') or ''),
                str(build.get('class_name') or ''),
                str(build.get('tag') or ''),
            )).casefold()
        ]

    sort_key = {
        'popular': lambda build: (build['upvotes'], build['updated_at']),
        'level': lambda build: (build['level'] or 0, build['updated_at']),
    }.get(sort, lambda build: (build['updated_at'], build['created_at']))
    builds.sort(key=sort_key, reverse=True)
    return JsonResponse({'builds': builds[:limit]})


@require_http_methods(['GET'])
def api_sl_build_detail(request, share_token):
    """GET /api/soulslike/builds/<share_token>/ - full build detail for viewing/forking."""
    share_token = _sl_public_share_token(share_token)
    if not share_token:
        return JsonResponse({'error': 'Invalid build token'}, status=400)
    game  = request.GET.get('game', 'elden_ring')[:32]
    _GAME_TABLES = {'elden_ring': 'sl_er_builds', 'err': 'sl_err_builds'}
    table = _GAME_TABLES.get(game)
    if not table:
        return JsonResponse({'error': 'Unsupported game'}, status=400)

    with get_db_session() as db:
        row = db.execute(text(
            f"SELECT b.id, b.name, b.description, b.class_id, "
            f"b.vigor, b.mind, b.endurance, b.strength, b.dexterity, b.intelligence, b.faith, b.arcane, "
            f"b.total_level, b.level_override_enabled, "
            f"b.rh1_weapon_id, b.rh1_aow_name, b.rh1_affinity, b.rh2_weapon_id, b.rh2_aow_name, b.rh2_affinity, b.rh3_weapon_id, b.rh3_aow_name, b.rh3_affinity, "
            f"b.lh1_weapon_id, b.lh1_aow_name, b.lh1_affinity, b.lh2_weapon_id, b.lh2_aow_name, b.lh2_affinity, b.lh3_weapon_id, b.lh3_aow_name, b.lh3_affinity, "
            f"b.helm_id, b.chest_id, b.gauntlet_id, b.leg_id, "
            f"b.talisman_1_id, b.talisman_2_id, b.talisman_3_id, b.talisman_4_id, "
            f"b.spells, b.playstyle_tag, b.is_public, b.upvotes, b.share_token, b.created_at, "
            f"u.username, u.avatar_url, "
            f"b.spirit_ash_name, b.spirit_ash_upgrade, b.tear_1_name, b.tear_2_name, b.scadutree_level, "
            f"b.weapon_upgrade_levels, "
            f"{'b.curio_selections, b.rune_inventory' if table == 'sl_err_builds' else 'NULL as curio_selections, NULL as rune_inventory'}, "
            f"{'b.fortune_name, b.minor_fortune_name' if table == 'sl_err_builds' else 'NULL as fortune_name, NULL as minor_fortune_name'}, "
            f"{_enkindle_select_cols(table)} "
            f"FROM {table} b JOIN web_users u ON u.id = b.user_id "
            f"WHERE b.share_token = :tok AND (b.is_public = 1 OR b.user_id = :uid)"
        ), {'tok': share_token, 'uid': request.session.get('web_user_id', -1)}).mappings().fetchone()

        if not row:
            return JsonResponse({'error': 'Build not found or private'}, status=404)

        # Resolve item names for display
        def _weapon_name(wid):
            if not wid: return None
            r = db.execute(text("SELECT name FROM sl_weapons WHERE id=:id"), {'id': wid}).fetchone()
            return r[0] if r else None

        def _armor_name(aid):
            if not aid: return None
            r = db.execute(text("SELECT name FROM sl_armor WHERE id=:id"), {'id': aid}).fetchone()
            return r[0] if r else None

        def _talisman_name(tid):
            if not tid: return None
            r = db.execute(text("SELECT name FROM sl_talismans WHERE id=:id"), {'id': tid}).fetchone()
            return r[0] if r else None

        spell_ids = json.loads(row.get('spells') or '[]')
        spell_names = []
        for sid in spell_ids:
            if sid >= 10000:
                r = db.execute(text("SELECT name FROM sl_err_spells WHERE id=:id"), {'id': sid - 10000}).fetchone()
            else:
                r = db.execute(text("SELECT name FROM sl_spells WHERE id=:id"), {'id': sid}).fetchone()
            if r:
                spell_names.append(r[0])

    def _weapon_id_name(wid):
        if not wid: return None
        r = db.execute(text("SELECT id, name, weapon_type FROM sl_weapons WHERE id=:id"), {'id': wid}).fetchone()
        return {'id': r[0], 'name': r[1], 'type': r[2]} if r else None

    def _armor_id_name(aid):
        if not aid: return None
        r = db.execute(text("SELECT id, name, armor_type, weight, poise FROM sl_armor WHERE id=:id"), {'id': aid}).fetchone()
        if not r:
            return None
        current = _current_err_armor(r[1]) if game == 'err' else None
        return {
            'id': r[0], 'name': r[1], 'type': r[2],
            'weight': float((current or {}).get('weight', r[3]) or 0),
            'poise': float((current or {}).get('poise', r[4]) or 0),
        }

    def _talisman_id_name(tid):
        if not tid: return None
        r = db.execute(text("SELECT id, name, effect, weight FROM sl_talismans WHERE id=:id"), {'id': tid}).fetchone()
        return {'id': r[0], 'name': r[1], 'effect': r[2] or '', 'weight': float(r[3] or 0)} if r else None

    spell_details = []
    for sid in spell_ids:
        if sid >= 10000:
            # ERR-exclusive spell (offset by 10000 to avoid ID collision)
            real_id = sid - 10000
            r = db.execute(text("SELECT id, name, spell_type, fp_cost, slots_used FROM sl_err_spells WHERE id=:id"), {'id': real_id}).fetchone()
            if r:
                spell_details.append({'id': sid, 'name': r[1], 'type': r[2], 'fp_cost': r[3] or 0, 'slots': r[4] or 1})
        else:
            r = db.execute(text("SELECT id, name, spell_type, fp_cost, slots_required FROM sl_spells WHERE id=:id"), {'id': sid}).fetchone()
            if r:
                spell_details.append({'id': r[0], 'name': r[1], 'type': r[2], 'fp_cost': r[3] or 0, 'slots': r[4] or 1})

    upgrade_levels = _safe_json_loads(row.get('weapon_upgrade_levels'), {})
    build_payload = {
        'id': row['id'], 'name': row['name'], 'description': row['description'] or '',
        'is_owner': int(row.get('owner_user_id') or 0) == int(
            request.session.get('web_user_id') or 0
        ),
        'author': row['username'], 'author_username': row['username'], 'author_avatar': row['avatar_url'] or '',
        'level': row['total_level'],
        'level_override_enabled': bool(row.get('level_override_enabled')),
        'tag': row['playstyle_tag'],
        'is_public': bool(row['is_public']), 'upvotes': row['upvotes'],
        'share_token': row['share_token'],
        'stats': {s: row[s] for s in ('vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane')},
        'class_id': row.get('class_id'),
        'weapons': {
            'rh1': _weapon_id_name(row.get('rh1_weapon_id')), 'rh1_aow': row.get('rh1_aow_name'), 'rh1_affinity': row.get('rh1_affinity'), 'rh1_upgrade_level': upgrade_levels.get('rh1'),
            'rh1_enkindle_affix': row.get('rh1_enkindle_affix'), 'rh1_enkindle_rarity': row.get('rh1_enkindle_rarity'),
            'rh2': _weapon_id_name(row.get('rh2_weapon_id')), 'rh2_aow': row.get('rh2_aow_name'), 'rh2_affinity': row.get('rh2_affinity'), 'rh2_upgrade_level': upgrade_levels.get('rh2'),
            'rh2_enkindle_affix': row.get('rh2_enkindle_affix'), 'rh2_enkindle_rarity': row.get('rh2_enkindle_rarity'),
            'rh3': _weapon_id_name(row.get('rh3_weapon_id')), 'rh3_aow': row.get('rh3_aow_name'), 'rh3_affinity': row.get('rh3_affinity'), 'rh3_upgrade_level': upgrade_levels.get('rh3'),
            'rh3_enkindle_affix': row.get('rh3_enkindle_affix'), 'rh3_enkindle_rarity': row.get('rh3_enkindle_rarity'),
            'lh1': _weapon_id_name(row.get('lh1_weapon_id')), 'lh1_aow': row.get('lh1_aow_name'), 'lh1_affinity': row.get('lh1_affinity'), 'lh1_upgrade_level': upgrade_levels.get('lh1'),
            'lh1_enkindle_affix': row.get('lh1_enkindle_affix'), 'lh1_enkindle_rarity': row.get('lh1_enkindle_rarity'),
            'lh2': _weapon_id_name(row.get('lh2_weapon_id')), 'lh2_aow': row.get('lh2_aow_name'), 'lh2_affinity': row.get('lh2_affinity'), 'lh2_upgrade_level': upgrade_levels.get('lh2'),
            'lh2_enkindle_affix': row.get('lh2_enkindle_affix'), 'lh2_enkindle_rarity': row.get('lh2_enkindle_rarity'),
            'lh3': _weapon_id_name(row.get('lh3_weapon_id')), 'lh3_aow': row.get('lh3_aow_name'), 'lh3_affinity': row.get('lh3_affinity'), 'lh3_upgrade_level': upgrade_levels.get('lh3'),
            'lh3_enkindle_affix': row.get('lh3_enkindle_affix'), 'lh3_enkindle_rarity': row.get('lh3_enkindle_rarity'),
        },
        'weapon_upgrade_levels': upgrade_levels,
        'armor': {
            'helm':     _armor_id_name(row.get('helm_id')),
            'chest':    _armor_id_name(row.get('chest_id')),
            'gauntlet': _armor_id_name(row.get('gauntlet_id')),
            'leg':      _armor_id_name(row.get('leg_id')),
        },
        'talismans': [
            _talisman_id_name(row.get('talisman_1_id')),
            _talisman_id_name(row.get('talisman_2_id')),
            _talisman_id_name(row.get('talisman_3_id')),
            _talisman_id_name(row.get('talisman_4_id')),
        ],
        'spells': spell_details,
        'created_at': row['created_at'],
        # Persisted extras
        'spirit_ash_name':    row.get('spirit_ash_name'),
        'spirit_ash_upgrade': row.get('spirit_ash_upgrade') or 0,
        'tear_1_name':        row.get('tear_1_name'),
        'tear_2_name':        row.get('tear_2_name'),
        'scadutree_level':    row.get('scadutree_level') or 0,
        'curio_selections':   _safe_json_loads(row.get('curio_selections'), {}),
        'rune_inventory':     _safe_json_loads(row.get('rune_inventory'), []),
        'fortune_name':       row.get('fortune_name') or '',
        'minor_fortune_name': row.get('minor_fortune_name') or '',
    }
    # Keep the public build endpoint as the canonical saved-loadout source,
    # but let the version-pinned calculator own all combat math. This prevents
    # the boss page and builder from growing two different interpretations of
    # talismans, Physick, Scadutree, Enkindling, Fortunes, and Binding Runes.
    from .soulslike_database_release import _saved_build_matchup_context
    boss_key = sanitize_text(str(request.GET.get('boss') or '')[:240])
    # Equipped temporary effects are available to the simulator, but never
    # assumed active. They alter the matchup only after an explicit toggle.
    physick_active = request.GET.get('physick_active') == '1'
    active_effect_ids = [
        value for value in str(request.GET.get('active_effects') or '').split(',')
        if value
    ][:24]
    build_payload['matchup_context'] = _saved_build_matchup_context(
        game, build_payload, boss_key, physick_active=physick_active,
        active_effect_ids=active_effect_ids,
    )
    return JsonResponse(build_payload)


# =============================================================================
# QUESTLOG LISTENER API
# =============================================================================

@web_login_required
@require_http_methods(['POST'])
def api_listener_generate_key(request):
    """POST /api/listener/generate-key/ - generate or regenerate listener API key."""
    import secrets as _sec
    uid = request.web_user.id
    key = 'ql_' + _sec.token_urlsafe(32)
    key_digest = hash_listener_secret(key)
    with get_db_session() as db:
        db.execute(text(
            "UPDATE web_users SET listener_api_key=:key WHERE id=:uid"
        ), {'key': key_digest, 'uid': uid})
        db.commit()
    return JsonResponse({'ok': True, 'key': key})


@ratelimit(key='ip', rate='30/m', block=True)
@require_http_methods(['GET'])
def api_listener_runs(request):
    """
    GET /api/listener/runs/
    Header: X-Listener-Key: ql_xxxxx
    Returns active runs for the authenticated user so the Listener
    can show a picker instead of requiring a raw token.
    """
    key = request.headers.get('X-Listener-Key', '').strip()
    if not key or not key.startswith('ql_'):
        return JsonResponse({'error': 'Missing or invalid API key'}, status=401)

    with get_db_session() as db:
        user = db.execute(text(
            "SELECT id, username FROM web_users WHERE listener_api_key=:key AND is_banned=0"
        ), {'key': hash_listener_secret(key)}).fetchone()
        if not user:
            return JsonResponse({'error': 'Invalid API key'}, status=401)

        uid, username = user
        runs = db.execute(text("""
            SELECT session_token, build_name, game, game_mode, started_at,
                   death_count, last_attempted_boss
            FROM sl_collection_sessions
            WHERE user_id=:uid AND ended_at IS NULL
            ORDER BY started_at DESC LIMIT 10
        """), {'uid': uid}).fetchall()

    return JsonResponse({
        'ok': True,
        'username': username,
        'runs': [
            {
                'token':       r[0],
                'build_name':  r[1],
                'journey_name': r[1],
                'game':        r[2],
                'game_mode':   r[3] or 'vanilla',
                'started_at':  r[4],
                'deaths':      r[5] or 0,
                'last_boss':   r[6] or '',
            }
            for r in runs
        ],
    })


# ── Listener OAuth-style SSO ──────────────────────────────────────────────────

@require_http_methods(['GET'])
def listener_auth_page(request):
    """
    GET /listener/auth/?state=<state>
    If user is logged in: immediately generate a one-time code and redirect
    to http://127.0.0.1:9457/callback?code=xxx&state=xxx
    If not logged in: show login form, then redirect after login.
    """
    import secrets as _sec
    state = request.GET.get('state', '')

    # QuestLink reuses the browser login surface, but receives a separate,
    # PKCE-bound one-time grant. EldenTracker's existing listener exchange is
    # deliberately left unchanged below.
    requested_desktop_client = request.GET.get('client', '')
    if requested_desktop_client:
        from .questlink_service import (
            QuestLinkServiceError,
            create_auth_grant,
            validate_auth_request,
        )
        try:
            state, challenge = validate_auth_request(
                state=state,
                code_challenge=request.GET.get('code_challenge'),
                code_challenge_method=request.GET.get('code_challenge_method'),
                client=requested_desktop_client,
            )
        except QuestLinkServiceError as exc:
            response = JsonResponse({
                'ok': False, 'error': exc.code, 'message': exc.message,
            }, status=exc.status)
            response['Cache-Control'] = 'no-store'
            return response
        if not request.session.get('web_user_id'):
            questlink_query = urlencode({
                'client': 'questlink-windows',
                'state': state,
                'code_challenge': challenge,
                'code_challenge_method': 'S256',
            })
            params = urlencode({'next': f'/listener/auth/?{questlink_query}'})
            return redirect(f'/login/?{params}')
        try:
            with get_db_session() as db:
                code = create_auth_grant(
                    db,
                    user_id=request.session['web_user_id'],
                    state=state,
                    code_challenge=challenge,
                    source_ip=get_client_ip(request),
                )
        except QuestLinkServiceError as exc:
            response = JsonResponse({
                'ok': False, 'error': exc.code, 'message': exc.message,
            }, status=exc.status)
            response['Cache-Control'] = 'no-store'
            return response
        callback_query = urlencode({'code': code, 'state': state})
        return redirect(f'http://127.0.0.1:9457/callback?{callback_query}')

    if not _LISTENER_OAUTH_STATE_RE.fullmatch(state):
        return JsonResponse({
            'error': (
                'A valid desktop login state is required. '
                'Update EldenTracker and start login again.'
            ),
        }, status=400)

    if not request.session.get('web_user_id'):
        # Not logged in - redirect to login with next= pointing back here
        listener_query = urlencode({'state': state})
        params = urlencode({'next': f'/listener/auth/?{listener_query}'})
        return redirect(f'/login/?{params}')

    uid = request.session['web_user_id']
    now = int(time.time())
    code = _sec.token_urlsafe(32)

    with get_db_session() as db:
        # Rotate the key so the raw value can be returned once without ever
        # reading a bearer credential back from the database.
        api_key = 'ql_' + _sec.token_urlsafe(32)
        remember_issued_api_key(code, api_key, timeout=60)
        db.execute(text(
            "UPDATE web_users SET listener_api_key=:key, listener_auth_code=:code, "
            "listener_auth_code_exp=:exp WHERE id=:uid"
        ), {
            'key': hash_listener_secret(api_key),
            'code': hash_listener_secret(code),
            'exp': now + 60,
            'uid': uid,
        })
        db.commit()

    # The desktop app must compare this value with the state it generated
    # before it exchanges the one-time code.
    callback_query = urlencode({'code': code, 'state': state})
    return redirect(f'http://127.0.0.1:9457/callback?{callback_query}')


@require_http_methods(['GET'])
def api_listener_auth_exchange(request):
    """
    GET /api/listener/auth/exchange/?code=xxx
    Exchanges the one-time code for the user's listener_api_key.
    Code expires after 60 seconds and is single-use.
    """
    code = request.GET.get('code', '')[:64]
    if not code:
        return JsonResponse({'error': 'code required'}, status=400)

    now = int(time.time())
    with get_db_session() as db:
        row = db.execute(text(
            "SELECT id, username, listener_auth_code_exp "
            "FROM web_users WHERE listener_auth_code=:code"
        ), {'code': hash_listener_secret(code)}).fetchone()

        if not row:
            return JsonResponse({'error': 'Invalid or already used code'}, status=401)

        uid, username, exp = row

        if exp and now > exp:
            return JsonResponse({'error': 'Code expired - please try again'}, status=401)

        # Invalidate the code immediately (single-use)
        db.execute(text(
            "UPDATE web_users SET listener_auth_code=NULL, listener_auth_code_exp=NULL WHERE id=:uid"
        ), {'uid': uid})

        db.commit()

    api_key = consume_issued_api_key(code)
    if not api_key:
        return JsonResponse({'error': 'Code expired - please try again'}, status=401)

    response = JsonResponse({
        'ok': True,
        'username': username,
        'api_key': api_key,
    })
    response['Cache-Control'] = 'no-store'
    response['Pragma'] = 'no-cache'
    response['Referrer-Policy'] = 'no-referrer'
    return response


# =============================================================================
# DESKTOP APP PROFILE + API KEY AUTH FOR BUILDS
# =============================================================================

def _resolve_api_key_user(request):
    """
    Resolves a user from X-Listener-Key header.
    Returns (uid, username) or None if invalid.
    """
    key = request.headers.get('X-Listener-Key', '').strip()
    if not key or not key.startswith('ql_'):
        return None
    with get_db_session() as db:
        row = db.execute(text(
            "SELECT id, username FROM web_users WHERE listener_api_key=:key AND is_banned=0"
        ), {'key': hash_listener_secret(key)}).fetchone()
    return (row[0], row[1]) if row else None


# Minimum supported EldenTracker version.
# Apps older than this get a 426 response directing them to update.
_MIN_APP_VERSION = (1, 0, 2)
_DOWNLOAD_URL = 'https://questlog.casual-heroes.com/ql/soulslike/tracker/'

def _check_app_version(request):
    """
    Returns None if version is acceptable, or a JsonResponse(status=426) if outdated/missing.
    Old builds never sent X-App-Version - they get gated too.
    """
    raw = request.headers.get('X-App-Version', '').strip()
    if not raw:
        return JsonResponse({
            'error': 'outdated_version',
            'message': 'This version of EldenTracker is no longer supported. Please download the latest version.',
            'download_url': _DOWNLOAD_URL,
            'min_version': '.'.join(str(x) for x in _MIN_APP_VERSION),
        }, status=426)
    try:
        parts = tuple(int(x) for x in raw.split('.')[:3])
        if parts < _MIN_APP_VERSION:
            return JsonResponse({
                'error': 'outdated_version',
                'message': f'EldenTracker {raw} is outdated. Please update to {".".join(str(x) for x in _MIN_APP_VERSION)} or newer.',
                'download_url': _DOWNLOAD_URL,
                'current_version': raw,
                'min_version': '.'.join(str(x) for x in _MIN_APP_VERSION),
            }, status=426)
    except (ValueError, AttributeError):
        pass  # Malformed version string - let it through rather than false-gate
    return None


@require_http_methods(['GET'])
def api_sl_desktop_profile(request):
    """
    GET /api/soulslike/desktop/profile/
    Header: X-Listener-Key: ql_xxx

    Single endpoint called after SSO login. Returns everything the
    EldenTracker desktop app needs to bootstrap:
    - User identity
    - All saved builds (ER + ERR)
    - All active runs with boss state + stats
    - Leaderboard position

    Designed for one call on startup - not polled.
    """
    gate = _check_app_version(request)
    if gate: return gate
    user = _resolve_api_key_user(request)
    if not user:
        return JsonResponse({'error': 'Invalid or missing API key'}, status=401)
    uid, username = user

    with get_db_session() as db:
        # ── Saved builds ─────────────────────────────────────────────────────
        _BUILD_COLS = (
            "id, name, total_level, level_override_enabled, playstyle_tag, is_public, share_token, "
            "rh1_weapon_id, rh1_aow_name, rh1_affinity, rh2_weapon_id, rh2_aow_name, rh2_affinity, "
            "rh3_weapon_id, rh3_aow_name, rh3_affinity, lh1_weapon_id, lh1_aow_name, lh1_affinity, "
            "lh2_weapon_id, lh2_aow_name, lh2_affinity, lh3_weapon_id, lh3_aow_name, lh3_affinity, "
            "helm_id, chest_id, gauntlet_id, leg_id, "
            "talisman_1_id, talisman_2_id, talisman_3_id, talisman_4_id, "
            "spells, vigor, mind, endurance, strength, dexterity, "
            "intelligence, faith, arcane, class_id, updated_at, "
            "spirit_ash_name, spirit_ash_upgrade, tear_1_name, tear_2_name, "
            "scadutree_level, weapon_upgrade_levels"
        )
        _PROFILE_ENKINDLE_NULLS = ", ".join(
            f"NULL as {slot}_enkindle_affix, NULL as {slot}_enkindle_rarity"
            for slot in _ENKINDLE_SLOTS
        )
        _PROFILE_ENKINDLE_COLS = ", ".join(
            f"{slot}_enkindle_affix, {slot}_enkindle_rarity"
            for slot in _ENKINDLE_SLOTS
        )
        er_builds = db.execute(text(
            f"SELECT {_BUILD_COLS}, NULL as fortune_name, NULL as minor_fortune_name, "
            f"NULL as curio_selections, NULL as rune_inventory, {_PROFILE_ENKINDLE_NULLS} "
            "FROM sl_er_builds WHERE user_id=:uid ORDER BY updated_at DESC LIMIT 50"
        ), {'uid': uid}).mappings().all()

        err_builds = db.execute(text(
            f"SELECT {_BUILD_COLS}, fortune_name, minor_fortune_name, "
            f"curio_selections, rune_inventory, {_PROFILE_ENKINDLE_COLS} "
            "FROM sl_err_builds WHERE user_id=:uid ORDER BY updated_at DESC LIMIT 50"
        ), {'uid': uid}).mappings().all()

        def _build_row(r, game):
            import json as _j
            upgrade_levels = _safe_json_loads(
                r.get('weapon_upgrade_levels'), {}
            )
            return {
                'id': r['id'], 'name': r['name'],
                'level': r['total_level'], 'tag': r['playstyle_tag'],
                'level_override_enabled': bool(r.get('level_override_enabled')),
                'is_public': bool(r['is_public']),
                'share_token': r['share_token'],
                'game': game,
                'weapons': {
                    **{
                        slot: r.get(f'{slot}_weapon_id')
                        for slot in _SL_WEAPON_SLOTS
                    },
                    **{
                        f'{slot}_aow': r.get(f'{slot}_aow_name')
                        for slot in _SL_WEAPON_SLOTS
                    },
                    **{
                        f'{slot}_affinity': r.get(f'{slot}_affinity')
                        for slot in _SL_WEAPON_SLOTS
                    },
                    **{
                        f'{slot}_upgrade_level': upgrade_levels.get(slot)
                        for slot in _SL_WEAPON_SLOTS
                    },
                    **{
                        f'{slot}_enkindle_affix': r.get(
                            f'{slot}_enkindle_affix'
                        )
                        for slot in _SL_WEAPON_SLOTS
                    },
                    **{
                        f'{slot}_enkindle_rarity': r.get(
                            f'{slot}_enkindle_rarity'
                        )
                        for slot in _SL_WEAPON_SLOTS
                    },
                },
                'armor': {
                    'helm': r.get('helm_id'), 'chest': r.get('chest_id'),
                    'gauntlet': r.get('gauntlet_id'), 'leg': r.get('leg_id'),
                },
                'talismans': [r.get(f'talisman_{index}_id') for index in range(1, 5)],
                'spell_ids': _j.loads(r.get('spells') or '[]'),
                'stats': {
                    stat: r.get(stat) for stat in _SL_BUILD_STAT_KEYS
                },
                'weapon_upgrade_levels': upgrade_levels,
                'spirit_ash_name': r.get('spirit_ash_name'),
                'spirit_ash_upgrade': r.get('spirit_ash_upgrade') or 0,
                'tear_1_name': r.get('tear_1_name'),
                'tear_2_name': r.get('tear_2_name'),
                'scadutree_level': r.get('scadutree_level') or 0,
                'fortune_name': r.get('fortune_name') or '',
                'minor_fortune_name': r.get('minor_fortune_name') or '',
                'curio_selections': _safe_json_loads(
                    r.get('curio_selections'), {}
                ),
                'rune_inventory': _safe_json_loads(
                    r.get('rune_inventory'), []
                ),
                'class_id': r.get('class_id'),
                'updated_at': r.get('updated_at'),
            }

        builds = (
            [_build_row(r, 'elden_ring') for r in er_builds] +
            [_build_row(r, 'err')        for r in err_builds]
        )
        builds.sort(key=lambda b: b['updated_at'] or 0, reverse=True)

        # ── Active runs with full state ───────────────────────────────────────
        runs = db.execute(text("""
            SELECT session_token, build_name, game, game_mode, started_at,
                   death_count, rage_pct, rage_name, hollow_streak,
                   total_survival_sec, longest_life_sec, listener_session_sec,
                   last_attempted_boss, timing_mode
            FROM sl_collection_sessions
            WHERE user_id=:uid AND ended_at IS NULL
            ORDER BY started_at DESC LIMIT 10
        """), {'uid': uid}).fetchall()

        run_list = []
        for r in runs:
            tok = r[0]
            boss_rows = db.execute(text(
                "SELECT boss_key, is_defeated FROM sl_session_bosses "
                "WHERE session_id=(SELECT id FROM sl_collection_sessions WHERE session_token=:tok)"
            ), {'tok': tok}).fetchall()
            _tok = r[0]
            _BASE = 'https://questlog.casual-heroes.com'
            run_list.append({
                'token':           _tok,
                'build_name':      r[1],
                'game':            r[2],
                'game_mode':       r[3] or 'vanilla',
                'started_at':      r[4],
                'deaths':          r[5] or 0,
                'rage_pct':        r[6] or 0,
                'rage_name':       r[7] or "Maiden's Grace",
                'hollow_streak':   r[8] or 0,
                'survival_sec':    r[9] or 0,
                'longest_life':    r[10] or 0,
                'session_sec':     r[11] or 0,
                'last_boss':       r[12] or '',
                'timing_mode':     r[13] or 'listener',
                'defeated_bosses': [b[0] for b in boss_rows if b[1]],
                # Overlay URLs - paste directly into OBS/Meld as Browser Sources
                'web_tracker':        f'{_BASE}/soulslike/runs/{_tok}/',
                'overlay_combined':   f'{_BASE}/soulslike/overlay/{_tok}/combined/',
                'overlay_mortality':  f'{_BASE}/soulslike/overlay/{_tok}/mortality/',
                'overlay_deaths':     f'{_BASE}/soulslike/overlay/{_tok}/deaths/',
                'overlay_hollow':     f'{_BASE}/soulslike/overlay/{_tok}/hollow/',
                'overlay_collection': f'{_BASE}/soulslike/overlay/{_tok}/collection/',
            })

        # ── Recent completed runs (for history/stats) ─────────────────────────
        history = db.execute(text("""
            SELECT session_token, build_name, game, game_mode,
                   death_count, total_survival_sec, longest_life_sec,
                   started_at, ended_at
            FROM sl_collection_sessions
            WHERE user_id=:uid AND ended_at IS NOT NULL
            ORDER BY ended_at DESC LIMIT 20
        """), {'uid': uid}).fetchall()

        # ── Leaderboard position ──────────────────────────────────────────────
        lb_er = db.execute(text("""
            SELECT COUNT(*) + 1 FROM sl_leaderboard_entries
            WHERE game='elden_ring' AND game_mode='vanilla'
            AND session_deaths < (
                SELECT MIN(session_deaths) FROM sl_leaderboard_entries
                WHERE user_id=:uid AND game='elden_ring' AND game_mode='vanilla'
            )
        """), {'uid': uid}).scalar()

        lb_err = db.execute(text("""
            SELECT COUNT(*) + 1 FROM sl_leaderboard_entries
            WHERE game='elden_ring' AND game_mode='err'
            AND session_deaths < (
                SELECT MIN(session_deaths) FROM sl_leaderboard_entries
                WHERE user_id=:uid AND game='elden_ring' AND game_mode='err'
            )
        """), {'uid': uid}).scalar()

    return JsonResponse({
        'ok':       True,
        'username': username,
        'user_id':  uid,
        'builds':   builds,
        'active_runs': run_list,
        'run_history': [
            {
                'token':        r[0], 'build_name': r[1],
                'game':         r[2], 'game_mode':  r[3] or 'vanilla',
                'deaths':       r[4] or 0,
                'survival_sec': r[5] or 0,
                'longest_life': r[6] or 0,
                'started_at':   r[7], 'ended_at': r[8],
            }
            for r in history
        ],
        'leaderboard': {
            'er_rank':  lb_er,
            'err_rank': lb_err,
        },
    })


@csrf_exempt
@ratelimit(key='ip', rate='60/m', block=True)
@require_http_methods(['GET', 'POST'])
def api_sl_builds_desktop(request):
    """
    GET  /api/soulslike/desktop/builds/?game=elden_ring  - list builds
    POST /api/soulslike/desktop/builds/?game=elden_ring  - save/update build
    Header: X-Listener-Key: ql_xxx

    Same logic as api_sl_builds but auth via API key instead of web session.
    """
    import json as _json
    import secrets as _sec

    gate = _check_app_version(request)
    if gate: return gate
    user = _resolve_api_key_user(request)
    if not user:
        return JsonResponse({'error': 'Invalid or missing API key'}, status=401)
    uid, username = user

    game  = request.GET.get('game', 'elden_ring')[:32]
    _GAME_TABLES = {'elden_ring': 'sl_er_builds', 'err': 'sl_err_builds'}
    table = _GAME_TABLES.get(game)
    if not table:
        return JsonResponse({'error': 'Unsupported game'}, status=400)

    if request.method == 'GET':
        is_err = (table == 'sl_err_builds')
        fortune_col = ", fortune_name" if is_err else ", NULL as fortune_name"
        with get_db_session() as db:
            rows = db.execute(text(
                "SELECT id, name, total_level, playstyle_tag, is_public, "
                f"upvotes, share_token, created_at, updated_at{fortune_col} "
                f"FROM {table} WHERE user_id=:uid ORDER BY updated_at DESC LIMIT 50"
            ), {'uid': uid}).fetchall()
        return JsonResponse({'builds': [
            {'id': r[0], 'name': r[1], 'level': r[2], 'tag': r[3],
             'is_public': bool(r[4]), 'upvotes': r[5],
             'share_token': r[6], 'created_at': r[7], 'updated_at': r[8],
             'fortune_name': r[9] or ''}
            for r in rows
        ]})

    # POST - save build (same logic as api_sl_builds POST but with api key auth)
    try:
        data = _json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    requested_build_id = safe_int(data.get('build_id'), None, 1)
    name = sanitize_text(str(data.get('name', 'Untitled Build'))[:200])
    if not name:
        return JsonResponse({'error': 'Build name required'}, status=400)
    now   = int(time.time())
    token = _sec.token_urlsafe(10)

    def _si(key, default=None, mn=None, mx=None):
        return safe_int(data.get(key, default), default, mn, mx)

    stats = {s: _si(s, 10, 1, 99) for s in _SL_BUILD_STAT_KEYS}

    _VALID_TAGS = {'pve','pvp','boss_rush','challenge','beginner'}
    spell_ids = _sl_spell_ids_for_save(data)

    tag_raw = str(data.get('playstyle_tag', 'pve'))
    validated_tag = tag_raw if tag_raw in _VALID_TAGS else 'pve'

    def _aow(key):
        return sanitize_text(str(data.get(key) or '')[:200]) or None

    # Parse ERR-only fields up front (needed by both UPDATE and INSERT paths)
    curio_sel    = None
    rune_inv     = None
    fortune_name = None
    minor_fortune_name = None
    if game == 'err':
        raw_curio = data.get('curio_selections')
        raw_runes = data.get('rune_inventory')
        if isinstance(raw_curio, dict) and len(raw_curio) <= 50: curio_sel = _json.dumps(raw_curio)
        if isinstance(raw_runes, list): rune_inv = _json.dumps(_sanitize_rune_inventory(raw_runes))
        fortune_name = sanitize_text(str(data.get('fortune_name') or '')[:200]) or None
        minor_fortune_name = sanitize_text(str(data.get('minor_fortune_name') or '')[:200]) or None

    with get_db_session() as db:
        selected_class_id = _si('class_id')
        if selected_class_id:
            minimum_error = _sl_validate_build_starting_stats(
                db, game, selected_class_id, stats,
            )
            if minimum_error:
                return minimum_error

        # History restores and loaded-build saves must target the stable build
        # ID. Name matching remains for compatibility with older clients.
        if requested_build_id:
            existing = db.execute(text(
                f"SELECT * FROM {table} "
                "WHERE id=:bid AND user_id=:uid FOR UPDATE"
            ), {
                'bid': requested_build_id,
                'uid': uid,
            }).mappings().first()
            if not existing:
                return JsonResponse({'error': 'Build not found'}, status=404)
            name_conflict = db.execute(text(
                f"SELECT id FROM {table} "
                "WHERE user_id=:uid AND name=:name AND id<>:bid LIMIT 1"
            ), {
                'uid': uid,
                'name': name,
                'bid': requested_build_id,
            }).fetchone()
            if name_conflict:
                return JsonResponse({
                    'error': 'Another build already uses that name',
                }, status=409)
        else:
            existing = db.execute(text(
                f"SELECT * FROM {table} "
                "WHERE user_id=:uid AND name=:name FOR UPDATE"
            ), {'uid': uid, 'name': name}).mappings().first()

        if existing:
            build_id = existing['id']
            old_name = existing['name']
            saved_spell_ids = _sl_spell_ids_for_save(
                data, existing, preserve_empty=True,
            )
            _record_sl_build_snapshot(
                db,
                game,
                build_id,
                _sl_build_snapshot_from_row(existing, game),
                int(existing.get('updated_at') or existing.get('created_at') or now),
                reason='imported',
            )
            err_set_d = (
                "curio_selections=:curio, rune_inventory=:runes, "
                "fortune_name=:fortune, minor_fortune_name=:mfortune, "
            ) if game == 'err' else ""
            enk_data = _build_enkindling_save_data(data, game, db=db)
            db.execute(text(
                f"UPDATE {table} SET "
                "name=:name, description=:desc, class_id=:cls, "
                "vigor=:vigor, mind=:mind, endurance=:endurance, strength=:strength, "
                "dexterity=:dex, intelligence=:int, faith=:faith, arcane=:arc, "
                "total_level=:level, level_override_enabled=:level_override, "
                "rh1_weapon_id=:rh1, rh1_aow_name=:rh1aow, rh1_affinity=:rh1aff, "
                "rh2_weapon_id=:rh2, rh2_aow_name=:rh2aow, rh2_affinity=:rh2aff, "
                "rh3_weapon_id=:rh3, rh3_aow_name=:rh3aow, rh3_affinity=:rh3aff, "
                "lh1_weapon_id=:lh1, lh1_aow_name=:lh1aow, lh1_affinity=:lh1aff, "
                "lh2_weapon_id=:lh2, lh2_aow_name=:lh2aow, lh2_affinity=:lh2aff, "
                "lh3_weapon_id=:lh3, lh3_aow_name=:lh3aow, lh3_affinity=:lh3aff, "
                "weapon_upgrade_levels=:weapon_upgrades, "
                "helm_id=:helm, chest_id=:chest, gauntlet_id=:gaunt, leg_id=:leg, "
                "talisman_1_id=:t1, talisman_2_id=:t2, talisman_3_id=:t3, talisman_4_id=:t4, "
                "spells=:spells, playstyle_tag=:tag, is_public=:pub, "
                "spirit_ash_name=:ash, spirit_ash_upgrade=:ash_upg, "
                f"tear_1_name=:tear1, tear_2_name=:tear2, scadutree_level=:scadu, "
                f"{err_set_d}"
                f"{_ENKINDLE_SET_CLAUSE if game == 'err' else ''}"
                f"{',' if game == 'err' else ''} "
                "updated_at=:now "
                f"WHERE id=:bid AND user_id=:uid"
            ), {
                'name': name,
                'desc': sanitize_text(str(data.get('description',''))[:1000]),
                'cls': _si('class_id'),
                'vigor': stats['vigor'], 'mind': stats['mind'], 'endurance': stats['endurance'],
                'strength': stats['strength'], 'dex': stats['dexterity'],
                'int': stats['intelligence'], 'faith': stats['faith'], 'arc': stats['arcane'],
                'level': _si('total_level', 1, 1, 200 if game == 'err' else 713),
                'level_override': 1 if data.get('level_override_enabled') in (
                    True, 1, '1', 'true', 'True'
                ) else 0,
                'rh1': _si('rh1_weapon_id'), 'rh1aow': _aow('rh1_aow_name'), 'rh1aff': _aow('rh1_affinity'),
                'rh2': _si('rh2_weapon_id'), 'rh2aow': _aow('rh2_aow_name'), 'rh2aff': _aow('rh2_affinity'),
                'rh3': _si('rh3_weapon_id'), 'rh3aow': _aow('rh3_aow_name'), 'rh3aff': _aow('rh3_affinity'),
                'lh1': _si('lh1_weapon_id'), 'lh1aow': _aow('lh1_aow_name'), 'lh1aff': _aow('lh1_affinity'),
                'lh2': _si('lh2_weapon_id'), 'lh2aow': _aow('lh2_aow_name'), 'lh2aff': _aow('lh2_affinity'),
                'lh3': _si('lh3_weapon_id'), 'lh3aow': _aow('lh3_aow_name'), 'lh3aff': _aow('lh3_affinity'),
                'weapon_upgrades': _json.dumps(
                    _sanitize_weapon_upgrade_levels(data)
                ),
                'helm': _si('helm_id'), 'chest': _si('chest_id'),
                'gaunt': _si('gauntlet_id'), 'leg': _si('leg_id'),
                't1': _si('talisman_1_id'), 't2': _si('talisman_2_id'),
                't3': _si('talisman_3_id'), 't4': _si('talisman_4_id'),
                'spells': _json.dumps(saved_spell_ids), 'tag': validated_tag,
                'pub': 1 if data.get('is_public', False) else 0,
                'ash':     sanitize_text(str(data.get('spirit_ash_name') or '')[:200]) or None,
                'ash_upg': safe_int(data.get('spirit_ash_upgrade'), 0, 0, 10),
                'tear1':   sanitize_text(str(data.get('tear_1_name') or '')[:200]) or None,
                'tear2':   sanitize_text(str(data.get('tear_2_name') or '')[:200]) or None,
                'scadu':   safe_int(data.get('scadutree_level'), 0, 0, 20),
                **({'curio': curio_sel, 'runes': rune_inv,
                     'fortune': fortune_name, 'mfortune': minor_fortune_name}
                    if game == 'err' else {}),
                **(enk_data if game == 'err' else {}),
                'now': now, 'bid': build_id, 'uid': uid,
            })
            renamed_runs = _rename_linked_active_runs(
                db, build_id, uid, game, old_name, name
            )
            visibility_synced_runs = _sync_linked_active_run_visibility(
                db, build_id, uid, game, data.get('is_public', False)
            )
            raw_collected_talismans = data.get('collected_talisman_ids')
            item_sync = _sync_linked_run_build_items(
                db,
                build_id,
                uid,
                game,
                name,
                data,
                raw_collected_talismans
                if isinstance(raw_collected_talismans, list) else None,
            )
            updated_row = db.execute(text(
                f"SELECT * FROM {table} WHERE id=:bid AND user_id=:uid"
            ), {'bid': build_id, 'uid': uid}).mappings().first()
            updated_snapshot = _sl_build_snapshot_from_row(updated_row, game)
            history_version, history_saved = _record_sl_build_snapshot(
                db,
                game,
                build_id,
                updated_snapshot,
                now,
                reason=(
                    'restore'
                    if safe_int(data.get('history_restore_version'), None, 1)
                    else 'save'
                ),
            )
            revision_segment_runs = (
                advance_active_run_build_segments(
                    db,
                    user_id=uid,
                    game_key=game,
                    build_id=build_id,
                    build_version=history_version,
                    payload_json=_canonical_sl_build_snapshot(updated_snapshot),
                    captured_at=now,
                )
                if history_saved else 0
            )
            _record_sl_build_legacy(db, updated_row, game)
            db.commit()
            return JsonResponse({
                'ok': True,
                'build_id': build_id,
                'share_token': existing['share_token'],
                'updated': True,
                'renamed': old_name != name,
                'renamed_runs': renamed_runs,
                'visibility_synced_runs': visibility_synced_runs,
                'item_sync': item_sync,
                'talisman_sync': item_sync,
                'history_version': history_version,
                'history_saved': history_saved,
                'active_run_revision_segments': revision_segment_runs,
            })

        build_count = db.execute(text(
            f"SELECT COUNT(*) FROM {table} WHERE user_id=:uid"
        ), {'uid': uid}).scalar() or 0
        if build_count >= 50:
            return JsonResponse({'error': 'Build limit reached (50 max)'}, status=429)

        # Shared params for both ER and ERR
        _common_params = {
            'uid': uid, 'name': name,
            'desc': sanitize_text(str(data.get('description',''))[:1000]),
            'cls': _si('class_id'),
            'vigor': stats['vigor'], 'mind': stats['mind'], 'endurance': stats['endurance'],
            'strength': stats['strength'], 'dex': stats['dexterity'],
            'int': stats['intelligence'], 'faith': stats['faith'], 'arc': stats['arcane'],
            'level': _si('total_level', 1, 1, 200 if game == 'err' else 713),
            'level_override': 1 if data.get('level_override_enabled') in (
                True, 1, '1', 'true', 'True'
            ) else 0,
            'rh1': _si('rh1_weapon_id'), 'rh1aow': _aow('rh1_aow_name'), 'rh1aff': _aow('rh1_affinity'),
            'rh2': _si('rh2_weapon_id'), 'rh2aow': _aow('rh2_aow_name'), 'rh2aff': _aow('rh2_affinity'),
            'rh3': _si('rh3_weapon_id'), 'rh3aow': _aow('rh3_aow_name'), 'rh3aff': _aow('rh3_affinity'),
            'lh1': _si('lh1_weapon_id'), 'lh1aow': _aow('lh1_aow_name'), 'lh1aff': _aow('lh1_affinity'),
            'lh2': _si('lh2_weapon_id'), 'lh2aow': _aow('lh2_aow_name'), 'lh2aff': _aow('lh2_affinity'),
            'lh3': _si('lh3_weapon_id'), 'lh3aow': _aow('lh3_aow_name'), 'lh3aff': _aow('lh3_affinity'),
            'weapon_upgrades': _json.dumps(
                _sanitize_weapon_upgrade_levels(data)
            ),
            'helm': _si('helm_id'), 'chest': _si('chest_id'),
            'gaunt': _si('gauntlet_id'), 'leg': _si('leg_id'),
            't1': _si('talisman_1_id'), 't2': _si('talisman_2_id'),
            't3': _si('talisman_3_id'), 't4': _si('talisman_4_id'),
            'spells': _json.dumps(spell_ids), 'tag': validated_tag,
            'pub': 1 if data.get('is_public', False) else 0,
            'token': token,
            'ash':     sanitize_text(str(data.get('spirit_ash_name') or '')[:200]) or None,
            'ash_upg': safe_int(data.get('spirit_ash_upgrade'), 0, 0, 10),
            'tear1':   sanitize_text(str(data.get('tear_1_name') or '')[:200]) or None,
            'tear2':   sanitize_text(str(data.get('tear_2_name') or '')[:200]) or None,
            'scadu':   safe_int(data.get('scadutree_level'), 0, 0, 20),
            'now': now,
        }

        if game == 'err':
            # ERR INSERT - includes curio_selections, rune_inventory, fortune_name
            enk_data = _build_enkindling_save_data(data, game, db=db)
            db.execute(text(f"""
                INSERT INTO sl_err_builds
                    (user_id, name, description, class_id,
                     vigor, mind, endurance, strength, dexterity, intelligence, faith, arcane,
                     total_level, level_override_enabled,
                     rh1_weapon_id, rh1_aow_name, rh1_affinity,
                     rh2_weapon_id, rh2_aow_name, rh2_affinity,
                     rh3_weapon_id, rh3_aow_name, rh3_affinity,
                     lh1_weapon_id, lh1_aow_name, lh1_affinity,
                     lh2_weapon_id, lh2_aow_name, lh2_affinity,
                     lh3_weapon_id, lh3_aow_name, lh3_affinity,
                     weapon_upgrade_levels,
                     helm_id, chest_id, gauntlet_id, leg_id,
                     talisman_1_id, talisman_2_id, talisman_3_id, talisman_4_id,
                     spells, playstyle_tag, is_public, share_token,
                     spirit_ash_name, spirit_ash_upgrade, tear_1_name, tear_2_name, scadutree_level,
                     curio_selections, rune_inventory, fortune_name, minor_fortune_name,
                     {_ENKINDLE_INSERT_COLS},
                     created_at, updated_at)
                VALUES
                    (:uid, :name, :desc, :cls,
                     :vigor, :mind, :endurance, :strength, :dex, :int, :faith, :arc,
                     :level, :level_override,
                     :rh1, :rh1aow, :rh1aff, :rh2, :rh2aow, :rh2aff, :rh3, :rh3aow, :rh3aff,
                     :lh1, :lh1aow, :lh1aff, :lh2, :lh2aow, :lh2aff, :lh3, :lh3aow, :lh3aff,
                     :weapon_upgrades,
                     :helm, :chest, :gaunt, :leg,
                     :t1, :t2, :t3, :t4,
                     :spells, :tag, :pub, :token,
                     :ash, :ash_upg, :tear1, :tear2, :scadu,
                     :curio, :runes, :fortune, :mfortune,
                     {_ENKINDLE_INSERT_VALS},
                     :now, :now)
            """), {**_common_params, 'curio': curio_sel, 'runes': rune_inv, 'fortune': fortune_name, 'mfortune': minor_fortune_name, **enk_data})
        else:
            # ER INSERT - no ERR-only columns
            db.execute(text("""
                INSERT INTO sl_er_builds
                    (user_id, name, description, class_id,
                     vigor, mind, endurance, strength, dexterity, intelligence, faith, arcane,
                     total_level, level_override_enabled,
                     rh1_weapon_id, rh1_aow_name, rh1_affinity,
                     rh2_weapon_id, rh2_aow_name, rh2_affinity,
                     rh3_weapon_id, rh3_aow_name, rh3_affinity,
                     lh1_weapon_id, lh1_aow_name, lh1_affinity,
                     lh2_weapon_id, lh2_aow_name, lh2_affinity,
                     lh3_weapon_id, lh3_aow_name, lh3_affinity,
                     weapon_upgrade_levels,
                     helm_id, chest_id, gauntlet_id, leg_id,
                     talisman_1_id, talisman_2_id, talisman_3_id, talisman_4_id,
                     spells, playstyle_tag, is_public, share_token,
                     spirit_ash_name, spirit_ash_upgrade, tear_1_name, tear_2_name, scadutree_level,
                     created_at, updated_at)
                VALUES
                    (:uid, :name, :desc, :cls,
                     :vigor, :mind, :endurance, :strength, :dex, :int, :faith, :arc,
                     :level, :level_override,
                     :rh1, :rh1aow, :rh1aff, :rh2, :rh2aow, :rh2aff, :rh3, :rh3aow, :rh3aff,
                     :lh1, :lh1aow, :lh1aff, :lh2, :lh2aow, :lh2aff, :lh3, :lh3aow, :lh3aff,
                     :weapon_upgrades,
                     :helm, :chest, :gaunt, :leg,
                     :t1, :t2, :t3, :t4,
                     :spells, :tag, :pub, :token,
                     :ash, :ash_upg, :tear1, :tear2, :scadu,
                     :now, :now)
            """), _common_params)
        build_id = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()
        created_row = db.execute(text(
            f"SELECT * FROM {table} WHERE id=:bid AND user_id=:uid"
        ), {'bid': build_id, 'uid': uid}).mappings().first()
        history_version, _ = _record_sl_build_snapshot(
            db,
            game,
            build_id,
            _sl_build_snapshot_from_row(created_row, game),
            now,
            reason='created',
        )
        _record_sl_build_legacy(db, created_row, game)
        db.commit()

    return JsonResponse({
        'ok': True,
        'build_id': build_id,
        'share_token': token,
        'updated': False,
        'history_version': history_version,
        'history_saved': True,
    })
