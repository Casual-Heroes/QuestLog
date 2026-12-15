"""Isolated, version-pinned Soulslike Game Database and comparison release.

Generated from the regression-tested TEST implementation so production can
promote this product slice without replacing unrelated page views.
"""

import hashlib
import json
import logging
import math
import os
import re
import time
import unicodedata
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote, urlencode, urlparse
from django.shortcuts import render, redirect
from django.http import Http404, JsonResponse
from django.views.decorators.csrf import ensure_csrf_cookie, csrf_exempt
from django.views.decorators.http import require_http_methods
from django.conf import settings as django_settings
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
    _is_valid_giphy_url, community_creation_access,
)
from .fluxer_webhooks import queue_lfg_embed_edit_for_group as _queue_lfg_embed_edit
from .lfg_service import (
    LFGError,
    join_group as join_canonical_lfg,
    leave_group as leave_canonical_lfg,
    remove_member as remove_canonical_lfg_member,
    set_co_leaders as set_canonical_lfg_co_leaders,
    transition_group as transition_canonical_lfg,
    update_group as update_canonical_lfg,
    update_member as update_canonical_lfg_member,
)
from .soulslike_boss_catalog import (
    boss_profile_key_candidates,
    canonical_boss_key,
    player_facing_boss,
    supplemental_bosses,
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
from .database_navigation import database_category_groups
from app.elden_ring_reforged.data_paths import data_file as err_data_file
from app.elden_ring_reforged.difficulty import err_difficulty_challenge_contract
from .er_err_site_release import (
    item_icon_url,
    map_item_acquisitions,
    map_payload,
)
from .er_err_regulation_release import (
    apply_boss_release,
    apply_builder_release,
    boss_missing_v2_receipt_digest,
)
from .err_acquisition_routes import shop_route
from .views_er_err_catalog import _is_acquisition_map_url, _npc_map_context, catalog_rows, weapon_player_profile
from .spell_catalyst_calculations import attach_held_spell_effects
from django.http import JsonResponse
from django.views.decorators.http import require_GET

logger = logging.getLogger(__name__)

_ERR_BUILDER_REGULATION_PATH = err_data_file(
    'err_builder_regulation_v2_3_6_3.json'
)

_ERR_SUPPLEMENTAL_PATH = err_data_file('err_supplemental_v2_3_5_0.json')

_ERR_ENKINDLING_DETERMINISTIC_PATH = err_data_file(
    'err_enkindling_deterministic_v2_3_6_3.json'
)

_ERR_ENKINDLING_DAMAGE_PROCS_PATH = err_data_file(
    'err_enkindling_damage_procs_v2_3_7_1.json'
)

_ERR_TALISMAN_DETERMINISTIC_PATH = err_data_file(
    'err_talisman_deterministic_v2_3_4_0.json'
)

_ERR_BINDING_RUNE_DETERMINISTIC_PATH = err_data_file(
    'err_binding_rune_deterministic_v2_3_4_0.json'
)

_ERR_FORTUNE_DETERMINISTIC_PATH = err_data_file(
    'err_fortune_deterministic_v2_3_4_0.json'
)

_VANILLA_BUILDER_REGULATION_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'vanilla_builder_regulation_v1_17.json'
)

_SOULSLIKE_STANCE_MOVES_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'soulslike_stance_moves_v1.json'
)

_SOULSLIKE_AOW_REGULATION_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'soulslike_aow_regulation.json'
)

_SOULSLIKE_BOSS_COMBAT_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'soulslike_boss_combat_v1.json'
)

_SOULSLIKE_BOSS_COMBAT_OVERRIDES_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'soulslike_boss_combat_overrides_v1.json'
)

_SOULSLIKE_BOSS_PHASES_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'soulslike_boss_phases_v1.json'
)

_SOULSLIKE_BOSS_PHASES_SOURCE_SHA256 = (
    'c6c77adcfdbfddbaa60408b6323f81b7199a58cd998370cc42a55bdb2ef8fb95'
)

_SOULSLIKE_BOSS_PHASE_RELEASES = {
    'elden_ring': {'game_version': '1.17.1', 'catalog': 236, 'linked': 68},
    # Phase routing is unchanged in 2.3.6.3; retain the independently
    # checksum-verified 2.3.5.0 phase release while combat rows move forward.
    'err': {'game_version': '2.3.5.0', 'catalog': 252, 'linked': 70},
}

_ERR_PLAYER_STYLE_BOSS_PROFILES_PATH = err_data_file(
    'err_player_style_boss_profiles_v2_3_5_0.json'
)

_ERR_BOSS_PROC_V3_SOURCE_SHA256 = (
    'e79d98a2201ee266a22192c43e4fd747c286d1af74dc895ed9c9497c7303958b'
)

_ERR_PLAYER_STATUS_CURVES = {
    'poison': ('110', '120', 'vigor', 11),
    'scarlet_rot': ('111', '121', 'vigor', 12),
    'bleed': ('112', '122', 'endurance', 15),
    'frost': ('113', '123', 'endurance', 10),
    'sleep': ('114', '124', 'mind', 13),
    'madness': ('115', '125', 'mind', 14),
    'death_blight': ('116', '126', 'arcane', 100),
}

_SOULSLIKE_BOSS_REGULATION_VERSIONS = {
    # Unchanged boss rows carry forward under the complete regulation-only
    # handoff; changed stable IDs are overlaid at the load boundary.
    'elden_ring': '1.17.3',
    'err': '2.3.11.3',
}


@lru_cache(maxsize=2)
def boss_matchup_release_digest(game):
    """Digest the exact game-specific inputs used by the boss calculator."""
    if game not in _SOULSLIKE_BOSS_REGULATION_VERSIONS:
        raise ValueError('Unsupported boss matchup game')
    regulation = (
        _err_builder_regulation() if game == 'err'
        else _vanilla_builder_regulation()
    )
    regulation_digest = str(
        regulation.get('regulation_sha256')
        or regulation.get('source_manifest_sha256')
        or ''
    )
    payload = {
        'game': game,
        'regulation_version': _SOULSLIKE_BOSS_REGULATION_VERSIONS[game],
        'regulation_digest': regulation_digest,
        'boss_combat_digest': hashlib.sha256(
            _SOULSLIKE_BOSS_COMBAT_PATH.read_bytes()
        ).hexdigest(),
        'boss_override_digest': hashlib.sha256(
            _SOULSLIKE_BOSS_COMBAT_OVERRIDES_PATH.read_bytes()
        ).hexdigest(),
        'boss_phase_digest': (
            hashlib.sha256(_SOULSLIKE_BOSS_PHASES_PATH.read_bytes()).hexdigest()
            if _SOULSLIKE_BOSS_PHASES_PATH.exists() else None
        ),
        'boss_phase_correction_digest': boss_missing_v2_receipt_digest(),
        'player_style_boss_digest': (
            hashlib.sha256(
                _ERR_PLAYER_STYLE_BOSS_PROFILES_PATH.read_bytes()
            ).hexdigest()
            if game == 'err' and _ERR_PLAYER_STYLE_BOSS_PROFILES_PATH.exists()
            else None
        ),
        'player_style_proc_source_digest': (
            _ERR_BOSS_PROC_V3_SOURCE_SHA256 if game == 'err' else None
        ),
        'calculator_contract': 'soulslike-boss-matchup-v2',
    }
    return hashlib.sha256(json.dumps(
        payload, sort_keys=True, separators=(',', ':'),
    ).encode('utf-8')).hexdigest()

# ResistCorrectParam controls the threshold after each successful status proc.
# Values are pinned to the supplied regulation releases rather than inferred
# from the first threshold shown in NpcParam.
_ER_STATUS_RESIST_ADDS = {
    0: (21, 49, 91, 189, 479),
    1: (28, 70, 168, 458, 915),
    2: (42, 140, 430, 887, 887),
    3: (98, 388, 845, 845, 845),
    4: (290, 747, 747, 747, 747),
    5: (457, 457, 457, 457, 457),
    10: (64, 92, 134, 232, 522),
}
_ERR_STATUS_RESIST_RATES = {
    **{row_id: (1.16, 1.32, 1.48, 1.64, 1.8) for row_id in range(10, 16)},
    100: (1, 1, 1, 1, 1),
    101: (1.08, 1.08, 1.08, 1.08, 1.08),
    102: (1.16, 1.16, 1.16, 1.16, 1.16),
    103: (1.24, 1.24, 1.24, 1.24, 1.24),
    104: (1.32, 1.32, 1.32, 1.32, 1.32),
    105: (1.4, 1.4, 1.4, 1.4, 1.4),
    110: (1.5, 1.5, 1.5, 1.5, 1.5),
}
_STATUS_RESIST_CORRECTION_SOURCES = {
    'elden_ring': {
        'version': '1.17',
        'sha256': '7c66084f38bd03c32a0b163cb32d3592ad19a71c9b4ddd3387b65663c9f735ff',
    },
    'err': {
        # The 2.3.4.0 handoff does not include ResistCorrectParam; retain the
        # last independently verified correction table instead of relabeling it.
        'version': '2.3.3.2',
        'sha256': '4c81e99eb5d7153e8c086be4e1122f7f704dad5f9c5d0fdbe9db3daf29039880',
    },
}


def _status_number(value):
    value = round(float(value), 3)
    return int(value) if value.is_integer() else value


def _status_resistance_progression(game, base_threshold, correction_param_id):
    """Return proc 2 through proc 6+ thresholds from ResistCorrectParam."""
    base = float(base_threshold or 0)
    correction_id = int(correction_param_id or -1)
    additions = (0, 0, 0, 0, 0)
    rates = (1, 1, 1, 1, 1)
    if game == 'err':
        rates = _ERR_STATUS_RESIST_RATES.get(correction_id)
    elif correction_id == 100:
        rates = (1.3, 1.77, 2.44, 4, 8.6)
    elif 1000 <= correction_id <= 7010:
        additions = _ER_STATUS_RESIST_ADDS.get(correction_id % 1000)
    if not additions or not rates:
        return []
    thresholds = [base * float(rate) + float(addition) for addition, rate in zip(additions, rates)]
    previous = base
    rows = []
    labels = ('2nd proc', '3rd proc', '4th proc', '5th proc', '6th+ proc')
    for label, threshold in zip(labels, thresholds):
        rows.append({
            'label': label,
            'threshold': _status_number(threshold),
            'increase': _status_number(threshold - previous),
        })
        previous = threshold
    return rows


@lru_cache(maxsize=1)
def _soulslike_stance_moves():
    with _SOULSLIKE_STANCE_MOVES_PATH.open(encoding='utf-8') as source:
        payload = json.load(source)
    from .err_23101 import stance_regulation
    payload['games']['err'] = stance_regulation()
    return payload


def _stance_hits_to_break(boss_stance, stance_damage):
    threshold = float(boss_stance or 0)
    damage = float(stance_damage or 0)
    if threshold <= 0 or threshold >= 999 or damage <= 0:
        return None
    return math.ceil(threshold / damage)


def _equipped_stance_moves(
    game, specs, skill_specs=None, spell_specs=None, boss_stance=None,
):
    """Return exact regulation move stance values for equipped weapons."""
    release = (_soulslike_stance_moves().get('games') or {}).get(game) or {}
    weapon_catalog = release.get('weapons') or {}
    canonical_names = {
        _builder_name_key(name): name for name in weapon_catalog
    }
    results = []
    regulation = (
        _err_builder_regulation() if game == 'err'
        else _vanilla_builder_regulation()
    )
    for spec in specs:
        canonical = canonical_names.get(_builder_name_key(spec.get('name')))
        if not canonical:
            continue
        variants = weapon_catalog.get(canonical) or {}
        affinity = next((
            name for name in variants
            if name.casefold() == str(spec.get('affinity') or '').casefold()
        ), None)
        affinity = affinity or ('Standard' if 'Standard' in variants else None)
        if not affinity:
            continue
        variant = variants[affinity]
        rates = (release.get('profiles') or {}).get(
            str(variant.get('reinforce_type_id')),
        ) or [1]
        level = min(max(int(spec.get('upgrade_level') or 0), 0), len(rates) - 1)
        base = float(variant.get('base_stance') or 0)
        upgrade_multiplier = float(rates[level] or 1)
        families = {}
        move_set = (release.get('move_sets') or {}).get(
            str(variant.get('behavior_variation_id')),
        ) or {}
        for family, moves in move_set.items():
            families[family] = []
            for move in moves:
                stance_damage = round(
                    base * upgrade_multiplier
                    * float(move.get('weapon_multiplier') or 0)
                    + float(move.get('flat_stance') or 0),
                    3,
                )
                families[family].append({
                    **move,
                    'stance_damage': stance_damage,
                    'hits_to_break': _stance_hits_to_break(
                        boss_stance, stance_damage,
                    ),
                })
        results.append({
            'slot': spec.get('slot') or '',
            'name': canonical,
            'affinity': affinity,
            'upgrade_level': level,
            'base_stance': base,
            'upgrade_multiplier': upgrade_multiplier,
            'behavior_variation_id': int(
                variant.get('behavior_variation_id')
                if variant.get('behavior_variation_id') is not None else -1
            ),
            'native_skill_id': int(
                variant.get('native_skill_id')
                if variant.get('native_skill_id') is not None else -1
            ),
            'role': str(
                next(iter((regulation.get('weapons', {}).get(canonical) or {}).values()), {}).get(
                    'weapon_role', ''
                )
            ),
            'status_matchup': spec.get('status_matchup') or [],
            'families': families,
        })

    by_slot = {row['slot']: row for row in results if row.get('slot')}

    def calculated_modes(source_modes, weapon):
        base = float((weapon or {}).get('base_stance') or 0)
        upgrade = float((weapon or {}).get('upgrade_multiplier') or 1)
        raw_behavior_variation = (weapon or {}).get('behavior_variation_id')
        behavior_variation = int(
            raw_behavior_variation
            if raw_behavior_variation is not None else -1
        )
        selected_modes = []
        candidate_modes = []
        named_candidate_modes = []
        for mode in source_modes:
            allowed_variations = {
                int(value)
                for value in mode.get('behavior_variation_ids') or []
            }
            if mode.get('candidate_route'):
                candidate_modes.append(mode)
                if mode.get('candidate_reason') == 'name_match':
                    named_candidate_modes.append(mode)
                if not allowed_variations or behavior_variation not in allowed_variations:
                    continue
            selected_modes.append(mode)
        if named_candidate_modes:
            # A name-linked AtkParam row is the skill attack. Weapon-variation
            # BehaviorParam candidates in the same unresolved route are normal
            # moveset collisions and must not be shown as additional skill hits.
            selected_modes = []
            seen_named_corrections = set()
            for mode in named_candidate_modes:
                signature = (
                    float(mode.get('weapon_multiplier') or 0),
                    float(mode.get('flat_stance') or 0),
                )
                if signature in seen_named_corrections:
                    continue
                seen_named_corrections.add(signature)
                selected_modes.append(mode)
        elif not selected_modes and candidate_modes:
            # Projectile/ammunition candidates can use a variation namespace
            # different from EquipParamWeapon. Keep their distinct verified
            # correction values available as clearly labelled candidates.
            seen_corrections = set()
            for mode in candidate_modes:
                signature = (
                    float(mode.get('weapon_multiplier') or 0),
                    float(mode.get('flat_stance') or 0),
                )
                if signature in seen_corrections:
                    continue
                seen_corrections.add(signature)
                selected_modes.append(mode)
        result = []
        for mode in selected_modes:
            weapon_context = mode.get('stance_formula') == 'weapon_context'
            stance_damage = round(
                base * (1 if weapon_context else upgrade)
                * float(mode.get('weapon_multiplier') or 0)
                + float(mode.get('flat_stance') or 0),
                3,
            )
            result.append({
                **mode,
                'stance_damage': stance_damage,
                'hits_to_break': _stance_hits_to_break(
                    boss_stance, stance_damage,
                ),
            })
        return result

    skill_catalog = release.get('skills') or {}
    skill_names = {_builder_name_key(name): name for name in skill_catalog}
    skills = []
    for spec in skill_specs or []:
        canonical = skill_names.get(_builder_name_key(spec.get('name')))
        weapon = by_slot.get(str(spec.get('slot') or ''))
        if not canonical or not weapon:
            continue
        skills.append({
            'name': canonical,
            'slot': weapon['slot'],
            'weapon': weapon['name'],
            'role': weapon['role'],
            'chain_confidence': (skill_catalog[canonical] or {}).get(
                'chain_confidence'
            ),
            'hit_chain_verified': bool(
                (skill_catalog[canonical] or {}).get('hit_chain_verified')
            ),
            'stance_policy': (skill_catalog[canonical] or {}).get(
                'stance_policy', ''
            ),
            'verification_note': (skill_catalog[canonical] or {}).get(
                'verification_note', ''
            ),
            'modes': calculated_modes(
                (skill_catalog[canonical] or {}).get('modes') or [], weapon,
            ),
        })


    # Older saved builds can have an empty *_aow_name even though a Fated
    # weapon always owns a locked native skill. Resolve it from the weapon's
    # pinned SwordArtsParam id so the skill stance row cannot disappear.
    native_skill_catalog = release.get('native_skills') or {}
    resolved_skill_slots = {row.get('slot') for row in skills}
    requested_skill_by_slot = {
        str(spec.get('slot') or ''): str(spec.get('name') or '')
        for spec in skill_specs or [] if spec.get('name')
    }
    for weapon in results:
        slot = weapon.get('slot')
        if not slot or slot in resolved_skill_slots:
            continue
        native = native_skill_catalog.get(str(weapon.get('native_skill_id'))) or {}
        if not native:
            continue
        requested_skill = requested_skill_by_slot.get(str(slot))
        if requested_skill and _builder_name_key(requested_skill) != (
            _builder_name_key(native.get('name'))
        ):
            # An explicitly selected but non-damaging/unresolved Ash must not
            # silently turn into the weapon's native skill in the stance card.
            continue
        modes = native.get('modes') or []
        skills.append({
            'name': native.get('name') or 'Native weapon skill',
            'slot': slot,
            'weapon': weapon.get('name'),
            'role': weapon.get('role'),
            'native': True,
            'hit_chain_verified': bool(native.get('hit_chain_verified')),
            'chain_confidence': native.get('chain_confidence'),
            'verification_note': native.get('verification_note'),
            'modes': calculated_modes(modes, weapon),
        })

    spell_by_name = {}
    for spell_id, value in sorted(
        (release.get('spells') or {}).items(),
        key=lambda item: int(item[0]),
    ):
        # Player and NPC rows can share a display name. Prefer the lower,
        # player-facing MagicParam id instead of letting a later NPC row win.
        spell_by_name.setdefault(_builder_name_key(value.get('name')), value)
    catalyst = next(
        (row for row in results if row.get('role') == 'casting'), None,
    )
    spells = []
    for spec in spell_specs or []:
        selected_name = str(spec.get('name') or '').strip()
        source = spell_by_name.get(_builder_name_key(selected_name))
        # The stance selector is an attack picker, not a list of every equipped
        # spell. Buffs, armament coatings, utility spells, and unresolved spell
        # routes are handled by their own combat contracts and must not appear
        # here as disabled "stance unavailable" attacks. The stance handoff
        # explicitly approves only direct spell-reference stance events.
        if (
            not source
            or source.get('stance_policy') != 'site_usable_spell_ref_stance'
            or not (source.get('modes') or [])
        ):
            continue
        modes = calculated_modes(source.get('modes') or [], catalyst)
        spells.append({
            'name': source.get('name'),
            'weapon': (catalyst or {}).get('name'),
            'role': 'casting',
            'requires_casting_tool': catalyst is None,
            'hit_chain_verified': bool(modes),
            'verification_note': (
                '' if modes else
                'This equipped spell has no verified stance-bearing hit profile.'
            ),
            'status_contacts': source.get('status_contacts') or [],
            'stance_policy': source.get('stance_policy') or '',
            'modes': modes,
        })
    return {
        'weapons': results,
        'skills': skills,
        'spells': spells,
        'calculation_release': release.get('calculation_release'),
        'stance_source_release': release.get('stance_source_release'),
        'version_match': (
            release.get('calculation_release')
            == release.get('stance_source_release')
        ),
    }

# Manual boss comparisons need a declared character assumption. Eight 10s are
# useful for testing base attack power, but they are not a useful default for
# maximum-upgrade weapons. These presets each use a 229-point attribute budget
# (level-150-equivalent from an all-10 baseline) and remain identical between
# ER and ERR so only the version-pinned game data changes the result.
_BOSS_STAT_PRESETS = {
    'balanced': {
        'label': 'Balanced physical · level 150 equivalent',
        'stats': {
            'vigor': 60, 'mind': 20, 'endurance': 30,
            'strength': 45, 'dexterity': 44,
            'intelligence': 10, 'faith': 10, 'arcane': 10,
        },
    },
    'strength': {
        'label': 'Strength · level 150 equivalent',
        'stats': {
            'vigor': 60, 'mind': 15, 'endurance': 30,
            'strength': 80, 'dexterity': 14,
            'intelligence': 10, 'faith': 10, 'arcane': 10,
        },
    },
    'dexterity': {
        'label': 'Dexterity · level 150 equivalent',
        'stats': {
            'vigor': 60, 'mind': 15, 'endurance': 30,
            'strength': 14, 'dexterity': 80,
            'intelligence': 10, 'faith': 10, 'arcane': 10,
        },
    },
    'intelligence': {
        'label': 'Intelligence · level 150 equivalent',
        'stats': {
            'vigor': 50, 'mind': 30, 'endurance': 20,
            'strength': 10, 'dexterity': 18,
            'intelligence': 80, 'faith': 10, 'arcane': 11,
        },
    },
    'faith': {
        'label': 'Faith · level 150 equivalent',
        'stats': {
            'vigor': 50, 'mind': 30, 'endurance': 20,
            'strength': 16, 'dexterity': 15,
            'intelligence': 10, 'faith': 80, 'arcane': 8,
        },
    },
    'arcane': {
        'label': 'Arcane · level 150 equivalent',
        'stats': {
            'vigor': 50, 'mind': 25, 'endurance': 25,
            'strength': 16, 'dexterity': 18,
            'intelligence': 10, 'faith': 10, 'arcane': 75,
        },
    },
    'minimum': {
        'label': 'Minimum-stat test · all attributes 10',
        'stats': {
            'vigor': 10, 'mind': 10, 'endurance': 10,
            'strength': 10, 'dexterity': 10,
            'intelligence': 10, 'faith': 10, 'arcane': 10,
        },
    },
}

_SOULSLIKE_BOSS_REQUIRED_EXPORTS = (
    'NpcParam',
    'Stable NPC names for the ID join',
    'Map/event scaling for final encounter HP',
)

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

# Convergence's menu adds two grades above S.
_CONVERGENCE_SCALING_TIERS = ((2.25, 'S++'), (2.00, 'S+')) + _VANILLA_SCALING_TIERS
_SCALING_STATS = ('str', 'dex', 'int', 'fai', 'arc')

def _scaling_tiers(game):
    if game == 'err':
        return _ERR_SCALING_TIERS
    if game == 'convergence':
        return _CONVERGENCE_SCALING_TIERS
    return _VANILLA_SCALING_TIERS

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

# Calculation-ready ERR overrides from the same exact SpEffect rows used by
# the live Physick catalog. Keep non-damage/display-only tears out of the
# matchup contract.
_ERR_CRYSTAL_TEAR_EXACT_OVERLAYS = deepcopy(
    ERR_DETERMINISTIC_PHYSICK_OVERLAYS
)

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

@lru_cache(maxsize=1)
def _err_builder_regulation():
    """Load ERR regulation values plus the deterministic Enkindling contract.

    Enkindling is packaged with the immutable calculation bundle so the desktop
    app can calculate saved/local builds on a first offline launch. The live
    Enkindling endpoint remains the source for descriptions and AoW eligibility.
    """
    with _ERR_BUILDER_REGULATION_PATH.open(encoding='utf-8') as source:
        regulation = json.load(source)
    apply_builder_release(regulation, 'err')
    attach_held_spell_effects(regulation, 'err')
    regulation.setdefault('status_buildup_model', {
        'source': 'SpEffectParam.isUseStatusAilmentAtkPowerCorrect + CalcCorrectGraph 6',
        'arcane_curve_id': 6,
        'arcane_curve_scale': 0.5,
        'applies_to': 'all_status_effects',
        'displayed_in_game': False,
    })
    with _ERR_ENKINDLING_DETERMINISTIC_PATH.open(encoding='utf-8') as source:
        regulation['enkindling'] = json.load(source)
    with _ERR_ENKINDLING_DAMAGE_PROCS_PATH.open(encoding='utf-8') as source:
        damage_proc_contract = json.load(source)
    from .err_combat_release import artifact
    damage_proc_contract = deepcopy(artifact('enkindling_procs'))
    if damage_proc_contract.get('regulation_version') != regulation.get(
        'regulation_version'
    ):
        raise RuntimeError(
            'ERR Enkindling damage-proc contract version does not match the '
            'active regulation release'
        )
    regulation['enkindling_damage_proc_contract'] = damage_proc_contract
    regulation['scaling_tiers'] = _scaling_tiers_payload('err')
    with _ERR_TALISMAN_DETERMINISTIC_PATH.open(encoding='utf-8') as source:
        talisman_contract = json.load(source)
    with _ERR_BINDING_RUNE_DETERMINISTIC_PATH.open(encoding='utf-8') as source:
        regulation['binding_rune_calculation_contract'] = json.load(source)
    with _ERR_FORTUNE_DETERMINISTIC_PATH.open(encoding='utf-8') as source:
        regulation['fortune_calculation_contract'] = json.load(source)
    regulation['talisman_calculation_contract'] = talisman_contract
    from .err_combat_release import verify_effect_contract
    for key in ('enkindling', 'binding_rune_calculation_contract',
                'fortune_calculation_contract', 'talisman_calculation_contract'):
        verify_effect_contract(regulation[key])
    from .err_combat_release import refresh_fortune_contract
    refresh_fortune_contract(regulation['fortune_calculation_contract'])
    for name, modifiers in talisman_contract['talismans'].items():
        if name in regulation.get('talismans', {}):
            regulation['talismans'][name]['modifiers'] = modifiers
    # The live item endpoint already overlays current Reforged Physick rows.
    # Apply the same overlay to the server calculator so a saved build cannot
    # gain an attribute in the builder while losing it on the boss page.
    crystal_tears = regulation.setdefault('crystal_tears', {})
    for name, overlay in _ERR_CRYSTAL_TEAR_EXACT_OVERLAYS.items():
        crystal_tears[name] = {
            **crystal_tears.get(name, {}),
            **deepcopy(overlay),
        }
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
    # The calculation bundle is backed by the validated 1.17.1 handoff.  The
    # compact builder filename retains its historical 1.17 name, so normalize
    # the public release metadata at the single load boundary.
    apply_builder_release(regulation, 'er')
    attach_held_spell_effects(regulation, 'er')
    regulation['scaling_tiers'] = _scaling_tiers_payload('elden_ring')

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

    regulation['crystal_tears'] = deepcopy(
        _VANILLA_CRYSTAL_TEAR_MODIFIERS
    )
    regulation['calculation_scope'] = (
        'deterministic_build_state_only'
    )
    return regulation


_SCADUTREE_ATTACK_MULTIPLIERS = tuple(
    1 + (level * 0.025) for level in range(21)
)

_SHADOW_REALM_LOCATION_MARKERS = (
    'gravesite plain', 'belurat', 'castle ensis', 'scadu altus',
    'shadow keep', 'cerulean coast', "charo's hidden grave",
    'stone coffin fissure', 'jagged peak', 'abyssal woods',
    'rauh base', 'scaduview', 'ancient ruins of rauh', 'enir-ilim',
    'finger ruins', 'hinterland',
)


def _boss_uses_scadutree(boss_key):
    """Return whether an encounter's stable key places it in the Shadow Realm."""
    normalized = str(boss_key or '').casefold().replace('\u2019', "'")
    return any(marker in normalized for marker in _SHADOW_REALM_LOCATION_MARKERS)


def _cross_game_weapon_matches(game, weapon_query):
    """Explain searches for weapons that exist only in the other ER ruleset."""
    query = _builder_name_key(weapon_query)
    if not query:
        return None
    target_game = 'err' if game == 'elden_ring' else 'elden_ring'
    regulation = (
        _err_builder_regulation()
        if target_game == 'err' else _vanilla_builder_regulation()
    )
    matches = [
        name for name in regulation.get('weapons', {})
        if query in _builder_name_key(name)
    ][:8]
    if not matches:
        return None
    return {
        'game': target_game,
        'label': (
            'Elden Ring Reforged'
            if target_game == 'err' else 'Elden Ring'
        ),
        'weapons': matches,
    }


def _faith_only_incantation_scaling(regulation, variant, stats, upgrade_level):
    """Return the Faith-only seal adjustment used by armament incantations."""
    if not variant.get('incantation_tool'):
        return None
    requirements = variant.get('requirements') or {}
    stat_names = {
        'str': 'strength', 'dex': 'dexterity', 'int': 'intelligence',
        'fai': 'faith', 'arc': 'arcane',
    }
    if any(
        int(requirements.get(key) or 0) > int(stats.get(long_name) or 1)
        for key, long_name in stat_names.items()
    ):
        return None
    reinforce = regulation.get('reinforce', {}).get(
        str(variant.get('reinforce_type_id')), {}
    )
    max_level = int(variant.get('max_upgrade') or reinforce.get('max_level') or 0)
    level = max(0, min(max_level, safe_int(upgrade_level, 0, 0, max_level)))
    levels = reinforce.get('levels') or []
    if isinstance(levels, list) and level < len(levels):
        reinforce_level = levels[level]
    elif isinstance(levels, dict):
        reinforce_level = levels.get(str(level)) or levels.get(level) or reinforce
    else:
        reinforce_level = reinforce
    aec = regulation.get('aec', {}).get(str(variant.get('aec_id')), {})
    damage_key = '4' if aec.get('4') else '0'
    correction = aec.get(damage_key) or {}
    attribute_correct = correction.get('fai')
    base_scaling = float((variant.get('scaling') or {}).get('fai') or 0)
    if not attribute_correct or not base_scaling:
        return 100
    upgraded_scaling = base_scaling * float(
        (reinforce_level.get('scaling') or {}).get('fai', 1) or 1
    )
    scaling = (
        upgraded_scaling if attribute_correct is True
        else float(attribute_correct) * upgraded_scaling / base_scaling
    )
    graph_id = (variant.get('calc_correct_graph_ids') or {}).get(damage_key, 0)
    curve = regulation.get('curves', {}).get(str(graph_id)) or []
    faith = min(149, max(0, int(stats.get('faith') or 1)))
    correction_value = float(curve[faith] or 0) if faith < len(curve) else 0
    return int(100 * (1 + correction_value * scaling) + 0.000000001)


_RUNE_STAT = re.compile(
    r"vigor|mind|endurance|strength|dexterity|intelligence|faith|arcane",
    re.IGNORECASE,
)
_RUNE_AMOUNT = re.compile(r"\+(\d+)\Z")


def _parse_rune_stat(effect: object) -> tuple[str, int] | None:
    """Read a trailing +amount, optional annotation, and stat in linear time."""
    parts = str(effect or "").rsplit(None, 1)
    if len(parts) != 2 or not _RUNE_STAT.fullmatch(parts[1]):
        return None
    prefix, stat = parts
    if not prefix.endswith(")"):
        amount = _RUNE_AMOUNT.search(prefix)
        return (stat.casefold(), int(amount[1])) if amount else None

    # An annotation can contain opening parentheses, but must be nonempty and
    # cannot contain a closing parenthesis. Try eligible openings left to right.
    annotation = prefix[:-1].rsplit(")", 1)[-1]
    sections = annotation.split("(")
    for index, before_opening in enumerate(sections[:-1]):
        if not before_opening or not before_opening[-1].isspace():
            continue
        if index == len(sections) - 2 and not sections[-1]:
            continue
        amount = _RUNE_AMOUNT.search(before_opening.rstrip())
        if amount:
            return stat.casefold(), int(amount[1])
    return None


def _saved_build_matchup_context(
    game, build, boss_key='', physick_active=False, active_effect_ids=(),
):
    """Resolve deterministic full-build inputs for a boss weapon comparison.

    Conditional effects remain explicit boundaries and are never treated as
    permanent sheet attack power.
    """
    regulation = (
        _err_builder_regulation() if game == 'err'
        else _vanilla_builder_regulation()
    )
    stats = {
        key: safe_int((build.get('stats') or {}).get(key), 10, 1, 99)
        for key in (
            'vigor', 'mind', 'endurance', 'strength', 'dexterity',
            'intelligence', 'faith', 'arcane',
        )
    }
    attack = {str(index): 1.0 for index in range(5)}
    role_attack = {
        'melee': {str(index): 1.0 for index in range(5)},
        'ranged': {str(index): 1.0 for index in range(5)},
        'casting': {str(index): 1.0 for index in range(5)},
        'shield': {str(index): 1.0 for index in range(5)},
    }
    role_stance = {'melee': 1.0}
    armor_status_multipliers = {
        status: 1.0 for status in (
            'poison', 'scarlet_rot', 'bleed', 'frost', 'sleep',
            'madness', 'death_blight',
        )
    }
    stat_flat = {}
    physick_arcane_flat = 0.0
    incoming_damage_multiplier = 1.0
    stamina_recovery_flat = 0.0
    stamina_damage_multiplier = 1.0
    fp_consumption_rates = {}
    hp_regen_percent = 0.0
    hp_regen_flat = 0.0
    hp_regen_interval = 0.0
    applied = []
    effect_details = []
    physical_curve = ''
    elemental_curve = ''
    playstyle = str(build.get('tag') or '').casefold()

    from .soulslike_combat_state import equipped_combat_effects
    combat_effects = equipped_combat_effects(game, build, active_effect_ids)

    def apply_modifiers(name, modifiers, source_type):
        nonlocal physical_curve, elemental_curve
        nonlocal incoming_damage_multiplier, stamina_recovery_flat
        nonlocal stamina_damage_multiplier, fp_consumption_rates
        nonlocal hp_regen_percent, hp_regen_flat, hp_regen_interval
        modifiers = modifiers or {}
        changed = False
        damage_changed = False
        stance_changed = False
        status_changed = False
        details = []
        for stat, value in (modifiers.get('statFlat') or {}).items():
            if stat in stats:
                stat_flat[stat] = stat_flat.get(stat, 0) + float(value or 0)
                changed = changed or bool(value)
                if value:
                    details.append(f'{stat.title()} {float(value):+g}')
                    damage_changed = damage_changed or stat in {
                        'strength', 'dexterity', 'intelligence', 'faith', 'arcane',
                    }
        resource_keys = {
            'hp': 'hp', 'fp': 'fp', 'stamina': 'stamina',
            'eqload': 'eqload', 'equip_load': 'eqload',
        }
        for source_key, resource in resource_keys.items():
            value = modifiers.get(source_key)
            if value is not None and abs(float(value or 1) - 1) > 0.000000001:
                details.append(f'{resource.upper()} ×{float(value):g}')
                changed = True
        attack_values = (
            modifiers.get('attackPvp')
            if playstyle == 'pvp' else modifiers.get('attackPve')
        ) or modifiers.get('attack') or {}
        for damage_type, value in attack_values.items():
            key = str(damage_type)
            if key in attack:
                attack[key] *= float(value or 1)
                changed = changed or abs(float(value or 1) - 1) > 0.000000001
                if abs(float(value or 1) - 1) > 0.000000001:
                    damage_label = {
                        '0': 'Physical', '1': 'Magic', '2': 'Fire',
                        '3': 'Lightning', '4': 'Holy',
                    }[key]
                    details.append(f'{damage_label} damage ×{float(value):g}')
                    damage_changed = True
        incoming_damage = (
            modifiers.get('incomingDamagePvp')
            if playstyle == 'pvp' else modifiers.get('incomingDamagePve')
        )
        if incoming_damage is not None:
            incoming_damage = float(incoming_damage)
            if abs(incoming_damage - 1) > 0.000000001:
                incoming_damage_multiplier *= incoming_damage
                changed = True
                details.append(
                    f'{(1 - incoming_damage) * 100:g}% less incoming damage'
                )
        stamina_recovery = float(
            modifiers.get('staminaRecoveryFlat') or 0
        )
        if stamina_recovery:
            stamina_recovery_flat += stamina_recovery
            changed = True
            details.append(
                f'Stamina recovery +{stamina_recovery:g} per second'
            )
        stamina_damage = float(modifiers.get('staminaDamageMult') or 1)
        if abs(stamina_damage - 1) > 0.000000001:
            stamina_damage_multiplier *= stamina_damage
            changed = True
            details.append(f'Stamina damage ×{stamina_damage:g}')
        for cost_type, value in (
            modifiers.get('fpConsumptionRates') or {}
        ).items():
            rate = float(value or 1)
            if abs(rate - 1) <= 0.000000001:
                continue
            fp_consumption_rates[str(cost_type)] = (
                fp_consumption_rates.get(str(cost_type), 1.0) * rate
            )
            changed = True
            details.append(
                f'{str(cost_type).title()} FP cost ×{rate:g}'
            )
        regen_percent = float(modifiers.get('hpRegenPercent') or 0)
        regen_flat = float(modifiers.get('hpRegenFlat') or 0)
        regen_interval = float(modifiers.get('hpRegenInterval') or 0)
        if regen_percent or regen_flat:
            hp_regen_percent += regen_percent
            hp_regen_flat += regen_flat
            hp_regen_interval = regen_interval or hp_regen_interval
            changed = True
            details.append(
                f'HP recovery {regen_percent * 100:g}% max HP'
                f'{regen_flat:+g} every {hp_regen_interval:g} seconds'
            )
        if modifiers.get('physicalEquipScaling') == 'vanilla_blue_dancer':
            physical_curve = 'vanilla'
            changed = True
            damage_changed = True
            details.append('Physical damage uses the Blue Dancer weight curve')
        elif modifiers.get('physicalEquipScaling'):
            physical_curve = 'err'
            changed = True
            damage_changed = True
            details.append('Physical damage uses the Reforged low-load curve')
        if modifiers.get('elementalEquipScaling'):
            elemental_curve = 'err'
            changed = True
            damage_changed = True
            details.append('Elemental damage uses the Reforged low-load curve')
        poise_multiplier = float(modifiers.get('poiseMult') or 1)
        if abs(poise_multiplier - 1) > 0.000000001:
            role_stance['melee'] *= poise_multiplier
            changed = True
            stance_changed = True
            details.append(f'Stance damage ×{poise_multiplier:g}')
        for status, value in (
            modifiers.get('statusBuildupRate') or {}
        ).items():
            if status not in armor_status_multipliers:
                continue
            multiplier = float(value or 1)
            if abs(multiplier - 1) <= 0.000000001:
                continue
            armor_status_multipliers[status] *= multiplier
            changed = True
            status_changed = True
            details.append(
                f'{str(status).replace("_", " ").title()} buildup '
                f'×{multiplier:g}'
            )
        if changed and name and name not in applied:
            applied.append(name)
        if changed and name:
            effect_details.append({
                'name': name,
                'source': source_type,
                'details': details,
                'affects_weapon_damage': damage_changed,
                'metric': (
                    'stance' if stance_changed and not damage_changed else
                    'status' if status_changed and not damage_changed else ''
                ),
            })

    talismans = [item for item in (build.get('talismans') or []) if item]
    for talisman in talismans:
        catalog = regulation.get('talismans', {}).get(talisman.get('name')) or {}
        apply_modifiers(
            talisman.get('name'), catalog.get('modifiers'), 'Talisman',
        )

    # Saved Tear names describe the prepared recipe. Their temporary effects
    # apply only when this combat preview explicitly marks the flask active.
    if physick_active:
        for tear_name in (build.get('tear_1_name'), build.get('tear_2_name')):
            tear = regulation.get('crystal_tears', {}).get(tear_name) or {}
            modifiers = dict(tear.get('modifiers') or {})
            if tear_name == 'Arcane-knot Crystal Tear':
                physick_arcane_flat += float(
                    (modifiers.get('statFlat') or {}).get('arcane') or 0
                )
            apply_modifiers(tear_name, modifiers, 'Physick')

    active_weapon_effects = []
    for effect in combat_effects:
        if effect['active'] and effect['supported']:
            if effect.get('stacking_scope') == 'weapon':
                active_weapon_effects.append(effect)
            else:
                apply_modifiers(
                    effect['name'], effect['modifiers'], effect['source'],
                )

    if game == 'err':
        fortune_name = str(build.get('fortune_name') or '')
        fortune = (
            regulation.get('fortune_calculation_contract', {})
            .get('main_fortunes', {}).get(fortune_name) or {}
        )
        apply_modifiers(fortune_name, fortune, 'Fortune')
        for rune in build.get('rune_inventory') or []:
            rune_stat = _parse_rune_stat(rune.get('effect'))
            copies = safe_int(rune.get('copies'), 0, 0, 99)
            if rune_stat and copies:
                stat, amount = rune_stat
                delta = amount * copies
                stat_flat[stat] = stat_flat.get(stat, 0) + delta
                label = str(rune.get('name') or 'Binding Rune')
                if label not in applied:
                    applied.append(label)
                effect_details.append({
                    'name': label,
                    'source': 'Binding Rune',
                    'details': [
                        f'{stat.title()} +{delta:g}',
                    ],
                    'affects_weapon_damage': stat in {
                        'strength', 'dexterity', 'intelligence', 'faith', 'arcane',
                    },
                })

    enkindle_by_slot = {}
    if game == 'err':
        enkindling = regulation.get('enkindling') or {}
        rarity_tiers = enkindling.get('rarity_tiers') or {}
        seen_passives = set()
        for slot in ('rh1', 'lh1', 'rh2', 'lh2', 'rh3', 'lh3'):
            affix_name = str((build.get('weapons') or {}).get(f'{slot}_enkindle_affix') or '')
            rarity = str((build.get('weapons') or {}).get(f'{slot}_enkindle_rarity') or 'common')
            slot_attack = {str(index): 1.0 for index in range(5)}
            max_tier = int(rarity_tiers.get(rarity, 1) or 1)
            for tier, effect in (enkindling.get('affixes', {}).get(affix_name) or {}).items():
                if safe_int(tier, 0, 0, 9) > max_tier or not isinstance(effect, dict):
                    continue
                effect_type = effect.get('type')
                dedupe_key = (affix_name, str(tier))
                if effect_type in {'stat_flat', 'stat_flat_multi'} and dedupe_key not in seen_passives:
                    seen_passives.add(dedupe_key)
                    values = (
                        {effect.get('stat'): effect.get('value')}
                        if effect_type == 'stat_flat' else effect.get('stats') or {}
                    )
                    for stat, value in values.items():
                        if stat in stats:
                            stat_flat[stat] = stat_flat.get(stat, 0) + float(value or 0)
                if effect_type == 'damage_mult':
                    damage_ids = {
                        'physical': ('0',), 'magic': ('1',), 'fire': ('2',),
                        'lightning': ('3',), 'holy': ('4',),
                        'all': ('0', '1', '2', '3', '4'),
                    }.get(effect.get('damage_type'), ())
                    for damage_id in damage_ids:
                        slot_attack[damage_id] *= float(effect.get('value') or 1)
            enkindle_by_slot[slot] = slot_attack
            if affix_name and (
                any(abs(value - 1) > 0.000000001 for value in slot_attack.values())
                or any(key[0] == affix_name for key in seen_passives)
            ):
                label = f'{affix_name} Enkindling ({rarity})'
                if label not in applied:
                    applied.append(label)
                enkindle_details = []
                enkindle_damage_names = {
                    '0': 'Physical', '1': 'Magic', '2': 'Fire',
                    '3': 'Lightning', '4': 'Holy',
                }
                for damage_type, value in slot_attack.items():
                    if abs(value - 1) <= 0.000000001:
                        continue
                    enkindle_details.append(
                        f'{enkindle_damage_names[damage_type]} damage '
                        f'×{value:g} on {slot.upper()}'
                    )
                if not enkindle_details:
                    enkindle_details.append('Deterministic attribute effect applied')
                effect_details.append({
                    'name': label,
                    'source': 'Enkindling',
                    'details': enkindle_details,
                    'affects_weapon_damage': bool(any(
                        abs(value - 1) > 0.000000001
                        for value in slot_attack.values()
                    )),
                })

    armor_catalog = regulation.get('armor') or {}
    armor_names = {
        _builder_name_key(name): name for name in armor_catalog
    }
    armor_pieces = []
    armor_damage_types = (
        ('physical',) if game != 'err' else ()
    ) + (
        'strike', 'slash', 'pierce',
        'magic', 'fire', 'lightning', 'holy',
    )
    armor_negation_remaining = {
        key: 1.0 for key in armor_damage_types
    }
    armor_resistances = {}
    armor_weight = 0.0
    armor_poise = 0.0
    defense_names = {
        'phy': 'physical', 'strike': 'strike', 'slash': 'slash',
        'pierce': 'pierce', 'mag': 'magic', 'fir': 'fire',
        'lit': 'lightning', 'hol': 'holy',
    }
    slot_names = {
        'helm': 'Head', 'chest': 'Chest',
        'gauntlet': 'Arms', 'leg': 'Legs',
    }

    def armor_passive_descriptions(passive):
        """Translate regulation fields into boss-page, player-facing copy."""
        modifiers = passive.get('modifiers') or {}
        descriptions = []
        damage_labels = {
            'physical': 'Physical', 'magic': 'Magic', 'fire': 'Fire',
            'lightning': 'Lightning', 'holy': 'Holy',
        }
        attack_values = (
            modifiers.get('pvp_attack_rate')
            if playstyle == 'pvp' else modifiers.get('pve_attack_rate')
        ) or {}
        for damage_type, value in attack_values.items():
            percent = (float(value or 1) - 1) * 100
            descriptions.append(
                f'{damage_labels.get(damage_type, damage_type.title())} '
                f'damage {percent:+g}% in {"PvP" if playstyle == "pvp" else "PvE"}'
            )
        if modifiers.get('poise_damage_rate') is not None:
            percent = (float(modifiers.get('poise_damage_rate') or 1) - 1) * 100
            descriptions.append(f'Stance damage {percent:+g}% with melee attacks')

        handled = bool(attack_values) or modifiers.get('poise_damage_rate') is not None
        if not handled:
            for description in passive.get('descriptions') or []:
                text = str(description or '').strip()
                if not text:
                    continue
                text = re.sub(
                    r'^When triggered:\s*', '', text,
                    flags=re.IGNORECASE,
                ).replace('pvE', 'PvE').replace('pvP', 'PvP')
                rate = re.search(r'\bx([0-9.]+)\b', text)
                if rate:
                    percent = (float(rate.group(1)) - 1) * 100
                    text = (
                        text[:rate.start()] + f'{percent:+g}%'
                        + text[rate.end():]
                    )
                descriptions.append(text)
        return descriptions

    for slot, selected in (build.get('armor') or {}).items():
        if not selected:
            continue
        selected_name = str((selected or {}).get('name') or '')
        canonical = armor_names.get(_builder_name_key(selected_name))
        catalog = armor_catalog.get(canonical) or {}
        name = canonical or selected_name
        weight = float(catalog.get('weight', (selected or {}).get('weight')) or 0)
        poise = float(catalog.get('poise', (selected or {}).get('poise')) or 0)
        armor_weight += weight
        armor_poise += poise
        piece_negation = {}
        for source_key, value in (catalog.get('defense') or {}).items():
            damage_type = defense_names.get(source_key, source_key)
            if damage_type not in armor_negation_remaining:
                continue
            amount = float(value or 0)
            piece_negation[damage_type] = amount
            armor_negation_remaining[damage_type] *= 1 - amount / 100
        piece_resistances = {}
        for resistance, value in (catalog.get('resistances') or {}).items():
            if resistance not in {'immunity', 'robustness', 'focus', 'vitality'}:
                continue
            amount = float(value or 0)
            piece_resistances[resistance] = amount
            armor_resistances[resistance] = (
                armor_resistances.get(resistance, 0) + amount
            )
        passive = catalog.get('passive') or {}
        passive_descriptions = armor_passive_descriptions(passive)
        sheet_passive_calculated = bool(
            passive.get('calculation_ready')
            and passive.get('sheet_modifiers')
        )
        if sheet_passive_calculated:
            apply_modifiers(name, passive.get('sheet_modifiers'), 'Armor')
        passive_modifiers = passive.get('modifiers') or {}
        condition_ids = set(passive.get('condition_state_ids') or [])
        generic_passive_calculated = False
        status_passive_calculated = False
        seen_combat_modifiers = set()
        # Resolve every linked effect, not just the primary resident effect.
        # Only unconditional, non-family-scoped effects belong in a generic
        # weapon hit. Spell, skill, jump, and other subcategory bonuses remain
        # visible until the selected attack supplies that exact category.
        for passive_effect in passive.get('effects') or []:
            if passive_effect.get('conditional'):
                continue
            effect_modifiers = passive_effect.get('modifiers') or {}
            signature = json.dumps(
                effect_modifiers, sort_keys=True, separators=(',', ':'),
            )
            if signature in seen_combat_modifiers:
                continue
            seen_combat_modifiers.add(signature)
            family_scoped = bool(
                effect_modifiers.get('magic_subcategories')
                or any(
                    ' for ' in str(description).casefold()
                    for description in passive_effect.get('descriptions') or []
                )
            )
            if not family_scoped:
                direct_attack = dict(
                    effect_modifiers.get('attack_rate') or {}
                )
                contextual_attack = (
                    effect_modifiers.get('pvp_attack_rate')
                    if playstyle == 'pvp'
                    else effect_modifiers.get('pve_attack_rate')
                ) or {}
                for damage_type, multiplier in contextual_attack.items():
                    direct_attack[damage_type] = (
                        float(direct_attack.get(damage_type, 1) or 1)
                        * float(multiplier or 1)
                    )
                physical_rate = effect_modifiers.get(
                    'physical_attack_power_rate'
                )
                if physical_rate is not None:
                    direct_attack['physical'] = (
                        float(direct_attack.get('physical', 1) or 1)
                        * float(physical_rate or 1)
                    )
                if direct_attack:
                    damage_ids = {
                        'physical': '0', 'magic': '1', 'fire': '2',
                        'lightning': '3', 'holy': '4',
                    }
                    mapped_attack = {
                        damage_ids[damage_type]: multiplier
                        for damage_type, multiplier in direct_attack.items()
                        if damage_type in damage_ids
                    }
                    if mapped_attack:
                        apply_modifiers(
                            name, {'attack': mapped_attack}, 'Armor',
                        )
                        generic_passive_calculated = True
            status_rates = (
                effect_modifiers.get('status_buildup_dealt_rate') or {}
            )
            calculated_status_details = []
            for status, multiplier in status_rates.items():
                if status not in armor_status_multipliers:
                    continue
                multiplier = float(multiplier or 1)
                armor_status_multipliers[status] *= multiplier
                calculated_status_details.append(
                    f'{str(status).replace("_", " ").title()} buildup '
                    f'×{multiplier:g}'
                )
            if calculated_status_details:
                status_passive_calculated = True
                if name not in applied:
                    applied.append(name)
                effect_details.append({
                    'name': name,
                    'source': 'Armor',
                    'details': calculated_status_details,
                    'affects_weapon_damage': False,
                    'metric': 'status',
                })
        # ERR states 30080/30085 are the right/left melee-attack gates used by
        # its armor-set passives. Apply their typed PvE/PvP attack rates only
        # to melee candidates; never leak them into bows or casting tools.
        role_passive_calculated = bool(
            game == 'err'
            and condition_ids
            and condition_ids.issubset({30080, 30085})
            and (
                passive_modifiers.get('pvp_attack_rate')
                if playstyle == 'pvp'
                else passive_modifiers.get('pve_attack_rate')
            )
        )
        if role_passive_calculated:
            armor_attack_values = (
                passive_modifiers.get('pvp_attack_rate')
                if playstyle == 'pvp'
                else passive_modifiers.get('pve_attack_rate')
            ) or {}
            damage_ids = {
                'physical': '0', 'magic': '1', 'fire': '2',
                'lightning': '3', 'holy': '4',
            }
            calculated_details = []
            for damage_type, value in armor_attack_values.items():
                damage_id = damage_ids.get(damage_type)
                if damage_id is None:
                    continue
                multiplier = float(value or 1)
                role_attack['melee'][damage_id] *= multiplier
                calculated_details.append(
                    f'{damage_type.title()} damage ×{multiplier:g} '
                    f'for melee attacks ({"PvP" if playstyle == "pvp" else "PvE"})'
                )
            if calculated_details:
                if name not in applied:
                    applied.append(name)
                effect_details.append({
                    'name': name,
                    'source': 'Armor',
                    'details': calculated_details,
                    'affects_weapon_damage': True,
                })
            else:
                role_passive_calculated = False
        ranged_passive_calculated = False
        seen_ranged_effects = set()
        for passive_effect in passive.get('effects') or []:
            effect_modifiers = passive_effect.get('modifiers') or {}
            categories = set(
                effect_modifiers.get('magic_subcategories') or []
            )
            if categories != {105}:
                continue
            attack_values = effect_modifiers.get('attack_rate') or {}
            signature = json.dumps(
                attack_values, sort_keys=True, separators=(',', ':'),
            )
            if not attack_values or signature in seen_ranged_effects:
                continue
            seen_ranged_effects.add(signature)
            damage_ids = {
                'physical': '0', 'magic': '1', 'fire': '2',
                'lightning': '3', 'holy': '4',
            }
            ranged_details = []
            for damage_type, value in attack_values.items():
                damage_id = damage_ids.get(damage_type)
                if damage_id is None:
                    continue
                multiplier = float(value or 1)
                role_attack['ranged'][damage_id] *= multiplier
                ranged_details.append(
                    f'{damage_type.title()} damage ×{multiplier:g} '
                    'for bow and crossbow attacks'
                )
            if ranged_details:
                ranged_passive_calculated = True
                if name not in applied:
                    applied.append(name)
                effect_details.append({
                    'name': name,
                    'source': 'Armor',
                    'details': ranged_details,
                    'affects_weapon_damage': True,
                })
        stance_passive_calculated = bool(
            game == 'err'
            and condition_ids
            and condition_ids.issubset({30080, 30085})
            and passive_modifiers.get('poise_damage_rate') is not None
        )
        if stance_passive_calculated:
            stance_multiplier = float(
                passive_modifiers.get('poise_damage_rate') or 1
            )
            role_stance['melee'] *= stance_multiplier
            if name not in applied:
                applied.append(name)
            effect_details.append({
                'name': name,
                'source': 'Armor',
                'details': [
                    f'Stance damage ×{stance_multiplier:g} for melee attacks',
                ],
                'affects_weapon_damage': False,
                'metric': 'stance',
            })
        passive_calculated = (
            sheet_passive_calculated or role_passive_calculated
            or stance_passive_calculated or generic_passive_calculated
            or status_passive_calculated or ranged_passive_calculated
        )
        armor_pieces.append({
            'slot': slot_names.get(slot, str(slot).title()),
            'name': name,
            'type': catalog.get('type') or str(slot),
            'weight': weight,
            'poise': poise,
            'damage_negation': piece_negation,
            'resistances': piece_resistances,
            'passive_descriptions': passive_descriptions,
            'passive_calculated': passive_calculated,
            'passive_state': (
                'active_stance' if stance_passive_calculated
                else 'included' if passive_calculated else 'unscored'
            ),
        })

    armor_summary = {
        'pieces': armor_pieces,
        'totals': {
            'equipped_pieces': len(armor_pieces),
            'weight': armor_weight,
            'poise': armor_poise,
            'damage_negation': {
                key: (1 - remaining) * 100
                for key, remaining in armor_negation_remaining.items()
            },
            'resistances': armor_resistances,
            'status_buildup_dealt_multipliers': {
                status: round(multiplier, 8)
                for status, multiplier in armor_status_multipliers.items()
                if abs(multiplier - 1) > 0.000000001
            },
        },
        'defense_boundary': (
            'These totals are armor-only damage negation. Character flat '
            'Defense is a separate level-and-attribute calculation and is '
            'not inferred from armor pieces.'
        ),
    }

    for stat, value in stat_flat.items():
        stats[stat] = min(99, max(1, int(stats[stat] + value)))

    # ERR applies Arcane's hidden global correction to every status-bearing
    # SpEffect. Make that consequence explicit in the effect audit instead of
    # presenting Arcane-knot as though it only changed a character-sheet stat.
    if game == 'err' and physick_arcane_flat:
        arcane_without_tear = min(
            99, max(1, int(stats['arcane'] - physick_arcane_flat)),
        )
        before_status = _err_arcane_status_multiplier(
            regulation, arcane_without_tear,
        )
        after_status = _err_arcane_status_multiplier(
            regulation, stats['arcane'],
        )
        if abs(after_status - before_status) > 0.000000001:
            for detail in effect_details:
                if detail.get('name') != 'Arcane-knot Crystal Tear':
                    continue
                detail.setdefault('details', []).append(
                    'ERR global status buildup '
                    f'×{after_status:.4g} (was ×{before_status:.4g})'
                )
                detail['affects_status_buildup'] = True
                break

    scadutree_level = safe_int(build.get('scadutree_level'), 0, 0, 20)
    scadutree_active = bool(scadutree_level and _boss_uses_scadutree(boss_key))
    if scadutree_active:
        scadutree_multiplier = _SCADUTREE_ATTACK_MULTIPLIERS[scadutree_level]
        for damage_type in attack:
            attack[damage_type] *= scadutree_multiplier
        applied.append(
            f'Scadutree Blessing {scadutree_level} (×{scadutree_multiplier:.3f})'
        )
        effect_details.append({
            'name': f'Scadutree Blessing {scadutree_level}',
            'source': 'Progression',
            'details': [f'All damage ×{scadutree_multiplier:.3f}'],
            'affects_weapon_damage': True,
        })

    weapons = build.get('weapons') or {}
    weapon_names = _regulation_weapon_name_map(regulation, game)
    weights = {}
    resolved_variants = {}
    for slot in ('rh1', 'lh1', 'rh2', 'lh2', 'rh3', 'lh3'):
        selected = weapons.get(slot) or {}
        canonical = weapon_names.get(_builder_name_key(selected.get('name')))
        variants = regulation.get('weapons', {}).get(canonical) or {}
        affinity = str(weapons.get(f'{slot}_affinity') or 'Standard')
        variant = variants.get(affinity) or variants.get('Standard') or (
            next(iter(variants.values())) if variants else {}
        )
        resolved_variants[slot] = variant
        weights[slot] = float(variant.get('weight') or 0)

    equipped_seals = []
    for slot, variant in resolved_variants.items():
        if not variant.get('incantation_tool'):
            continue
        level = safe_int(
            weapons.get(f'{slot}_upgrade_level'), 0, 0,
            int(variant.get('max_upgrade') or 25),
        )
        scaling = _faith_only_incantation_scaling(
            regulation, variant, stats, level,
        )
        if scaling is not None:
            equipped_seals.append((scaling, slot, weapons.get(slot) or {}))
    equipped_seals.sort(key=lambda row: (-row[0], row[1]))

    talisman_weight = sum(float(item.get('weight') or 0) for item in talismans)
    per_slot = {}
    for slot in ('rh1', 'lh1', 'rh2', 'lh2', 'rh3', 'lh3'):
        slot_attack = dict(attack)
        slot_flat_attack = {}
        slot_status_additions = {}
        slot_stance_addition = 0
        for damage_type, value in enkindle_by_slot.get(slot, {}).items():
            slot_attack[damage_type] *= value
        for effect in active_weapon_effects:
            if effect.get('target_slot') != slot:
                continue
            modifiers = effect.get('modifiers') or {}
            attack_values = (
                modifiers.get('attackPvp')
                if playstyle == 'pvp' else modifiers.get('attackPve')
            ) or modifiers.get('attack') or {}
            coating = modifiers.get('weaponCoating') or {}
            coefficient = float(
                coating.get('faith_only_incantation_coefficient') or 0
            )
            if coating and equipped_seals and int(stats.get('faith') or 1) >= 19:
                for damage_type, value in attack_values.items():
                    if str(damage_type) in slot_attack:
                        slot_attack[str(damage_type)] *= float(value or 1)
                seal_scaling, seal_slot, seal = equipped_seals[0]
                damage_type = str(coating.get('damage_type') or '2')
                addition = int(seal_scaling * coefficient + 0.000000001)
                slot_flat_attack[damage_type] = (
                    slot_flat_attack.get(damage_type, 0) + addition
                )
                status_rate = (
                    _err_arcane_status_multiplier(
                        regulation, int(stats.get('arcane') or 1),
                    )
                    if coating.get('status_uses_err_arcane_correction') else 1
                )
                for status, value in (coating.get('on_hit_status') or {}).items():
                    slot_status_additions[status] = int(
                        float(value or 0) * status_rate + 0.5
                    )
                slot_stance_addition += float(coating.get('on_hit_stance') or 0)
                if effect['name'] not in applied:
                    applied.append(effect['name'])
                effect_details.append({
                    'name': effect['name'],
                    'source': effect['source'],
                    'details': [
                        f'{addition} Fire attack from {seal_scaling} Faith-only '
                        f'incantation scaling using {seal.get("name") or seal_slot.upper()}',
                        f'Fire damage ×{float(attack_values.get("2", 1)):g}',
                        f'{slot_status_additions.get("madness", 0)} Madness buildup per connected hit',
                        f'{slot_stance_addition:g} stance damage per connected hit',
                        'Cast event: 175 base Madness and 25 stance damage, separate from weapon hits',
                    ],
                    'affects_weapon_damage': True,
                })
            elif not coating:
                for damage_type, value in attack_values.items():
                    if str(damage_type) in slot_attack:
                        slot_attack[str(damage_type)] *= float(value or 1)
        if game == 'err':
            hand = slot[:2]
            opposite = 'lh' if hand == 'rh' else 'rh'
            same_other = max(
                (weights.get(f'{hand}{index}', 0) for index in (1, 2, 3)
                 if f'{hand}{index}' != slot), default=0,
            )
            opposite_weight = max(
                (weights.get(f'{opposite}{index}', 0) for index in (1, 2, 3)),
                default=0,
            )
            load_mode, load_fixed, load_other = (
                'max', armor_weight + opposite_weight, same_other,
            )
        else:
            other_weapon_weight = sum(
                weight for key, weight in weights.items() if key != slot
            )
            load_mode, load_fixed, load_other = (
                'add', armor_weight + talisman_weight + other_weapon_weight, 0,
            )
        per_slot[slot] = {
            'attack': slot_attack,
            'flat_attack': slot_flat_attack,
            'status_additions': slot_status_additions,
            'status_multipliers': dict(armor_status_multipliers),
            'stance_addition': slot_stance_addition,
            'physical_curve': physical_curve,
            'elemental_curve': elemental_curve,
            'load_mode': load_mode,
            'load_fixed': load_fixed,
            'load_other': load_other,
        }

    boundaries = []
    unscored_armor_passives = sum(
        bool(piece['passive_descriptions']) and not piece['passive_calculated']
        for piece in armor_pieces
    )
    if unscored_armor_passives:
        boundaries.append(
            f'{unscored_armor_passives} equipped armor passive(s) are visible '
            'but not added to generic weapon damage because their extracted '
            'scope is conditional or limited to a specific attack family.'
        )
    if game == 'err' and build.get('minor_fortune_name'):
        boundaries.append('Minor Fortune effects are conditional and are not treated as permanent attack power.')
    selected_tears = [
        name for name in (build.get('tear_1_name'), build.get('tear_2_name'))
        if name
    ]
    physick_preview = []
    for tear_name in selected_tears:
        tear = regulation.get('crystal_tears', {}).get(tear_name) or {}
        physick_preview.append({
            'name': tear_name,
            'effects': list(tear.get('regulation_effects') or []),
            'calculation_ready': bool(
                tear.get('calculation_ready') and tear.get('modifiers')
            ),
        })
    if selected_tears and not physick_active:
        boundaries.append(
            'The Physick recipe is equipped but inactive; consume/activate the '
            'flask in the combat preview to include its temporary effects.'
        )
    coverage = [
        'Weapons: exact saved affinity and upgrade level',
        (
            f'Armor: {len(armor_pieces)} pieces; weight, poise, combined '
            'negation, resistances, and applicable direct damage/status '
            'modifiers included'
        ),
        f'Talismans: {len(talismans)} equipped; deterministic stats, typed attack, and weight effects included',
        (
            f'Physick: {len(selected_tears)} selected tear(s); flask active, supported effects included'
            if selected_tears and physick_active else
            f'Physick: {len(selected_tears)} selected tear(s); flask inactive, effects not included'
            if selected_tears else 'Physick: no tears selected'
        ),
        (
            f'Scadutree: level {scadutree_level} applied for this Shadow Realm boss'
            if scadutree_active else
            f'Scadutree: level {scadutree_level} saved but inactive for this base-game boss'
            if scadutree_level else 'Scadutree: level 0'
        ),
    ]
    if game == 'err':
        coverage.extend((
            'Fortune: deterministic attribute/resource effects included; conditional Minor Fortune effects excluded',
            'Binding Runes: deterministic attribute effects included; resource-only effects do not alter weapon damage',
            'Enkindling: deterministic weapon-slot stats and typed attack effects included',
        ))
    return {
        'stats': stats,
        'per_slot': per_slot,
        'role_attack': role_attack,
        'role_stance': role_stance,
        'applied': applied,
        'effects': effect_details,
        'armor': armor_summary,
        'scadutree_level': scadutree_level,
        'scadutree_active': scadutree_active,
        'physick_active': bool(physick_active and selected_tears),
        'physick_tears': selected_tears,
        'physick_preview': physick_preview,
        'combat_effects': combat_effects,
        'combat_state': {
            'incoming_damage_multiplier': round(
                incoming_damage_multiplier, 6,
            ),
            'incoming_damage_reduction_percent': round((
                1 - incoming_damage_multiplier
            ) * 100, 6),
            'stamina_recovery_flat': round(stamina_recovery_flat, 6),
            'stamina_damage_multiplier': round(
                stamina_damage_multiplier, 6,
            ),
            'fp_consumption_rates': {
                key: round(value, 6)
                for key, value in fp_consumption_rates.items()
            },
            'hp_regen_percent': round(hp_regen_percent, 8),
            'hp_regen_flat': round(hp_regen_flat, 6),
            'hp_regen_interval': round(hp_regen_interval, 6),
        },
        'boundaries': boundaries,
        'coverage': coverage,
        'scope': 'deterministic full-build inputs only',
    }

def _soulslike_aow_regulation():
    """Exact EquipParamGem compatibility and SwordArtsParam FP costs."""
    with _SOULSLIKE_AOW_REGULATION_PATH.open(encoding='utf-8') as source:
        payload = json.load(source)
    from .err_combat_release import apply_aow
    return apply_aow(payload)


@lru_cache(maxsize=1)
def _err_supplemental():
    """Load acquisition, class-menu, and boss-area evidence for ERR 2.3.5.0."""
    with _ERR_SUPPLEMENTAL_PATH.open(encoding='utf-8') as source:
        payload = json.load(source)
    if payload.get('regulation_version') != '2.3.5.0':
        raise RuntimeError('ERR supplemental data does not match the active release')
    return payload

def _normalize_aow_name(name):
    value = unicodedata.normalize('NFKC', str(name or '')).strip()
    if value.casefold().startswith('ash of war:'):
        value = value.split(':', 1)[1].strip()
    return value.casefold().replace('\u2019', "'")

def _aow_regulation_entries(game):
    game_key = 'err' if game == 'err' else 'elden_ring'
    ashes = _soulslike_aow_regulation()['games'][game_key]['ashes']
    return {_normalize_aow_name(name): (name, values) for name, values in ashes.items()}

def _builder_name_key(value):
    """Normalize public/Paramdex punctuation without changing stored names."""
    value = unicodedata.normalize('NFKD', value or '')
    return ''.join(
        character for character in value
        if not unicodedata.combining(character)
    ).casefold().replace('’', "'").strip()


def _regulation_weapon_name_map(regulation, game):
    names = {
        _builder_name_key(name): name
        for name in regulation.get('weapons', {})
    }
    if game == 'err' and 'Erdsteel Dagger' in regulation.get('weapons', {}):
        names[_builder_name_key('Brass Dagger')] = 'Erdsteel Dagger'
    return names


def _err_player_style_status_resistance(
    source, correction_ids=None, curves=None,
):
    """Resolve a player-style NPC's initial status thresholds.

    ERR uses separate CalcCorrectGraph rows for the Soul Level and governing
    attribute portions of each player resistance.  Equipment resistance points
    are then added to those two regulation-derived values.  The builder release
    stores CalcCorrectGraph outputs as ratios, hence the conversion back to
    game points here.
    """
    if not isinstance(source, dict):
        return None
    stats = source.get('stats') or {}
    inputs = source.get('status_resistance_inputs') or {}
    level = safe_int(source.get('level'), 0, 0, 713)
    if not level or not isinstance(stats, dict) or not isinstance(inputs, dict):
        return None
    curves = curves or (_err_builder_regulation().get('curves') or {})
    resolved = {}
    for status, (level_curve_id, stat_curve_id, stat, default_correct_id) in (
        _ERR_PLAYER_STATUS_CURVES.items()
    ):
        level_curve = curves.get(level_curve_id) or []
        stat_curve = curves.get(stat_curve_id) or []
        stat_value = safe_int(stats.get(stat), 0, 0, 99)
        if not level_curve or not stat_curve or status not in inputs:
            return None
        level_index = min(level, len(level_curve) - 1)
        stat_index = min(stat_value, len(stat_curve) - 1)
        threshold = int(
            (100 * float(level_curve[level_index]))
            + (100 * float(stat_curve[stat_index]))
            + float(inputs[status])
            + 0.000000001
        )
        existing = (correction_ids or {}).get(status) or {}
        resolved[status] = {
            'base_threshold': threshold,
            'correction_param_id': int(
                existing.get('correction_param_id') or default_correct_id
            ),
            'immune': False,
        }
    return resolved


def _apply_err_player_style_status_resistance(profile, curves=None):
    """Fill only status data supported by a verified player-style identity."""
    profile_type = profile.get('profile_type')
    if profile_type == 'static_player_style':
        resolved = _err_player_style_status_resistance(
            profile.get('player_style_source'),
            profile.get('status_resistance'),
            curves,
        )
        if resolved:
            profile['status_resistance'] = resolved
            profile['status_resistance_verified'] = True
            profile['status_resistance_calculation'] = {
                'scope': 'initial_player_style_proc_threshold',
                'formula': 'soul_level_curve + governing_stat_curve + equipment',
                'regulation_version': _SOULSLIKE_BOSS_REGULATION_VERSIONS['err'],
                'source_profile_version': '2.3.4.1',
                'source_archive_sha256': _ERR_BOSS_PROC_V3_SOURCE_SHA256,
            }
    elif profile_type == 'multi_component_player_style':
        for component in profile.get('player_style_components') or []:
            resolved = _err_player_style_status_resistance(
                component, curves=curves,
            )
            if resolved:
                component['status_resistance'] = resolved
                component['status_resistance_verified'] = True

def _merge_soulslike_boss_phases(payload):
    """Merge the sanitized, version-pinned phase release game by game."""
    if not _SOULSLIKE_BOSS_PHASES_PATH.exists():
        return
    with _SOULSLIKE_BOSS_PHASES_PATH.open(encoding='utf-8') as source:
        phases = json.load(source)
    if (
        phases.get('schema') != 'questlog.soulslike.boss_phases.v1'
        or phases.get('source_archive_sha256')
        != _SOULSLIKE_BOSS_PHASES_SOURCE_SHA256
        or set(phases.get('games') or {}) != set(_SOULSLIKE_BOSS_PHASE_RELEASES)
    ):
        raise ValueError('invalid Soulslike boss phase release')
    allowed_fields = {
        'phase_presentation', 'phase_contract_status',
        'phase_health_model', 'phase_sequence',
        'phase_behavior_thresholds', 'phase_behavior_percentages',
        'encounter_components',
        'encounter_roster', 'default_phase', 'phase_profiles',
    }
    for game_key, expected in _SOULSLIKE_BOSS_PHASE_RELEASES.items():
        game_release = phases['games'].get(game_key) or {}
        profiles = game_release.get('bosses') or {}
        if (
            game_release.get('game_version') != expected['game_version']
            or game_release.get('catalog_bosses') != expected['catalog']
            or game_release.get('event_linked_bosses') != expected['linked']
            or len(profiles) != expected['linked']
        ):
            raise ValueError(f'invalid {game_key} boss phase release metadata')
        target_profiles = (payload.get('games', {}).get(game_key) or {}).get(
            'bosses'
        )
        if not isinstance(target_profiles, dict):
            raise ValueError(f'missing {game_key} boss combat profiles')
        missing = set(profiles) - set(target_profiles)
        if missing:
            raise ValueError(
                f'{game_key} phase profiles have no matching bosses: '
                f'{sorted(missing)}'
            )
        for profile_key, phase_release in profiles.items():
            if not isinstance(phase_release, dict):
                raise ValueError(f'invalid phase profile: {game_key}/{profile_key}')
            if phase_release.get('phase_presentation') == 'selectable_phase_cards':
                resolved = phase_release.get('phase_profiles')
                # Asimi remains sourced from its independently verified,
                # complete encounter override; this file adds its presentation
                # contract without replacing those combat rows.
                if not resolved and not (
                    game_key == 'err' and profile_key.startswith('Asimi,')
                ):
                    raise ValueError(
                        f'unresolved selectable phase profile: '
                        f'{game_key}/{profile_key}'
                    )
            target = target_profiles[profile_key]
            for field in allowed_fields:
                if field in phase_release:
                    target[field] = deepcopy(phase_release[field])


def _soulslike_boss_combat():
    """Load version-pinned boss combat profiles when an export is available.

    Boss rows are deliberately kept separate from the location/tier catalog.
    This prevents a convenient but unsafe fallback from an older regulation
    from being presented as current ER or ERR combat data.
    """
    if not _SOULSLIKE_BOSS_COMBAT_PATH.exists():
        return {'schema_version': 1, 'games': {}}
    try:
        with _SOULSLIKE_BOSS_COMBAT_PATH.open(encoding='utf-8') as source:
            payload = json.load(source)
    except (OSError, ValueError, TypeError):
        logger.exception('Could not load Soulslike boss combat data')
        return {'schema_version': 1, 'games': {}}
    if not isinstance(payload, dict) or not isinstance(payload.get('games'), dict):
        logger.error('Soulslike boss combat data has an invalid top-level schema')
        return {'schema_version': 1, 'games': {}}
    if _SOULSLIKE_BOSS_COMBAT_OVERRIDES_PATH.exists():
        try:
            with _SOULSLIKE_BOSS_COMBAT_OVERRIDES_PATH.open(encoding='utf-8') as source:
                overrides = json.load(source)
            for game_key, game_override in overrides.get('games', {}).items():
                if not isinstance(game_override, dict):
                    continue
                target = payload['games'].get(game_key)
                if not isinstance(target, dict):
                    continue
                # A boss export may be carried forward only after a checked-in
                # regulation diff proves that none of its source rows changed.
                # Keep this explicit and narrowly allowlisted: arbitrary
                # override metadata must never replace the source dataset.
                for field in ('regulation_version', 'verification'):
                    if field in game_override:
                        target[field] = deepcopy(game_override[field])
                profiles = game_override.get('bosses') or {}
                if isinstance(profiles, dict):
                    target_profiles = target.setdefault('bosses', {})
                    for profile_key, profile_override in profiles.items():
                        current = target_profiles.get(profile_key)
                        if isinstance(current, dict) and isinstance(
                            profile_override, dict
                        ):
                            current.update(deepcopy(profile_override))
                        else:
                            target_profiles[profile_key] = deepcopy(
                                profile_override
                            )
        except (OSError, ValueError, TypeError):
            logger.exception('Could not load Soulslike boss combat corrections')
    try:
        _merge_soulslike_boss_phases(payload)
    except (OSError, ValueError, TypeError, KeyError):
        # Fail the phase addition closed while preserving the base boss data.
        logger.exception('Could not load Soulslike boss phase data')
    if _ERR_PLAYER_STYLE_BOSS_PROFILES_PATH.exists():
        try:
            with _ERR_PLAYER_STYLE_BOSS_PROFILES_PATH.open(
                encoding='utf-8'
            ) as source:
                player_styles = json.load(source)
            if (
                player_styles.get('game') != 'err'
                or player_styles.get('regulation_version') not in {
                    _SOULSLIKE_BOSS_REGULATION_VERSIONS['err'], '2.3.6.3',
                }
                or not isinstance(player_styles.get('bosses'), dict)
            ):
                raise ValueError('invalid ERR player-style profile release')
            target_profiles = payload['games']['err'].setdefault('bosses', {})
            status_curves = _err_builder_regulation().get('curves') or {}
            for profile_key, profile_override in player_styles['bosses'].items():
                current = target_profiles.get(profile_key)
                if not isinstance(current, dict):
                    logger.error(
                        'ERR player-style profile has no base boss: %s',
                        profile_key,
                    )
                    continue
                current.update(deepcopy(profile_override))
                _apply_err_player_style_status_resistance(
                    current, status_curves,
                )
        except (OSError, ValueError, TypeError, KeyError):
            logger.exception('Could not load ERR player-style boss profiles')
    return apply_boss_release(payload)

def _boss_combat_key(game, mode):
    return 'err' if mode == 'err' else 'elden_ring'


def _boss_combat_profile_complete(profile):
    """Separate complete encounter values from unresolved character profiles.

    Some ERR bosses are player-style characters.  Their NpcParam rows contain
    sentinel stance and zero base values, while the actual encounter applies
    character/area scaling elsewhere.  Those raw zeroes are sourced data, but
    they are not a verified claim that every defense and status threshold is
    zero.
    """
    if not isinstance(profile, dict):
        return False
    if profile.get('scope') == 'player_style_source_profile' and not all(
        profile.get(field) is True for field in (
            'damage_negation_verified', 'flat_defense_verified',
            'stance_verified', 'status_resistance_verified',
        )
    ):
        return False
    negations = profile.get('damage_negation') or {}
    statuses = profile.get('status_resistance') or {}
    try:
        stance = float(profile.get('stance'))
    except (TypeError, ValueError):
        stance = None
    damage_values = []
    for value in negations.values() if isinstance(negations, dict) else ():
        try:
            damage_values.append(float(value))
        except (TypeError, ValueError):
            pass
    threshold_values = []
    for value in statuses.values() if isinstance(statuses, dict) else ():
        raw = value.get('base_threshold') if isinstance(value, dict) else value
        try:
            threshold_values.append(float(raw))
        except (TypeError, ValueError):
            pass
    unresolved_character_profile = (
        stance is not None and stance >= 999
        and damage_values and all(value == 0 for value in damage_values)
        and threshold_values and all(value == 0 for value in threshold_values)
    )
    return not unresolved_character_profile

def _boss_combat_profiles(game, mode, bosses):
    """Attach only combat rows from the exact active regulation version."""
    game_key = _boss_combat_key(game, mode)
    expected_version = _SOULSLIKE_BOSS_REGULATION_VERSIONS[game_key]
    game_data = _soulslike_boss_combat().get('games', {}).get(game_key, {})
    supplied_version = str(game_data.get('regulation_version') or '')
    raw_profiles = game_data.get('bosses') or {}
    version_matches = supplied_version == expected_version

    profiles_by_name = {}
    if version_matches and isinstance(raw_profiles, dict):
        for profile_key, profile in raw_profiles.items():
            if not isinstance(profile, dict):
                continue
            name_key = _builder_name_key(profile.get('name') or profile_key)
            if name_key:
                profiles_by_name.setdefault(name_key, []).append(profile)
    catalog_name_counts = {}
    for boss in bosses:
        name_key = _builder_name_key(boss.get('name'))
        catalog_name_counts[name_key] = catalog_name_counts.get(name_key, 0) + 1

    enriched = []
    coverage = 0
    complete_coverage = 0
    for boss in bosses:
        result = dict(boss)
        profile = None
        if version_matches and isinstance(raw_profiles, dict):
            for profile_key in boss_profile_key_candidates(boss.get('key')):
                candidate = raw_profiles.get(profile_key)
                if isinstance(candidate, dict):
                    profile = candidate
                    break
            if profile is None:
                name_key = _builder_name_key(boss.get('name'))
                candidates = profiles_by_name.get(name_key, [])
                if catalog_name_counts.get(name_key) == 1 and len(candidates) == 1:
                    profile = candidates[0]
        if profile is not None:
            result['combat'] = deepcopy(profile)
            result['combat_verified'] = True
            result['combat_profile_complete'] = _boss_combat_profile_complete(
                profile
            )
            result['combat_profile_scope'] = (
                'complete' if result['combat_profile_complete'] else 'base_only'
            )
            if not result['combat_profile_complete']:
                result['combat_note'] = profile.get('combat_note') or (
                    'Raw NPC base profile only; encounter character and area '
                    'scaling are still required.'
                )
            else:
                complete_coverage += 1
            coverage += 1
        else:
            result['combat'] = None
            result['combat_verified'] = False
            result['combat_profile_complete'] = False
            result['combat_profile_scope'] = 'unavailable'
        enriched.append(result)

    if coverage:
        status = 'verified' if complete_coverage == len(enriched) else 'partial'
        base_only = coverage - complete_coverage
        message = (
            f'{complete_coverage} of {len(enriched)} encounters have complete '
            f'base combat profiles for '
            f'{game_key.replace("_", " ").title()} {expected_version}. '
            + (
                f'{base_only} player-style encounters retain regulation-sourced '
                'base profiles but still require character or area scaling. '
                if base_only else ''
            )
            + 'Unresolved zeroes are not presented as boss weaknesses.'
        )
    elif supplied_version and not version_matches:
        status = 'version_mismatch'
        message = (
            f'Combat values are hidden because the supplied version '
            f'({supplied_version}) does not match the active game version '
            f'({expected_version}).'
        )
    else:
        status = 'awaiting_export'
        message = (
            f'Locations and encounter tiers are available. Base combat values '
            f'will appear after the remaining {expected_version} bosses can be '
            'matched to their game-data identities with confidence.'
        )
    return enriched, {
        'status': status,
        'coverage': coverage,
        'complete_coverage': complete_coverage,
        'base_only': coverage - complete_coverage,
        'total': len(enriched),
        'regulation_version': expected_version,
        'source': game_data.get('source') or '',
        'message': message,
        'required_exports': list(_SOULSLIKE_BOSS_REQUIRED_EXPORTS),
    }

_BOSS_DAMAGE_KEYS = {
    '0': 'physical',
    '1': 'magic',
    '2': 'fire',
    '3': 'lightning',
    '4': 'holy',
}

# EquipParamWeapon weapon-type ids are stable schema identifiers.  The
# available ids are still discovered from each game's own regulation below;
# this table only supplies player-facing labels for those ids.
_BOSS_WEAPON_TYPE_LABELS = {
    1: 'Dagger', 3: 'Straight Sword', 5: 'Greatsword',
    7: 'Colossal Sword', 9: 'Curved Sword', 11: 'Curved Greatsword',
    13: 'Katana', 14: 'Twinblade', 15: 'Thrusting Sword',
    16: 'Heavy Thrusting Sword', 17: 'Axe', 19: 'Greataxe',
    21: 'Hammer', 23: 'Great Hammer', 24: 'Flail', 25: 'Spear',
    27: 'Dual Catalyst', 28: 'Great Spear', 29: 'Halberd',
    31: 'Reaper', 33: 'Unarmed', 35: 'Fist', 37: 'Claw', 39: 'Whip',
    41: 'Colossal Weapon', 50: 'Light Bow', 51: 'Bow', 53: 'Greatbow',
    55: 'Crossbow', 56: 'Ballista', 57: 'Glintstone Staff',
    59: 'Dual Catalyst', 61: 'Sacred Seal', 65: 'Small Shield',
    67: 'Medium Shield', 69: 'Greatshield', 81: 'Torch',
    83: 'Hand-to-Hand Art', 84: 'Perfume Bottle',
    85: 'Thrusting Shield', 86: 'Throwing Blade',
    87: 'Backhand Blade', 88: 'Light Greatsword',
    89: 'Great Katana', 90: 'Beast Claw',
}


def _boss_weapon_type_choices(game, weapon_scope='all'):
    """Discover selectable weapon families from one version-pinned game."""
    regulation = (
        _err_builder_regulation()
        if game == 'err' else _vanilla_builder_regulation()
    )
    identifiers = set()
    for variants in regulation.get('weapons', {}).values():
        for variant in variants.values():
            if (
                weapon_scope == 'all'
                or variant.get('weapon_role') == weapon_scope
            ):
                identifier = safe_int(variant.get('weapon_type_id'), None)
                if identifier is not None:
                    identifiers.add(identifier)
    return [
        {
            'value': str(identifier),
            'label': _BOSS_WEAPON_TYPE_LABELS.get(
                identifier, f'Weapon type {identifier}',
            ),
        }
        for identifier in sorted(
            identifiers,
            key=lambda value: (
                _BOSS_WEAPON_TYPE_LABELS.get(
                    value, f'Weapon type {value}',
                ).casefold(),
                value,
            ),
        )
    ]

def _boss_combat_profile(game, mode, boss_key):
    """Return one exact, version-compatible boss profile by stable key."""
    boss_key = canonical_boss_key(boss_key)
    game_key = _boss_combat_key(game, mode)
    expected_version = _SOULSLIKE_BOSS_REGULATION_VERSIONS[game_key]
    game_data = _soulslike_boss_combat().get('games', {}).get(game_key, {})
    if str(game_data.get('regulation_version') or '') != expected_version:
        return None
    profiles = game_data.get('bosses') or {}
    for profile_key in boss_profile_key_candidates(boss_key):
        profile = profiles.get(profile_key)
        if isinstance(profile, dict):
            return deepcopy(profile)
    normalized = _builder_name_key(boss_key)
    matches = [
        value for key, value in profiles.items()
        if _builder_name_key(key) == normalized and isinstance(value, dict)
    ]
    return deepcopy(matches[0]) if len(matches) == 1 else None


def _select_boss_phase(profile, requested_phase=''):
    """Select one verified phase without blending incompatible combat rows."""
    result = deepcopy(profile)
    phases = result.get('phase_profiles') or {}
    if not isinstance(phases, dict) or not phases:
        return result
    selected_key = str(requested_phase or '').strip()
    if selected_key not in phases:
        selected_key = str(result.get('default_phase') or '')
    if selected_key not in phases:
        selected_key = next(iter(phases))
    selected = deepcopy(phases[selected_key])
    for field in (
        'base_defense', 'conditional_regeneration', 'damage_negation',
        'npc_param_id', 'resident_sp_effect_ids', 'stamina', 'stance',
        'stance_recovery', 'status_resistance', 'area_scaling',
    ):
        if field in selected:
            result[field] = deepcopy(selected[field])
    result['selected_phase_key'] = selected_key
    result['selected_phase'] = selected
    phase_base_hp = selected.get('base_hp')
    phase_area_scaled_hp = selected.get(
        'area_scaled_hp', selected.get('displayed_max_hp'),
    )
    if phase_base_hp is not None:
        result['hp'] = phase_base_hp
        result['base_npc_hp'] = phase_base_hp
    area_scaling = deepcopy(result.get('area_scaling') or {})
    if phase_area_scaled_hp is not None:
        area_scaling['area_scaled_hp'] = phase_area_scaled_hp
    result['area_scaling'] = area_scaling
    result['phase_base_hp'] = phase_base_hp
    result['phase_area_scaled_hp'] = phase_area_scaled_hp
    result['phase_displayed_max_hp'] = selected.get('displayed_max_hp')
    result['phase_effective_damage'] = selected.get('effective_damage')
    regeneration = selected.get('conditional_regeneration') or {}
    regeneration_rate = float(
        regeneration.get('maximum_hp_rate_per_tick') or 0
    )
    result['conditional_regeneration_rate_percent'] = round(
        regeneration_rate * 100, 3,
    )
    result['conditional_regeneration_hp_per_tick'] = (
        int(round(float(phase_area_scaled_hp) * regeneration_rate))
        if phase_area_scaled_hp is not None and regeneration_rate > 0
        else None
    )
    phase_sequence = result.get('phase_sequence') or []
    result['phase_options'] = []
    for index, (key, value) in enumerate(phases.items()):
        if not isinstance(value, dict):
            continue
        sequence = (
            phase_sequence[index]
            if index < len(phase_sequence)
            and isinstance(phase_sequence[index], dict)
            else {}
        )
        result['phase_options'].append({
            'key': key,
            'label': value.get('label') or value.get('name') or key,
            'selected': key == selected_key,
            'base_hp': value.get('base_hp'),
            'area_scaled_hp': value.get(
                'area_scaled_hp', value.get('displayed_max_hp'),
            ),
            'displayed_max_hp': value.get('displayed_max_hp'),
            'effective_damage': value.get('effective_damage'),
            'transition_ratio': value.get('transition_ratio'),
            'transition_percent': (
                value.get('transition_percent')
                if value.get('transition_percent') is not None
                else sequence.get('begins_at_percent')
            ),
        })
    return result

def _boss_affinity_choices(game, weapon_scope='all'):
    """Return the regulation affinities available for one weapon role."""
    regulation = (
        _err_builder_regulation()
        if game == 'err' else _vanilla_builder_regulation()
    )
    choices = set()
    for variants in regulation.get('weapons', {}).values():
        for affinity, variant in variants.items():
            if (
                weapon_scope == 'all'
                or variant.get('weapon_role') == weapon_scope
            ):
                choices.add(str(affinity))
    preferred = {
        name.casefold(): index for index, name in enumerate((
            'Standard', 'Heavy', 'Keen', 'Quality', 'Fire', 'Fell',
            'Flame Art', 'Lightning', 'Sacred', 'Magic', 'Cold',
            'Poison', 'Blood', 'Occult', 'Bolt', 'Soporific', 'Frenzied',
            'Magma', 'Rotten', 'Cursed', 'Night', 'Gravitational',
            'Blessed', 'Bestial', 'Fated',
        ))
    }
    return sorted(choices, key=lambda name: (
        preferred.get(name.casefold(), len(preferred)), name.casefold(),
    ))

def _boss_affinity_scope(game, weapon_scope, requested, strict=False):
    """Resolve a user affinity without ever accepting an unknown value."""
    value = str(requested or 'best')[:64].strip()
    if not value or value.casefold() == 'best':
        return 'best'
    choices = _boss_affinity_choices(game, weapon_scope)
    canonical = {
        choice.casefold(): choice for choice in choices
    }.get(value.casefold())
    if canonical:
        return canonical
    if strict:
        return None
    return 'best'


def _elden_ring_117_defense_multiplier(attack_power, defense):
    """ER 1.17's per-channel defense curve at the supplied motion value."""
    attack_power = max(0.0, float(attack_power or 0))
    defense = max(0.0, float(defense or 0))
    if attack_power <= 0:
        return 0.0
    if defense <= 0:
        return 1.0
    ratio = attack_power / defense
    if ratio < 0.125:
        return 0.1
    if ratio < 1.0:
        return 0.1 + ((ratio - 0.125) ** 2 / 2.552)
    if ratio < 2.5:
        return 0.7 - ((2.5 - ratio) ** 2 / 7.5)
    if ratio < 8.0:
        return 0.9 - ((8.0 - ratio) ** 2 / 151.25)
    return 0.9


def _err_2332_defense_multiplier(attack_power, defense):
    """ERR 2.3.5.0's per-channel defense curve at the supplied motion value.

    ERR retains Elden Ring's executable defense curve, but this deliberately
    separate entry point prevents an ER regulation value from entering an ERR
    score. The caller supplies only ERR 2.3.5.0 attack and NPC defense data.
    """
    attack_power = max(0.0, float(attack_power or 0))
    defense = max(0.0, float(defense or 0))
    if attack_power <= 0:
        return 0.0
    if defense <= 0:
        return 1.0
    ratio = attack_power / defense
    if ratio < 0.125:
        return 0.1
    if ratio < 1.0:
        return 0.1 + ((ratio - 0.125) ** 2 / 2.552)
    if ratio < 2.5:
        return 0.7 - ((2.5 - ratio) ** 2 / 7.5)
    if ratio < 8.0:
        return 0.9 - ((8.0 - ratio) ** 2 / 151.25)
    return 0.9


def _boss_normalized_channel_damage(game, attack_power, defense, negation):
    """Score one channel as a 100-motion hit with game-pinned inputs."""
    multiplier = (
        _err_2332_defense_multiplier(attack_power, defense)
        if game == 'err'
        else _elden_ring_117_defense_multiplier(attack_power, defense)
    )
    return max(
        0.0,
        float(attack_power or 0)
        * multiplier
        * (1 - (float(negation or 0) / 100)),
    )


def _piecewise_attack_multiplier(weight, points):
    weight = max(0.0, float(weight or 0))
    if weight <= points[0][0]:
        return points[0][1]
    if weight >= points[-1][0]:
        return 1.0
    for index in range(1, len(points)):
        if weight > points[index][0]:
            continue
        x0, y0 = points[index - 1]
        x1, y1 = points[index]
        return y0 + ((weight - x0) / (x1 - x0)) * (y1 - y0)
    return 1.0


def _vanilla_blue_dancer_multiplier(weight):
    """ER 1.17 Blue Dancer Charm curve used for deterministic comparisons."""
    return _piecewise_attack_multiplier(
        weight, ((0, 1.15), (8, 1.135), (16, 1.09), (20, 1.0375), (30, 1.0)),
    )


def _err_low_equip_attack_multiplier(weight):
    """ERR 2.3.5.0 low-load attack curve, kept separate from vanilla ER."""
    return _piecewise_attack_multiplier(
        weight,
        (
            (10, 1.12), (15, 1.107), (20, 1.097), (25, 1.087),
            (30, 1.077), (35, 1.067), (40, 1.051), (45, 1.021),
            (50, 1.0),
        ),
    )


_WEAPON_STATUS_LABELS = {
    'poison': 'Poison',
    'scarlet_rot': 'Scarlet Rot',
    'bleed': 'Blood Loss',
    'frost': 'Frostbite',
    'sleep': 'Sleep',
    'madness': 'Madness',
    'death_blight': 'Death Blight',
}

# ERR applies the player's Arcane status correction to every status-bearing
# SpEffect, independently of a weapon's damage scaling. CalcCorrectGraph 6 is
# the regulation-backed Arcane progression (0..1); Reforged uses half of that
# correction, producing the documented 1.5x cap at 99 Arcane. This modifier is
# deliberately absent from the in-game weapon screen, so it must not be read
# from each weapon's correctType_* fields (several ERR weapons intentionally
# point those fields at a zero graph).
_ERR_GLOBAL_STATUS_CORRECTION_GRAPH_ID = 6
_ERR_GLOBAL_STATUS_CORRECTION_SCALE = 0.5


def _effective_boss_status_threshold(combat, resistance):
    """Apply a verified resident status-resistance multiplier when supplied."""
    threshold = (resistance or {}).get('base_threshold')
    if threshold is None:
        return None
    multiplier = (combat.get('area_scaling') or {}).get(
        'status_resistance_multiplier', 1,
    )
    return _status_number(float(threshold) * float(multiplier or 1))


def _err_arcane_status_multiplier(regulation, arcane):
    """Return ERR's hidden, global status-buildup multiplier from regulation."""
    model = regulation.get('status_buildup_model') or {}
    graph_id = int(model.get(
        'arcane_curve_id', _ERR_GLOBAL_STATUS_CORRECTION_GRAPH_ID,
    ))
    scale = float(model.get(
        'arcane_curve_scale', _ERR_GLOBAL_STATUS_CORRECTION_SCALE,
    ))
    curve = (regulation.get('curves') or {}).get(
        str(graph_id),
    ) or []
    attribute = min(149, max(0, int(arcane or 1)))
    correction = (
        float(curve[attribute] or 0)
        if attribute < len(curve) else 0.0
    )
    return 1.0 + correction * scale


def _boss_weapon_status_rows(status_buildup, combat, game=None):
    """Compare weapon buildup with this boss's full proc-resistance curve."""
    boss_statuses = combat.get('status_resistance') or {}
    rows = []
    for key, buildup in (status_buildup or {}).items():
        if not buildup:
            continue
        resistance = boss_statuses.get(key) or {}
        immune = bool(resistance.get('immune'))
        threshold = _effective_boss_status_threshold(combat, resistance)
        has_threshold = threshold is not None and float(threshold) > 0
        later_procs = (
            [] if immune or not game or not has_threshold else
            _status_resistance_progression(
                game, threshold, resistance.get('correction_param_id'),
            )
        )
        proc_thresholds = [] if immune or not has_threshold else [{
            'label': '1st proc',
            'threshold': _status_number(threshold),
        }, *[{
            'label': proc['label'],
            'threshold': proc['threshold'],
        } for proc in later_procs]]
        contacts = None
        if not immune and threshold is not None and float(threshold) > 0:
            contacts = int(math.ceil(float(threshold) / float(buildup)))
        rows.append({
            'key': key,
            'label': _WEAPON_STATUS_LABELS.get(
                key, str(key).replace('_', ' ').title(),
            ),
            'buildup': int(buildup),
            'boss_immune': immune,
            'boss_threshold': threshold,
            'contacts_to_proc': contacts,
            'proc_thresholds': proc_thresholds,
            'correction_param_id': resistance.get('correction_param_id'),
        })
    return rows

def _boss_matchup_rows(
    game, combat, stats, equipped_names=(), weapon_scope='all',
    affinity_scope='best', include_affinity_details=True,
    upgrade_scope='maximum', reference_upgrade=0, reference_max_upgrade=0,
    equipped_specs=(), upgrade_material='all', alternative_specs=(),
    include_unusable=False, attack_multipliers=None,
    equip_attack_context=None, weapon_type_scope='all', weapon_query='',
    role_attack_multipliers=None, status_buildup_multipliers=None,
):
    """Rank a normalized 100-motion hit after per-channel boss defenses.

    This is not a claim about a particular R1/R2 animation. It applies each
    game's own weapon AR, NPC flat defense, and negation independently so split
    damage does not receive the old inflated AR-only score.
    """
    regulation = (
        _err_builder_regulation()
        if game == 'err' else _vanilla_builder_regulation()
    )
    negations = combat.get('damage_negation') or {}
    # Resident area SpEffects scale defense independently in ER and ERR.
    # Prefer those version-pinned encounter values over the raw NpcParam base.
    defenses = (
        (combat.get('area_scaling') or {}).get('scaled_defense')
        or combat.get('base_defense')
        or {}
    )
    attack_multipliers = {
        str(index): float((attack_multipliers or {}).get(str(index), 1) or 1)
        for index in range(5)
    }
    role_attack_multipliers = {
        role: {
            str(index): float((values or {}).get(str(index), 1) or 1)
            for index in range(5)
        }
        for role, values in (role_attack_multipliers or {}).items()
        if role in {'melee', 'ranged', 'casting', 'shields'}
    }
    status_buildup_multipliers = {
        status: max(0.1, min(3.0, float(value or 1)))
        for status, value in (status_buildup_multipliers or {}).items()
        if status in {
            'poison', 'scarlet_rot', 'bleed', 'frost', 'sleep',
            'madness', 'death_blight',
        }
    }

    def candidate_attack_multipliers(
        variant, multiplier_override=None, context_override=None,
    ):
        multipliers = dict(multiplier_override or attack_multipliers)
        for damage_type, value in role_attack_multipliers.get(
            str(variant.get('weapon_role') or ''), {}
        ).items():
            multipliers[damage_type] *= value
        context = (
            context_override
            if context_override is not None else equip_attack_context
        ) or {}
        mode = context.get('load_mode')
        if mode not in {'add', 'max'}:
            return multipliers
        weight = float(variant.get('weight') or 0)
        fixed = float(context.get('load_fixed') or 0)
        other = float(context.get('load_other') or 0)
        load = fixed + (max(other, weight) if mode == 'max' else weight)
        physical_curve = context.get('physical_curve')
        elemental_curve = context.get('elemental_curve')
        if physical_curve == 'vanilla':
            multipliers['0'] *= _vanilla_blue_dancer_multiplier(load)
        elif physical_curve == 'err':
            multipliers['0'] *= _err_low_equip_attack_multiplier(load)
        if elemental_curve == 'err':
            elemental = _err_low_equip_attack_multiplier(load)
            for index in range(1, 5):
                multipliers[str(index)] *= elemental
        return multipliers
    requested = {
        _builder_name_key(name) for name in equipped_names if name
    }
    alternative_levels = {}
    for spec in list(alternative_specs)[:24]:
        if not isinstance(spec, dict):
            continue
        name_key = _builder_name_key(spec.get('name'))
        if not name_key:
            continue
        alternative_levels[name_key] = safe_int(
            spec.get('upgrade_level'), 0, 0, 25,
        )

    def score_variant(
        weapon_name, affinity, variant, upgrade_level,
        multiplier_override=None, context_override=None,
        flat_attack_override=None, status_additions_override=None,
        status_multipliers_override=None, enkindling_override=None,
    ):
        from .weapon_filtering import native_status_profile
        calculated = _regulation_weapon_ar(
            regulation, variant, stats, game, upgrade_level,
        )
        # An explicit search is a request to inspect that weapon. Do not turn
        # a valid catalog match into a misleading empty result merely because
        # the current character assumption cannot wield it. Broad rankings
        # still exclude unusable weapons unless the caller opts in.
        if (
            not calculated['requirements_met']
            and not include_unusable and not weapon_query
        ):
            return None
        adjusted = 0.0
        normalized_damage = 0
        modified_raw_total = 0.0
        breakdown = []
        supported_physical_types = [
            damage_type
            for damage_type in (variant.get('physical_attack_types') or [])
            if damage_type in {'physical', 'strike', 'slash', 'pierce'}
        ]
        physical_type_source = variant.get('physical_attack_type_source') or ''
        physical_type_fallback = not supported_physical_types
        variant_attack_multipliers = candidate_attack_multipliers(
            variant, multiplier_override, context_override,
        )
        attack_effects_active = any(
            abs(multiplier - 1) >= 0.000000001
            for multiplier in variant_attack_multipliers.values()
        )
        if physical_type_fallback:
            supported_physical_types = ['physical']
        def physical_negation(damage_type):
            return float(
                negations.get(
                    damage_type,
                    negations.get('physical', 0),
                ) or 0
            )
        selected_physical_type = min(
            supported_physical_types,
            key=physical_negation,
        )
        flat_attack_override = flat_attack_override or {}
        damage_keys = set(calculated['raw_breakdown']) | {
            str(key) for key, value in flat_attack_override.items() if value
        }
        for damage_key in sorted(damage_keys):
            raw_value = float(calculated['raw_breakdown'].get(damage_key) or 0)
            flat_attack = float(flat_attack_override.get(str(damage_key)) or 0)
            damage_type = _BOSS_DAMAGE_KEYS.get(str(damage_key))
            if not damage_type:
                continue
            attack_multiplier = variant_attack_multipliers.get(
                str(damage_key), 1,
            )
            raw_with_addition = raw_value + flat_attack
            modified_raw_value = (
                raw_with_addition
                if abs(attack_multiplier - 1) < 0.000000001
                else int(
                    raw_with_addition * attack_multiplier + 0.000000001
                )
            )
            modified_raw_total += modified_raw_value
            if damage_type == 'physical':
                damage_type = selected_physical_type
                negation = physical_negation(damage_type)
                defense = float(defenses.get('physical', 0) or 0)
            else:
                negation = float(negations.get(damage_type, 0) or 0)
                defense = float(defenses.get(damage_type, 0) or 0)
            effective = float(modified_raw_value) * (1 - (negation / 100))
            post_defense = _boss_normalized_channel_damage(
                game, modified_raw_value, defense, negation,
            )
            # The game resolves and truncates each damage channel separately.
            # Rank the same integers displayed to the player so split damage
            # cannot gain a hidden fractional point in the total.
            channel_damage = int(post_defense + 0.000000001)
            adjusted += effective
            normalized_damage += channel_damage
            breakdown.append({
                'type': damage_type,
                'base_sheet_ar': int(float(raw_value) + 0.000000001),
                'flat_attack': int(flat_attack + 0.000000001),
                'attack_multiplier': round(attack_multiplier, 6),
                'sheet_ar': int(modified_raw_value + 0.000000001),
                'defense': defense,
                'negation': negation,
                'after_negation': int(effective + 0.000000001),
                'normalized_damage': channel_damage,
            })
        stat_names = {
            'str': ('Strength', 'strength'),
            'dex': ('Dexterity', 'dexterity'),
            'int': ('Intelligence', 'intelligence'),
            'fai': ('Faith', 'faith'),
            'arc': ('Arcane', 'arcane'),
        }
        unmet_requirements = []
        for short_name in calculated['unmet']:
            label, full_name = stat_names.get(
                short_name, (str(short_name).upper(), str(short_name)),
            )
            unmet_requirements.append({
                'stat': short_name,
                'label': label,
                'required': int((variant.get('requirements') or {}).get(short_name, 0) or 0),
                'current': int(stats.get(full_name, 0) or 0),
            })
        status_buildup = dict(calculated.get('status_buildup') or {})
        for status, value in (status_additions_override or {}).items():
            status_buildup[str(status)] = (
                int(status_buildup.get(str(status), 0)) + int(value or 0)
            )
        for status, multiplier in (
            status_multipliers_override or status_buildup_multipliers
        ).items():
            if status in status_buildup:
                status_buildup[status] = int(
                    float(status_buildup[status]) * float(multiplier or 1)
                    + 0.000000001
                )
        enkindling_damage_procs = []
        if game == 'err' and isinstance(enkindling_override, dict):
            affix = str(enkindling_override.get('affix') or '')[:64]
            rarity = str(enkindling_override.get('rarity') or '').casefold()
            max_star = {'common': 1, 'rare': 2, 'legendary': 3}.get(
                rarity, 0,
            )
            proc_contract = regulation.get(
                'enkindling_damage_proc_contract', {}
            )
            for proc in proc_contract.get('resolved_bonus_damage_procs', []):
                if (
                    proc.get('affix') != affix
                    or int(proc.get('star') or 0) > max_star
                ):
                    continue
                damage_type = str(proc.get('damage_type') or '')
                defense_key = (
                    'physical'
                    if damage_type in {'physical', 'strike', 'slash', 'pierce'}
                    else damage_type
                )
                defense = float(defenses.get(defense_key, 0) or 0)
                negation = float(
                    negations.get(
                        damage_type,
                        negations.get('physical', 0)
                        if defense_key == 'physical' else 0,
                    ) or 0
                )
                raw_attack_power = int(proc.get('raw_attack_power') or 0)
                normalized_damage = int(
                    _boss_normalized_channel_damage(
                        game, raw_attack_power, defense, negation,
                    ) + 0.000000001
                )
                enkindling_damage_procs.append({
                    'affix': affix,
                    'star': int(proc.get('star') or 0),
                    'trigger': proc.get('trigger'),
                    'condition': proc.get('condition'),
                    'damage_type': damage_type,
                    'raw_attack_power': raw_attack_power,
                    'defense': defense,
                    'negation': negation,
                    'normalized_damage': normalized_damage,
                    'sheet_ar_inclusion': False,
                })
            for proc in proc_contract.get('unresolved_bonus_damage_procs', []):
                if (
                    proc.get('affix') != affix
                    or int(proc.get('star') or 0) > max_star
                ):
                    continue
                enkindling_damage_procs.append({
                    'affix': affix,
                    'star': int(proc.get('star') or 0),
                    'trigger': proc.get('trigger'),
                    'condition': proc.get('condition'),
                    'described_damage_type': proc.get('described_damage_type'),
                    'value_unresolved': True,
                    'reason': proc.get('reason'),
                    'sheet_ar_inclusion': False,
                })
        return {
            'name': weapon_name,
            'affinity': affinity,
            'sheet_ar': (
                sum(part['sheet_ar'] for part in breakdown)
                if attack_effects_active else calculated['ar']
            ),
            'base_sheet_ar': calculated['ar'],
            'negation_adjusted_ar': int(adjusted + 0.000000001),
            'normalized_damage': normalized_damage,
            '_normalized_damage_exact': normalized_damage,
            'damage_model': (
                'err_2_3_4_1_normalized_100_motion'
                if game == 'err'
                else 'elden_ring_1_17_normalized_100_motion'
            ),
            'retained_percent': round(
                (adjusted / modified_raw_total) * 100, 1,
            ) if modified_raw_total else 0,
            'upgrade_level': calculated['upgrade_level'],
            'max_upgrade': calculated['max_upgrade'],
            'weapon_role': variant.get('weapon_role') or 'melee',
            'weight': variant.get('weight', 0),
            'physical_damage_type': selected_physical_type,
            'physical_damage_types': supported_physical_types,
            'physical_damage_type_fallback': physical_type_fallback,
            'physical_damage_type_source': physical_type_source,
            'breakdown': breakdown,
            'status_buildup': status_buildup,
            **native_status_profile(regulation,weapon_name),
            'available_affinities': list((regulation.get('weapons') or {}).get(weapon_name) or {}),
            'status_arcane_multiplier': calculated.get(
                'status_arcane_multiplier', 1.0,
            ),
            'sorcery_scaling': calculated.get('sorcery_scaling'),
            'incantation_scaling': calculated.get('incantation_scaling'),
            'status_matchup': _boss_weapon_status_rows(
                status_buildup, combat, game,
            ),
            'enkindling_damage_procs': enkindling_damage_procs,
            'requirements_met': calculated['requirements_met'],
            'unmet': calculated['unmet'],
            'unmet_requirements': unmet_requirements,
            'requirements': variant.get('requirements') or {},
            'equipped': _builder_name_key(weapon_name) in requested,
        }

    rows = []
    for weapon_name, variants in regulation.get('weapons', {}).items():
        if weapon_query and weapon_query not in weapon_name.casefold():
            continue
        if weapon_scope != 'all' and not any(
            variant.get('weapon_role') == weapon_scope
            for variant in variants.values()
        ):
            continue
        if weapon_type_scope != 'all' and not any(
            str(variant.get('weapon_type_id')) == weapon_type_scope
            for variant in variants.values()
        ):
            continue
        candidates = []
        for affinity, variant in variants.items():
            if (
                weapon_scope != 'all'
                and variant.get('weapon_role') != weapon_scope
            ):
                continue
            candidate_max = int(variant.get('max_upgrade') or 0)
            if upgrade_material == 'smithing' and candidate_max != 25:
                continue
            if upgrade_material == 'somber' and candidate_max != 10:
                continue
            weapon_key = _builder_name_key(weapon_name)
            custom_level = alternative_levels.get(weapon_key)
            candidate_level = (
                min(custom_level, candidate_max)
                if custom_level is not None
                else _equal_investment_upgrade(
                    reference_upgrade, reference_max_upgrade, candidate_max,
                )
                if upgrade_scope == 'equal'
                else candidate_max
            )
            scored = score_variant(
                weapon_name, affinity, variant, candidate_level,
            )
            if scored:
                scored['upgrade_level_overridden'] = (
                    custom_level is not None
                )
                candidates.append(scored)
        if candidates:
            candidates.sort(key=lambda row: (
                -row['normalized_damage'],
                row['affinity'] != 'Standard', row['affinity'].casefold(),
            ))
            winner = candidates[0]
            best_affinities = [
                candidate['affinity'] for candidate in candidates
                if candidate['normalized_damage'] == winner['normalized_damage']
            ]
            selected = winner
            if affinity_scope != 'best':
                selected = next((
                    candidate for candidate in candidates
                    if candidate['affinity'] == affinity_scope
                ), None)
                if selected is None:
                    continue
            selected = dict(selected)
            selected['affinities_tested'] = len(candidates)
            selected['best_affinity'] = winner['affinity']
            selected['best_affinities'] = best_affinities
            selected['is_best_affinity'] = (
                selected['affinity'] in best_affinities
            )
            selected['affinity_options'] = [{
                'affinity': candidate['affinity'],
                'negation_adjusted_ar': candidate['negation_adjusted_ar'],
                'normalized_damage': candidate['normalized_damage'],
                '_normalized_damage_exact': candidate['_normalized_damage_exact'],
                'base_sheet_ar': candidate['base_sheet_ar'],
                'sheet_ar': candidate['sheet_ar'],
                'retained_percent': candidate['retained_percent'],
                'upgrade_level': candidate['upgrade_level'],
                'max_upgrade': candidate['max_upgrade'],
                'breakdown': candidate['breakdown'],
                'physical_damage_type': candidate['physical_damage_type'],
                'physical_damage_types': candidate['physical_damage_types'],
                'physical_damage_type_fallback': candidate['physical_damage_type_fallback'],
                'difference_from_best': (
                    candidate['normalized_damage']
                    - winner['normalized_damage']
                ),
                'behind_best': (
                    winner['normalized_damage']
                    - candidate['normalized_damage']
                ),
                'is_best': candidate['affinity'] in best_affinities,
            } for candidate in candidates] if include_affinity_details else []
            rows.append(selected)
    rows.sort(key=lambda row: (
        -row['normalized_damage'], row['name'].casefold(),
    ))
    equipped = []
    if equipped_specs:
        weapons = regulation.get('weapons', {})
        weapon_names = _regulation_weapon_name_map(regulation, game)
        for raw_spec in list(equipped_specs)[:6]:
            if not isinstance(raw_spec, dict):
                continue
            canonical_name = weapon_names.get(
                _builder_name_key(raw_spec.get('name'))
            )
            if not canonical_name:
                continue
            variants = weapons[canonical_name]
            requested_affinity = str(raw_spec.get('affinity') or 'Standard')[:64]
            affinity = next((
                name for name in variants
                if name.casefold() == requested_affinity.casefold()
            ), None)
            affinity_fallback = False
            if affinity is None:
                affinity = 'Standard' if 'Standard' in variants else (
                    next(iter(variants), None) if len(variants) == 1 else None
                )
                affinity_fallback = affinity is not None
            if affinity is None:
                continue
            variant = variants[affinity]
            max_upgrade = int(variant.get('max_upgrade') or 0)
            upgrade_level = safe_int(
                raw_spec.get('upgrade_level'), 0, 0, max_upgrade,
            )
            scored = score_variant(
                canonical_name, affinity, variant, upgrade_level,
                raw_spec.get('attack_multipliers'),
                raw_spec.get('equip_attack_context'),
                raw_spec.get('flat_attack'),
                raw_spec.get('status_additions'),
                raw_spec.get('status_multipliers'),
                raw_spec.get('enkindling'),
            )
            if not scored:
                continue
            scored.update({
                'slot': str(raw_spec.get('slot') or '')[:8],
                'exact_loadout': True,
                'affinity_fallback': affinity_fallback,
            })
            available_affinities = []
            for option_name, option in variants.items():
                option_max = int(option.get('max_upgrade') or 0)
                option_level = _equal_investment_upgrade(
                    upgrade_level, max_upgrade, option_max,
                )
                option_score = score_variant(
                    canonical_name, option_name, option, option_level,
                    raw_spec.get('attack_multipliers'),
                    raw_spec.get('equip_attack_context'),
                    raw_spec.get('flat_attack'),
                    raw_spec.get('status_additions'),
                    raw_spec.get('status_multipliers'),
                    raw_spec.get('enkindling'),
                )
                if option_score:
                    available_affinities.append({
                        'name': option_name,
                        'max_upgrade': option_max,
                        'upgrade_level': option_score['upgrade_level'],
                        'sheet_ar': option_score['sheet_ar'],
                        'negation_adjusted_ar': (
                            option_score['negation_adjusted_ar']
                        ),
                        'normalized_damage': option_score['normalized_damage'],
                        'retained_percent': option_score['retained_percent'],
                        'breakdown': option_score['breakdown'],
                        'physical_damage_type': option_score['physical_damage_type'],
                        'physical_damage_types': option_score['physical_damage_types'],
                        'physical_damage_type_fallback': option_score['physical_damage_type_fallback'],
                    })
            available_affinities.sort(key=lambda option: (
                -option['normalized_damage'],
                option['name'] != 'Standard', option['name'].casefold(),
            ))
            scored['available_affinities'] = available_affinities
            scored['best_available_affinity'] = (
                available_affinities[0] if available_affinities else None
            )
            scored['best_available_affinities'] = [
                option for option in available_affinities
                if available_affinities
                and option['normalized_damage']
                == available_affinities[0]['normalized_damage']
            ]
            equipped.append(scored)
        equipped_keys = {
            _builder_name_key(row['name']) for row in equipped
        }
        rows = [
            row for row in rows
            if _builder_name_key(row['name']) not in equipped_keys
        ]
    else:
        equipped = [row for row in rows if row['equipped']]
    return rows, equipped

_BUILD_COLLECTION_TYPES = {
    'weapon', 'aow', 'armor', 'talisman', 'spell', 'spirit_ash',
    'crystal_tear', 'fortune', 'minor_fortune', 'curio', 'binding_rune',
}

def _normalize_build_collection_items(raw_items):
    """Sanitize and de-duplicate build checklist items without changing history."""
    normalized = []
    seen = set()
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
        identity = (item_type, item_id or 0, _builder_name_key(item_name))
        if identity in seen:
            continue
        seen.add(identity)
        normalized.append({
            'item_type': item_type,
            'item_id': item_id,
            'item_name': item_name,
            'location_hint': location_hint,
        })
    return normalized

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

_SOULSLIKE_DATABASE_SLUGS = {
    'elden-ring': 'elden_ring',
    'elden-ring-reforged': 'err',
    'elden-ring-vins': 'erv',
    'no-rest-for-the-wicked': 'nrftw',
    'mortal-shell-2': 'mortal_shell_2',
    'remnant-2': 'remnant_2',
    'dragons-dogma-2': 'dragons_dogma_2',
}

_SOULSLIKE_DATABASE_PATHS = {
    game: f'/soulslike/database/{slug}/'
    for slug, game in _SOULSLIKE_DATABASE_SLUGS.items()
}

_SOULSLIKE_DATABASE_GAME_OPTIONS = (
    {'key': 'elden_ring', 'label': 'Elden Ring'},
    {'key': 'err', 'label': 'Elden Ring Reforged'},
    {'key': 'erv', 'label': 'Elden Ring Vins'},
    {'key': 'elden_ring_convergence', 'label': 'Elden Ring The Convergence'},
    {'key': 'nrftw', 'label': 'No Rest for the Wicked'},
    {'key': 'mortal_shell_2', 'label': 'Mortal Shell II'},
    {'key': 'remnant_2', 'label': 'Remnant 2'},
    {'key': 'crimson_desert', 'label': 'Crimson Desert'},
    {'key': 'dragons_dogma_2', 'label': "Dragon's Dogma 2"},
)

_PUBLIC_BUILD_TOKEN_RE = re.compile(r'\A[A-Za-z0-9_-]{6,128}\Z')


def _public_build_token(value):
    """Return only share-token characters that may cross a public URL."""
    token = str(value or '')
    return token if _PUBLIC_BUILD_TOKEN_RE.fullmatch(token) else ''


def _public_boss_key(value):
    """Accept catalog names while rejecting non-name path syntax."""
    key = unicodedata.normalize('NFC', str(value or ''))
    if not key or len(key) > 240:
        return ''
    if (
        '\\' in key
        or any(ord(char) < 32 or ord(char) == 127 for char in key)
    ):
        return ''
    # Some canonical encounter names use a spaced slash between identities,
    # for example "Hoarah Loux / Godfrey".  The route uses Django's <path>
    # converter for that reason.  Keep arbitrary path separators rejected;
    # only the catalog's human-readable separator is valid here.
    if '/' in key and '/' in key.replace(' / ', ''):
        return ''
    return key

def _soulslike_database_patch_history(game):
    """Return only version comparisons backed by supplied source artifacts."""
    if game == 'mortal_shell_2':
        from app.mortal_shell_2.mortal_shell_2_releases import (
            active_release as _ms2_active_release,
            load_release_artifact_json as _ms2_release_json,
        )

        release = _ms2_active_release() or {}
        calculations = _ms2_release_json(
            'calculation_changes.json', release=release,
        )
        build_diff = _ms2_release_json('build_diff.json', release=release)
        if (
            isinstance(calculations, dict)
            and isinstance(build_diff, dict)
            and int(calculations.get('schema_version') or 0) >= 2
            and str(calculations.get('steam_build_id') or '')
                == str(release.get('steam_build_id') or '')
            and str(build_diff.get('steam_build_id') or '')
                == str(release.get('steam_build_id') or '')
            and str(calculations.get('baseline_build_id') or '')
                == str(build_diff.get('baseline_build_id') or '')
        ):
            weapons = calculations.get('weapons') or {}
            bosses = calculations.get('bosses') or {}
            semantic = build_diff.get('semantic_table_summary') or {}
            paths = build_diff.get('asset_path_counts') or {}
            english = next((
                row for row in build_diff.get('localization_summary') or []
                if isinstance(row, dict) and row.get('locale') == 'en'
            ), {})
            boss_changes = bosses.get('changed') or {}
            zmey = boss_changes.get('Zmey, the Unbidden.base_health') or {}
            return {
                'ready': True,
                'current': str(calculations['steam_build_id']),
                'compared_with': str(calculations['baseline_build_id']),
                'attribution': 'Changes detected in the Mortal Shell II game build',
                'summary': (
                    'This build adds three weapons, one boss, two minibosses, '
                    '12 Tarstones, and Solomon’s verified base profile; it also '
                    'updates Zmey and Cosmic Disease resistance.'
                ),
                'groups': (
                    {
                        'label': 'Weapons and attacks',
                        'added': int(weapons.get('roster_new') or 0) - int(weapons.get('roster_old') or 0),
                        'changed': 0,
                        'removed': 0,
                        'details': (
                            'Added Hammer & Chisel, Malborn Blade, and Smoldering Mace with complete level 0–20 progression and attack records.',
                            f"Damage calculations remain verified for {int(weapons.get('damage_ready') or 0)} weapons; {int(weapons.get('damage_withheld') or 0)} new weapons are visibly gated because authored base damage is not yet proven.",
                            f"The current attack roster contains {int(weapons.get('attack_rows') or 0)} records.",
                        ),
                    },
                    {
                        'label': 'Bosses and minibosses',
                        'added': len(bosses.get('added') or []) + len(calculations.get('minibosses_added') or []),
                        'changed': len(boss_changes),
                        'removed': 0,
                        'details': (
                            'Added Tarsus, the Frostbound Martyr, Rekindled Offspring, and Laughing Flayer.',
                            f"Zmey, the Unbidden now has {int(zmey.get('new') or 0):,} base health instead of {int(zmey.get('old') or 0):,}.",
                        ),
                    },
                    {
                        'label': 'Shells, upgrades, and player stats',
                        'show_counts': False,
                        'details': (
                            'Solomon, The Scholar now has verified base stats and primary ability data; progression controls remain disabled because no authored upgrade pool or Bond tree is present.',
                            'Added 12 Tarstones: two melee, two sidearm, and eight support stones.',
                            'Cosmic Disease resistance increased from 35 to 70, and its increment increased from 5 to 10.',
                        ),
                    },
                    {
                        'label': 'Game data and text',
                        'added': int(semantic.get('added') or 0),
                        'changed': int(semantic.get('changed') or 0),
                        'removed': 0,
                        'details': (
                            f"The build contains {int(paths.get('current_uasset_packages') or 0):,} package paths, up from {int(paths.get('baseline_uasset_packages') or 0):,}.",
                            f"English localization now contains {int(english.get('new_entries') or 0):,} entries: {int(english.get('added') or 0)} added, {int(english.get('removed') or 0)} removed, and {int(english.get('modified') or 0)} modified.",
                        ),
                    },
                ),
                'source_note': (
                    'QuestLog generated this comparison from the active '
                    'manifest-verified game-data handoff. Withheld values remain '
                    'unknown rather than being displayed as zero.'
                ),
            }
        if (
            isinstance(calculations, dict)
            and isinstance(build_diff, dict)
            and str(calculations.get('steam_build_id') or '')
                == str(release.get('steam_build_id') or '')
            and str(build_diff.get('steam_build_id') or '')
                == str(release.get('steam_build_id') or '')
            and str(calculations.get('baseline_build_id') or '')
                == str(build_diff.get('baseline_build_id') or '')
        ):
            table_audit = build_diff.get('datatable_audit') or {}
            localization = build_diff.get('localization') or {}
            media = build_diff.get('media') or {}
            return {
                'ready': True,
                'current': str(calculations['steam_build_id']),
                'compared_with': str(calculations['baseline_build_id']),
                'attribution': 'Changes detected in the Mortal Shell II game build',
                'summary': (
                    'This build updates Lazlo’s Temperament and Freeze behavior, '
                    'adds the game’s Shell-memory achievement map, and completes '
                    'QuestLog’s exact Harbinger Gloom costs. Weapon and boss '
                    'numbers did not change.'
                ),
                'groups': (
                    {
                        'label': 'Lazlo · Temperament',
                        'show_counts': False,
                        'details': (
                            'Temperament’s duration value is now 0.25 seconds at ranks 1–3; rank 4 remains 5 seconds.',
                        ),
                    },
                    {
                        'label': 'Freeze',
                        'show_counts': False,
                        'details': (
                            'Freeze no longer applies the broad AI-disabled state. Its freeze and ability-blocking effects remain.',
                            'No Freeze damage or duration multiplier changed.',
                        ),
                    },
                    {
                        'label': 'Shell memories',
                        'added': 32,
                        'changed': 0,
                        'removed': 0,
                        'details': (
                            'Added 32 verified Shell-memory achievement mappings from the new game table.',
                        ),
                    },
                    {
                        'label': 'Harbinger leveling',
                        'show_counts': False,
                        'details': (
                            'QuestLog can now show the exact Gloom cost for every Harbinger level from 1–160.',
                            'Level 2 costs 1,132 Gloom, level 160 costs 70,499, and the full climb costs 6,277,882 Gloom.',
                            'Each level is rounded separately before multi-level costs are added together, matching the game.',
                        ),
                    },
                    {
                        'label': 'Unchanged combat and content data',
                        'show_counts': False,
                        'details': (
                            'All 2,763 weapon source packages and all 20 modifier calculations are unchanged.',
                            'Weapon and boss table values are unchanged, so QuestLog kept their existing names and base calculations.',
                            f"All {int(localization.get('locale_count') or 0)} language tables and {int(media.get('published_packages') or 0)} published media packages are unchanged.",
                            f"The build contains {int(table_audit.get('current_count') or 0)} typed game tables with no decode failures.",
                        ),
                    },
                ),
                'source_note': (
                    'QuestLog generated this comparison from the active '
                    'manifest-verified game-data handoff. It reports detected '
                    'developer build changes; these are not QuestLog-authored '
                    'game changes.'
                ),
            }
        if (
            isinstance(calculations, dict)
            and isinstance(build_diff, dict)
            and str(calculations.get('current_build_id') or '')
                == str(release.get('steam_build_id') or '')
            and calculations.get('baseline_build_id')
            and isinstance(calculations.get('changes'), list)
        ):
            changes = [
                row for row in calculations['changes']
                if isinstance(row, dict)
            ]
            shell_changes = [
                row for row in changes
                if row.get('source') == 'DT_Attributes_Shell_Eredrim'
            ]
            axe_changes = [
                row for row in changes
                if str(row.get('source') or '').startswith(
                    'GA_Player_Attack_AxeDagger_'
                )
            ]
            reference_changes = [
                row for row in changes
                if row not in shell_changes and row not in axe_changes
            ]
            shell_labels = {
                'ShellAbilityAttributeSet.PrimaryEnergyCost':
                    'Eredrim ability energy cost',
                'ShellAbilityAttributeSet.PoiseDamage':
                    'Eredrim ability poise damage',
            }
            def patch_value(value):
                if isinstance(value, float) and value.is_integer():
                    return str(int(value))
                return str(value)

            shell_details = tuple(
                f"{shell_labels.get(row.get('row_id'), row.get('row_id') or 'Eredrim value')} changed from {patch_value(row.get('old'))} to {patch_value(row.get('new'))}."
                for row in shell_changes
            )
            axe_details = tuple(
                (
                    f"Axe/Dagger {str(row.get('source') or '').split('_')[-2]} "
                    f"double attack: "
                    f"{'damage' if row.get('field') == 'HealthDamage.Multiplier' else 'Resolve gain'} multiplier is now ×"
                    f"{float(row.get('new')):.2g}."
                )
                for row in axe_changes
                if isinstance(row.get('new'), (int, float))
            )
            reference_details = tuple(
                f"Ally Summoner now references {row.get('new')} instead of {row.get('old')}."
                if row.get('source') == 'GA_Sidearm_AllySummoner'
                else str(row.get('site_impact') or 'A combat reference changed.')
                for row in reference_changes
            )
            typed = build_diff.get('typed_assets') or {}
            paths = build_diff.get('path_diff') or {}
            localization = next((
                row for row in (build_diff.get('localization') or [])
                if isinstance(row, dict) and row.get('locale') == 'en'
            ), {})
            groups = (
                {
                    'label': 'Eredrim', 'added': 0,
                    'changed': len(shell_changes), 'removed': 0,
                    'details': shell_details,
                },
                {
                    'label': 'Axe/Dagger attacks', 'added': 0,
                    'changed': len(axe_changes), 'removed': 0,
                    'details': axe_details + (
                        'The 16-weapon progression roster and its level curves did not change.',
                    ),
                },
                {
                    'label': 'Sidearm references', 'added': 0,
                    'changed': len(reference_changes), 'removed': 0,
                    'details': reference_details,
                },
                {
                    'label': 'Typed game assets',
                    'added': int(typed.get('added') or 0),
                    'changed': int(typed.get('changed') or 0),
                    'removed': int(typed.get('removed') or 0),
                    'details': (
                        'New content includes Harros Obsidian Shell textures, an alternate shared parry animation, and poison-status enemy audio.',
                        f"At the shipped-file level, {len(paths.get('added') or [])} paths were added, {len(paths.get('removed') or [])} removed, and {int(paths.get('unchanged_count') or 0):,} were unchanged.",
                        'Several Twin Sisters Miniboss paths changed only in directory capitalization; QuestLog treats them as moves, not new abilities.',
                    ),
                },
                {
                    'label': 'English text',
                    'added': int(localization.get('keys_added') or 0),
                    'changed': int(localization.get('texts_changed') or 0),
                    'removed': int(localization.get('keys_removed') or 0),
                    'details': (
                        'All 15 supported languages still have complete key parity.',
                        'English contains 14 edited text entries; each other locale contains 11.',
                    ),
                },
            )
            return {
                'ready': True,
                'current': str(calculations['current_build_id']),
                'compared_with': str(calculations['baseline_build_id']),
                'summary': (
                    'This update changes Eredrim ability costs and poise damage, '
                    'adds explicit Axe/Dagger double-attack damage and Resolve '
                    'multipliers, corrects an Ally Summoner reference, and '
                    'updates shipped content and localization.'
                ),
                'groups': groups,
                'source_note': (
                    'QuestLog generated this list from the active release’s '
                    'manifest-verified calculation_changes.json and '
                    'build_diff.json files.'
                ),
            }
    if game == 'err' and _SOULSLIKE_BOSS_REGULATION_VERSIONS['err'] == '2.3.11.3':
        return {
            'ready': True, 'current': '2.3.11.3', 'compared_with': '2.3.10.1',
            'summary': 'Updated Reforged equipment calculations, acquisition locations, and combat timing.',
            'groups': ({'label': 'Combat and world', 'show_counts': False, 'details': (
                'Spinning Strikes starts faster and several weapon moves have revised hyperarmor timing.',
                'The map now places Romina in the Church of the Bud and marks the Golden Vow reward.',
            )},),
        }
    if game == 'err' and _SOULSLIKE_BOSS_REGULATION_VERSIONS['err'] == '2.3.10.1':
        return {
            'ready': True, 'current': '2.3.10.1', 'compared_with': '2.3.9.1',
            'summary': 'Reforged adds two Hornsent incantations and the Fire Knight’s Longsword.',
            'groups': ({'label': 'World and combat', 'show_counts': False, 'details': (
                'Additional Enemies now covers Belurat Gaol and Dragon’s Pit.',
                'The Leyndell Knight’s Gravel Stone Seal reward uses a new event.',
                'Updated skill stamina costs, poise and boss calculation inputs.',
            )},),
            'source_note': 'Historical acquisitions retain their original source provenance.',
        }
    if game == 'err':
        return {
            'ready': True,
            'current': '2.3.9.1',
            'compared_with': '2.3.8.1',
            'attribution': 'Update from the Elden Ring Reforged developers',
            'summary': 'ERR 2.3.9.1 updates combat, spell costs, item records and cleric unlocks.',
            'groups': (
                {
                    'label': 'Bosses and combat',
                    'show_counts': False,
                    'details': (
                        'Comet now costs 320 stamina. The builder and stance calculations use the new regulation inputs.',
                        'Rebuilt weapon, skill and spell stance values from the supplied current attack, behavior, projectile and magic rows.',
                    ),
                },
                {
                    'label': 'Equipment and shops',
                    'show_counts': False,
                    'details': (
                        'Added Ancient Hallow, Lesser Evergaol, Fire Serpent Volley, Serpent’s Grasp and the Fire Knights’ Prayerbook.',
                        'Fire Serpent Volley and Serpent’s Grasp are available from a cleric after handing in the prayerbook.',
                    ),
                },
                {
                    'label': 'QuestLog data verification',
                    'show_counts': False,
                    'details': (
                        'The calculator uses 32 checksum-verified regulation categories.',
                        'Ancient Hallow has a verified Realm of Shadow map pin.',
                    ),
                },
            ),
            'previous_releases': (
                {'version': '2.3.8.1', 'summary': 'Refreshed combat inputs, spell routing, shops and Fallingstar Beast HP.', 'groups': ()},
                {'version': '2.3.7.1', 'summary': 'Updated Astel HP, Gatekeeper Gostoc shop entries, Rabbath’s Cannon and combat rows.', 'groups': ()},
                {
                    'version': '2.3.6.3',
                    'summary': 'Refreshed equipment, magic, shops, item lots, enemy rows, the public item catalog, and affected map treasure markers.',
                    'groups': (),
                },
                {
                    'version': '2.3.5.3',
                    'summary': 'The Reforged developers adjusted Inescapable Frenzy, Frenzied Flame Seal scaling, and all three Erdtree’s Favor talismans.',
                    'groups': (
                        {
                            'label': 'Inescapable Frenzy',
                            'details': (
                                'Updated the related Madness effects, grab radius, hit routing, stance damage, and Fire attack values.',
                            ),
                        },
                        {
                            'label': 'Frenzied Flame Seal',
                            'details': (
                                'Reduced its throw-attack rate and corrected its Strength, Dexterity, Intelligence, and Faith contributions.',
                            ),
                        },
                        {
                            'label': 'Erdtree’s Favor talismans',
                            'details': (
                                'Raised the maximum HP bonuses on all three variants and the maximum Stamina bonus on +1 and +2.',
                            ),
                        },
                    ),
                },
                {
                    'version': '2.3.5.2',
                    'summary': 'The Reforged developers expanded Parry compatibility and fixed combat, equipment, boss, menu, and visual issues.',
                    'groups': (
                        {
                            'label': 'Parry changes',
                            'details': (
                                'Backhand Blades can equip Ash of War: Parry using the Curved Sword animation.',
                                'Fixed critical attacks after right-handed parries and the large-sword parry indicator.',
                            ),
                        },
                        {
                            'label': 'Combat and equipment fixes',
                            'details': (
                                'Fixed Longtail Cat Talisman attack substitutions and slide-swap effects, Revenge of the Night boosts, two-handed feint boosts, lingering Roar buffs, and a broken Grafted Dragon state.',
                                'Fixed Gaping Jaw Sleep triggers, Prophet Fundamental Rebirth, and the Iron Helmet description.',
                            ),
                        },
                        {
                            'label': 'Visual fixes',
                            'details': (
                                'Fixed left-hand Claws of Night throws and thrusting-weapon critical-hit visuals.',
                            ),
                        },
                    ),
                },
                {
                    'version': '2.3.5.0',
                    'summary': 'The Reforged developers added the Gaping Jaw, Primal Lightning Storm, Golden Larval Tears, performance options, balance changes, and a broad set of fixes.',
                    'groups': (
                        {
                            'label': 'New content and progression',
                            'details': (
                                'Added the Gaping Jaw encounter and Primal Lightning Storm.',
                                'Added Golden Larval Tears for changing origin class through Fundamental Rebirth.',
                                'Moved Meteorite of Astel to Astel, Naturalborn of the Void’s remembrance.',
                            ),
                        },
                        {
                            'label': 'Balance and performance',
                            'details': (
                                'Adjusted multiple attacks, weapon ranges, stamina costs, enemy effects, and Omenkiller damage.',
                                'Added Disable Grass, Disable Shadows, and Disable Erdtree performance options.',
                            ),
                        },
                        {
                            'label': 'Fixes',
                            'details': (
                                'Fixed combat, equipment, class-item access, online connection, VFX, world collision, and cosmetic issues.',
                            ),
                        },
                    ),
                },
                {
                    'version': '2.3.4.0',
                    'summary': 'Updated Reforged for Elden Ring 1.17.1 with launcher improvements, combat balance changes, interface and multiplayer options, restored Tree Sentinel visuals, and a broad collection of fixes.',
                    'groups': (
                        {
                            'label': 'Compatibility and launcher',
                            'details': (
                                'Updated Reforged for Elden Ring version 1.17.1.',
                                'Cleaned up the launcher settings menu to make it easier to use.',
                                'Added an experimental “Disable ME3 memory patch” option that may help players experiencing launch problems.',
                            ),
                        },
                        {
                            'label': 'Buffs',
                            'details': (
                                'Twinblades: increased the attack speed of some slower heavy attacks.',
                                'Thunderbolt: increased hitbox size.',
                                'Azur’s Glintstone Staff and Lusat’s Glintstone Staff: reduced their additional FP consumption.',
                                'Finger Seal heavy attack: increased hitbox size.',
                                'Glyph of Suppression: increased hitbox size and damage.',
                                'Greathood: increased the attributes granted from 2 to 4.',
                                'Bone Greatarrow capacity increased from 50 to 100.',
                                'Greatarrow capacity increased from 30 to 50.',
                                'Golem Greatarrow capacity increased from 20 to 30.',
                                'Ballista Bolt capacity increased from 20 to 30.',
                                'Bone Ballista Bolt capacity increased from 30 to 50.',
                            ),
                        },
                        {
                            'label': 'Nerfs',
                            'details': (
                                'Light Greatswords: increased stamina cost for light attacks.',
                                'Greatbows and Ballistas: reduced maximum range.',
                                'Quality affinity: slightly reduced damage.',
                                'Barbarian Fortune: slightly reduced healing.',
                            ),
                        },
                        {
                            'label': 'Interface, visuals, and multiplayer',
                            'details': (
                                'Restored the missing cloaks on the dismounted Tree Sentinel and Tree Sentinel Wyngrant, with additional model improvements.',
                                'Moved the Spirit Ash health bar and icon lower so they no longer cover the third row of status icons.',
                                'Removed the outdated Special Difficulties menu. Relaxed difficulty is now in the normal difficulty menu, and its Malenia medal requirements were adjusted.',
                                'Added a Site of Grace multiplayer option to hide Phantom Glows in your own world while keeping them visible when joining another player.',
                                'The White Cipher Ring no longer activates for invaded hosts who already have two phantoms. This matters if one of those phantoms dies.',
                            ),
                        },
                        {
                            'label': 'Fixes',
                            'details': (
                                'Improved enemy health behavior in co-op when the host and cooperator have a large level difference.',
                                'Fixed the Twisted Cord consumable not working.',
                                'Fixed Aged One’s Exultation and St. Trina’s Exultation restoring far more resources than intended.',
                                'Fixed solo invasions failing to apply the proper invasion cooldown when Furled Fingers were present.',
                                'Fixed the Inseparable Sword having higher attribute soft caps than intended.',
                                'Fixed the Prisoner class showing a different attribute total in the menu than the selected class actually received.',
                                'Fixed the Mimic Tear Wormface encounter in Mt. Gelmir sometimes failing to work.',
                                'Fixed Fallen Hawk Soldier Ashes dealing far more frost buildup than intended.',
                                'Fixed the new boss being impossible to riposte after a successful parry.',
                                'Fixed the Veteran Fortune and Wing Stance light attacks not interacting correctly.',
                                'Fixed bows, crossbows, and ballistae performing an ineffective melee attack when using No Skill.',
                                'Fixed Onze’s “judgement cut” hitbox appearing before the sword swing.',
                                'Fixed minor object-placement and lighting problems in Gravesite Plain and the Subterranean Shunning-Grounds.',
                            ),
                        },
                    ),
                },
            ),
            'source_note': 'Regulation and new catalog entries use the verified 2.3.9.1 handoff. Existing encounter identities and acquisition records retain their source provenance.',
        }
    if game == 'elden_ring':
        return {
            'ready': True,
            'current': '1.17.3',
            'compared_with': '1.17.1',
            'summary': 'The 1.17.3 regulation corrects the Piquebone Arrow (Fletched) projectile attack link. No other semantic regulation row changed in the supplied comparison.',
            'groups': (
                {
                    'label': 'Projectile correction', 'show_counts': False,
                    'details': (
                        'Piquebone Arrow (Fletched) now points to projectile attack row 1 instead of 0.',
                        'All 28 replacement regulation categories passed the supplied release validation.',
                    ),
                },
            ),
            'previous_releases': (
                {
                    'version': '1.17.1',
                    'summary': 'Fixed multiplayer DLC-item eligibility without adding content.',
                    'groups': (),
                },
                {
                    'version': '1.17',
                    'summary': 'Added support for the Tarnished Pack, introduced new content, adjusted weapons, skills, sorceries, and incantations, and fixed several gameplay and PC issues.',
                    'groups': (
                        {
                            'label': 'Tarnished Pack content',
                            'details': (
                                'Added Idus Knight and Heavy Knight as starting classes. Their equipment can also be obtained while playing.',
                                'Added new weapons that can be purchased from merchants or found in the Lands Between.',
                                'Added Tree Sentinel, Silver of Caria, and Funereal Night attire for Torrent. Once found, Torrent’s appearance can be changed at a Site of Grace.',
                                'Added new NPC invasion events in Caelid and Leyndell, Royal Capital. The Leyndell event is unavailable after the capital becomes the Ashen Capital.',
                            ),
                        },
                        {
                            'label': 'Weapons and shields',
                            'details': (
                                'Smithscript Dagger and Rellana’s Twin Blades deal more critical-hit damage.',
                                'Smithscript Axe, Smithscript Spear, and Spear of the Impaler throwing attacks deal more damage and consume less stamina.',
                                'Carian Sorcery Sword Intelligence scaling now improves every damage type.',
                                'Smithscript Greathammer throwing attacks deal more damage, and Golem Fist heavy attacks have greater range.',
                                'Firespark, Lightning, Chilling, Frenzyflame, and Deadly Poison Perfume Bottles deal more damage.',
                                'Many Greatshields received greater guard boost, reduced weight, or both.',
                                'Rakshasa’s Great Katana takes longer to follow with a right-hand attack after attacking with it in the left hand.',
                            ),
                        },
                        {
                            'label': 'Skills and magic',
                            'details': (
                                'Parry performs better and recovers more quickly when used with Daggers, Curved Swords, or Small Shields.',
                                'Storm Wall no longer consumes FP and has improved parry performance.',
                                'Thops’s Barrier has improved parry performance.',
                                'Founding Rain of Stars, Carian Retaliation, Feather of the Divine Bird, and Rain of Fire deal more damage.',
                                'Meteorite and Meteorite of Astel cast faster.',
                                'Gravitational Missile no longer explodes immediately when it touches terrain.',
                                'O, Flame! has greater attack range.',
                            ),
                        },
                        {
                            'label': 'PvP balance',
                            'details': (
                                'Rakshasa’s Great Katana users take more damage from other players while attacking.',
                                'Rugalea’s Roar deals less damage to other players.',
                                'Rotten Breath and Ekzykes’s Decay leave other players unable to move for less time after being hit.',
                            ),
                        },
                        {
                            'label': 'Fixes',
                            'details': (
                                'Great Katana critical hits now deal the intended damage against large enemies.',
                                'Great Katana jumping attacks can no longer be parried.',
                                'On PC, mouse camera control now works during NPC dialogue.',
                                'Resetting keyboard and mouse controls now correctly restores their default settings.',
                            ),
                        },
                    ),
                },
            ),
            'source_note': 'Patch Changes contains only changes to Elden Ring itself. QuestLog feature and calculator updates are published separately in What’s New.',
        }
    return {
        'ready': False,
        'current': '',
        'compared_with': '',
        'summary': 'Reliable patch notes require two complete versions of the same game data. QuestLog currently has only one validated version for this game, so there is nothing trustworthy to compare yet.',
        'groups': (),
        'source_note': 'Patch changes will appear after a second complete game-data version is available and each changed entry can be matched reliably between the two versions.',
    }


@ensure_csrf_cookie
@add_web_user_context
def soulslike_database(request, game_slug=None, forced_category=None):
    """Shared entry point for every supported SoulsLike data catalog."""
    game = str(
        _SOULSLIKE_DATABASE_SLUGS.get(str(game_slug or '').casefold())
        or request.GET.get('game') or 'elden_ring'
    )[:32].casefold()
    game = {
        'no_rest_for_the_wicked': 'nrftw',
        'mortal_shell_ii': 'mortal_shell_2',
        'ms2': 'mortal_shell_2',
        'r2': 'remnant_2',
    }.get(game, game)
    if game == 'elden_ring_convergence':
        return redirect('questlog_web_database_convergence')
    if game in {'erv','elden_ring_vins','elden-ring-vins','vins'}:
        from app.elden_ring_vins.catalog import database
        return database(request,forced_category)
    if game == 'crimson_desert':
        return redirect('questlog_web_database_crimson_desert')
    if game == 'dragons_dogma_2':
        category = str(forced_category or request.GET.get('category') or 'overview')[:32]
        if category != 'weapons':
            return redirect('questlog_web_database_dragons_dogma_2')
        from app.dragons_dogma_2.catalog import builder_catalog
        catalog = builder_catalog(reveal=True) or {}
        database_base_url = _SOULSLIKE_DATABASE_PATHS[game]
        database_categories = (
            {'key': 'overview', 'label': 'Overview', 'href': database_base_url},
            {'key': 'weapons', 'label': 'Weapons', 'href': f'{database_base_url}?category=weapons'},
        )
        return render(request, 'questlog_web/soulslike_database.html', {
            'web_user': request.web_user,
            'active_page': 'soulslike_database',
            'database_game': game,
            'database_game_label': "Dragon's Dogma 2",
            'database_category': 'weapons',
            'database_categories': database_categories,
            'database_category_groups': database_category_groups(
                database_categories, 'weapons'
            ),
            'database_sections': (),
            'database_build_token': '',
            'database_game_options': _SOULSLIKE_DATABASE_GAME_OPTIONS,
            'database_home_url': '/soulslike/dragons-dogma-2/',
            'database_builder_url': '/soulslike/builder/?game=dragons_dogma_2',
            'database_snapshot_ready': bool(catalog),
            'database_uses_regulation': False,
            'database_base_url': database_base_url,
            'database_category_prefix': f'{database_base_url}?category=',
            'database_summary': (
                'Compare weapon attacks, knockdown power, vocation restrictions, '
                'weight, and enhancement availability from the active game data.'
            ),
            'database_patch_history': (),
            'regulation_version': catalog.get('steam_build_id') or 'Current',
            'database_version_label': 'Game build',
            'regulation_sha256': '',
        })
    if game not in {'elden_ring', 'err', 'nrftw', 'mortal_shell_2', 'remnant_2'}:
        game = 'elden_ring'
    database_base_url = (
        '/soulslike/database/?game=nrftw'
        if game == 'nrftw' else _SOULSLIKE_DATABASE_PATHS[game]
    )
    database_category_prefix = (
        f'{database_base_url}{"&" if "?" in database_base_url else "?"}category='
    )
    category = str(request.GET.get('category') or 'overview')[:32]
    if category == 'data' and game in {'nrftw', 'mortal_shell_2'}:
        raise Http404('This database page does not exist')
    build_token = _public_build_token(request.GET.get('build'))

    game_options = _SOULSLIKE_DATABASE_GAME_OPTIONS

    patch_history = _soulslike_database_patch_history(game)

    if game == 'nrftw' and category in {
        'items', 'weapons', 'armor', 'rings', 'quivers', 'runes', 'gems',
        'bosses', 'world',
    }:
        from app.no_rest_for_the_wicked.views import (
            nrftw_armor,
            nrftw_bosses,
            nrftw_gems,
            nrftw_items,
            nrftw_quivers,
            nrftw_rings,
            nrftw_runes,
            nrftw_weapons,
            nrftw_world,
        )
        handlers = {
            'items': nrftw_items,
            'weapons': nrftw_weapons,
            'armor': nrftw_armor,
            'rings': nrftw_rings,
            'quivers': nrftw_quivers,
            'runes': nrftw_runes,
            'gems': nrftw_gems,
            'bosses': nrftw_bosses,
        }
        if category == 'world':
            domain = str(request.GET.get('domain') or '')[:64]
            return nrftw_world(request, domain=domain)
        return handlers[category](request)

    # Non-regulation games share the same database shell while each catalog
    # keeps its own routes, release boundary, counts, and labels.
    if game not in {'elden_ring', 'err'}:
        if game == 'nrftw':
            from app.no_rest_for_the_wicked.releases import active_release, load_dataset, release_summary
            release = active_release() or {}
            release_counts = release_summary() or {}
            catalog = load_dataset('nrftw_items') or {}
            entities = load_dataset('nrftw_entities') or {}
            world = load_dataset('nrftw_world') or {}
            modifiers = load_dataset('nrftw_modifiers') or {}
            elements = load_dataset('nrftw_elements') or {}
            items = catalog.get('items') or []
            counts = {
                'weapons': sum(1 for item in items if item.get('category') == 'weapon'),
                'armor': sum(1 for item in items if item.get('category') == 'armor'),
                'rings': sum(1 for item in items if item.get('category') in {'ring', 'trinket'}),
                'quivers': sum(1 for item in items if item.get('category') == 'quiver'),
                'runes': len(modifiers.get('runes') or []),
                'gems': len(elements.get('gems') or []),
                'items': len(items),
                'bosses': release_counts.get('bosses'),
                'world': sum(len(value) for value in world.values() if isinstance(value, list)),
            }
            raw_sections = (
                ('items', 'All Items', 'fa-box-open', f'{database_category_prefix}items', 'Search every item included in the active game version.'),
                ('weapons', 'Weapons', 'fa-khanda', f'{database_category_prefix}weapons', 'Compare weapon classes, requirements, upgrades, damage, runes, and build fit.'),
                ('armor', 'Armor', 'fa-shirt', f'{database_category_prefix}armor', 'Browse armor values, slots, weight, and decoded modifiers.'),
                ('rings', 'Rings', 'fa-ring', f'{database_category_prefix}rings', 'Search rings and their sourced effects.'),
                ('quivers', 'Quivers', 'fa-bullseye', f'{database_category_prefix}quivers', 'Browse quivers and their equipment types.'),
                ('runes', 'Runes', 'fa-gem', f'{database_category_prefix}runes', 'Find compatible runes and inspect their effects.'),
                ('gems', 'Gems', 'fa-diamond', f'{database_category_prefix}gems', 'Compare gems, sockets, and decoded bonuses.'),
                ('bosses', 'Bosses', 'fa-skull', f'{database_category_prefix}bosses', 'Inspect encounters, level-scaled combat profiles, variants, and drops.'),
                ('world', 'World', 'fa-map', f'{database_category_prefix}world', 'Explore regions, activities, vendors, projects, events, and loot sources.'),
            )
            label = 'No Rest for the Wicked'
            home_url = '/soulslike/nrftw/'
            builder_url = '/soulslike/builder/?game=nrftw'
            version = str(release.get('steam_build_id') or 'No active TEST snapshot')
            digest = str(release.get('source_sha256') or release.get('manifest_sha256') or '')
            ready = bool(release)
            summary = 'Weapons, armor, rings, runes, gems, items, encounters, and world data read from the active Early Access extraction.'
            internal_categories = {
                'overview', 'items', 'weapons', 'armor', 'rings', 'quivers',
                'runes', 'gems', 'bosses', 'world', 'patches',
            }
        elif game == 'mortal_shell_2':
            from app.mortal_shell_2.mortal_shell_2_releases import integration_status
            status = integration_status()
            counts = {
                'weapons': status.get('weapon_count'),
                'shells': status.get('shell_count'),
                'tarstones': status.get('tarstone_count'),
                'items': (
                    status.get('item_count') if status.get('items_ready') else None
                ),
                'bosses': status.get('boss_count'),
            }
            raw_sections = (
                ('weapons', 'Weapons', 'fa-khanda', f'{database_category_prefix}weapons', 'Compare all weapons and their complete upgrade progression.'),
                ('shells', 'Shells', 'fa-mask-face', f'{database_category_prefix}shells', 'Review Shell stats, Bonds, ability trees, and calculated upgrades.'),
                ('tarstones', 'Tarstones', 'fa-gem', f'{database_category_prefix}tarstones', 'Search weapon and support Tarstones by slot, level, and decoded effect.'),
            )
            if status.get('items_ready'):
                raw_sections += (
                    ('items', 'Items', 'fa-box-open', '/soulslike/mortal-shell-2/items/', 'Browse the currently available player-facing items.'),
                )
            raw_sections += (
                ('bosses', 'Bosses', 'fa-skull', f'{database_category_prefix}bosses', 'Inspect source-identified bosses, minibosses, rewards, and combat values.'),
            )
            label = 'Mortal Shell II'
            home_url = '/soulslike/mortal-shell-2/'
            builder_url = '/soulslike/builder/?game=mortal_shell_2'
            version = str((status.get('release') or {}).get('steam_build_id') or 'No active TEST snapshot')
            digest = str((status.get('release') or {}).get('manifest_sha256') or '')
            ready = bool(status.get('release_active'))
            summary = 'Browse the currently supported weapons, Shells, Tarstones, bosses, upgrades, and combat values.'
            internal_categories = {
                'overview', 'weapons', 'shells', 'tarstones', 'bosses',
                'patches',
            }
        else:
            from app.remnant_2.catalog import CATEGORIES as r2_categories
            from app.remnant_2.catalog import catalog as r2_catalog
            from app.remnant_2.catalog import category_counts as r2_category_counts
            from app.remnant_2.catalog import release_status as r2_release_status
            r2_status = r2_release_status()
            counts = r2_category_counts()
            r2_icons = {
                'weapons': 'fa-crosshairs', 'armor': 'fa-shirt',
                'rings': 'fa-ring', 'amulets': 'fa-medal',
                'archetypes': 'fa-user-group', 'skills': 'fa-bolt',
                'perks': 'fa-star', 'traits': 'fa-chart-line',
                'mods_mutators': 'fa-gears', 'relics': 'fa-heart',
                'relic_fragments': 'fa-gem', 'engrams': 'fa-id-card',
                'consumables': 'fa-flask', 'materials': 'fa-cubes-stacked',
                'quest_items': 'fa-key', 'bosses': 'fa-skull',
                'difficulties': 'fa-gauge-high', 'aberrations': 'fa-virus',
                'affixes': 'fa-wand-magic-sparkles', 'boss_rush': 'fa-skull-crossbones',
                'prisms': 'fa-gem',
            }
            r2_descriptions = {
                'weapons': 'Browse melee weapons, hand guns, long guns, built-in mods, handling, and firing values.',
                'armor': 'Build a four-piece loadout from the armor records supplied by this game build.',
                'rings': 'Search rings and inspect their extracted static constants.',
                'amulets': 'Compare amulets, descriptions, and extracted static constants.',
                'archetypes': 'Choose primary and secondary Archetypes for a loadout.',
                'skills': 'Browse Archetype skills, durations, charges, cooldowns, and effects.',
                'perks': 'Review Archetype perks and their player-facing descriptions.',
                'traits': 'Plan trait allocation from the installed game catalog.',
                'mods_mutators': 'Browse weapon mods and ranged or melee mutators.',
                'relics': 'Choose a Relic and inspect its use effects.',
                'relic_fragments': 'Compare Relic Fragment stats and build values.',
                'engrams': 'Browse the items that unlock Archetypes.',
                'consumables': 'Browse shipped consumables and their extracted effects.',
                'materials': 'Find crafting materials and their acquisition relationships.',
                'quest_items': 'Review shipped quest items from the current game build.',
                'bosses': 'Inspect resolved boss health and base resistance records. Post-mitigation matchup scores remain validation-gated.',
                'difficulties': 'Compare exact campaign health, damage, drop, healing, and experience scaling.',
                'aberrations': 'Browse Aberration enemy variants, combat stats, possible affixes, and matchup links.',
                'affixes': 'Browse the normalized boss and Aberration modifiers used by the extracted spawn pools.',
                'boss_rush': 'Plan around all three modes, twenty scaling stages, and the extracted upgrade pool.',
                'prisms': 'Browse unique Prisms, normal bonuses, fusion bonuses, and legendary effects.',
            }
            raw_sections = tuple(
                (key, title, r2_icons[key], f'{database_category_prefix}{key}', r2_descriptions[key])
                for key, (title, unused_filename) in r2_categories.items()
            )
            label = 'Remnant 2'
            home_url = '/soulslike/r2/'
            builder_url = '/soulslike/builder/?game=remnant_2'
            # The numeric Steam build remains internal provenance. It is not a
            # meaningful version label for players browsing the database.
            version = 'Current'
            digest = ''
            ready = r2_status['ready']
            summary = 'Explore the Remnant 2 catalog, original in-game icons, extracted combat data, and build tools.'
            internal_categories = {'overview', 'patches', *r2_categories.keys()}

        sections = tuple({
            'key': key, 'label': section_label, 'icon': icon, 'href': href,
            'count': counts.get(key), 'description': description,
        } for key, section_label, icon, href, description in raw_sections)
        sections += ({
            'key': 'patches', 'label': 'Patch Changes', 'icon': 'fa-code-compare',
            'href': f'{database_category_prefix}patches',
            'count': None,
            'description': 'Compare validated snapshots and see exactly what changed, what was added, and what remains unknown.',
        },)
        if category not in internal_categories:
            category = 'overview'
        database_categories = (
            {'key': 'overview', 'label': 'Overview', 'href': database_base_url},
        ) + tuple(
            {'key': row['key'], 'label': row['label'], 'href': row['href']}
            for row in sections
        )
        context = {
            'web_user': request.web_user,
            'active_page': 'soulslike_database',
            'database_game': game,
            'database_game_label': label,
            'database_category': category,
            'database_categories': database_categories,
            'database_category_groups': database_category_groups(
                database_categories, category
            ),
            'database_sections': sections,
            'database_build_token': '',
            'database_game_options': game_options,
            'database_home_url': home_url,
            'database_builder_url': builder_url,
            'database_snapshot_ready': ready,
            'database_uses_regulation': False,
            'database_base_url': database_base_url,
            'database_category_prefix': database_category_prefix,
            'database_summary': summary,
            'database_patch_history': patch_history,
            'regulation_version': version,
            'database_version_label': (
                'Data release' if game == 'remnant_2' else 'Game version'
            ),
            'regulation_sha256': digest,
        }
        if game == 'remnant_2':
            context.update({
                'r2_catalog_rows': list(r2_catalog(category)) if category in r2_categories else [],
                'r2_catalog_label': r2_categories.get(category, ('', ''))[0],
                'r2_release_status': r2_status,
            })
        elif game == 'mortal_shell_2' and category == 'weapons':
            # Enshrouded renders each weapon's enhancement data from the page
            # context. Do the same for MS2 so Tarstone cards do not depend on
            # a second manifest/download join in the browser.
            from .views_soulslike_data import _dataset_payload
            ms2_payload = _dataset_payload('ms2_reference') or {}
            context['ms2_weapon_catalog_payload'] = {
                'schema_version': ms2_payload.get('schema_version'),
                'dataset': ms2_payload.get('dataset'),
                'game': ms2_payload.get('game'),
                'steam_build_id': ms2_payload.get('steam_build_id'),
                'release_id': ms2_payload.get('release_id'),
                'weapons': ms2_payload.get('weapons') or [],
                'weapon_tarstones': ms2_payload.get('weapon_tarstones') or [],
            }
        return render(request, 'questlog_web/soulslike_database.html', context)

    categories = tuple(
        {
            'key': key,
            'label': label,
            'href': (
                f'{database_category_prefix}{key}'
                f'{"&build=" + build_token if build_token else ""}'
            ),
        }
        for key, label in (
            ('overview', 'Overview'), ('weapons', 'Weapons'),
            ('affinities', 'Affinities'),
            ('armor', 'Armor'), ('talismans', 'Talismans'),
            ('spells', 'Magic'), ('ashes', 'Ashes of War'),
            ('classes', 'Classes'), ('spirits', 'Spirit Ashes'),
            ('tears', 'Crystal Tears'), ('locations', 'Locations & Dungeons'),
            ('goods', 'Items & Goods'), ('items', 'Quest & Key Items'),
            ('npcs', 'NPCs'), ('quests', 'Quests'), ('bosses', 'Bosses'),
            ('patches', 'Patch Changes'),
        )
    )
    map_href = (
        '/soulslike/database/elden-ring-reforged/map/'
        if game == 'err' else '/soulslike/database/elden-ring/map/'
    )
    categories = categories[:1] + ({
        'key': 'map', 'label': 'Interactive Map', 'href': map_href,
    },) + categories[1:]
    if category == 'map':
        return redirect(map_href)
    if game == 'err':
        err_categories = (
            ('difficulty', 'Difficulty & Challenges'),
            ('enkindling', 'Enkindling'),
            ('fortunes', 'Fortunes'),
            ('curios', 'Curios'),
            ('runeforging', 'Runeforging'),
        )
        patch_index = next(
            index for index, row in enumerate(categories)
            if row['key'] == 'patches'
        )
        err_rows = tuple({
            'key': key,
            'label': label,
            'href': (
                f'{database_category_prefix}{key}'
                f'{"&build=" + build_token if build_token else ""}'
            ),
        } for key, label in err_categories)
        categories = categories[:patch_index] + err_rows + categories[patch_index:]
    if category not in {row['key'] for row in categories}:
        category = 'overview'
    regulation = (
        _err_builder_regulation()
        if game == 'err' else _vanilla_builder_regulation()
    )
    verified_counts = {
        'weapons': len(regulation.get('weapons', {})),
        'armor': len(regulation.get('armor', {})),
        'talismans': len(regulation.get('talismans', {})),
        'spells': len(regulation.get('magic', {})),
        'ashes': len(_aow_regulation_entries(game)),
        'classes': len(regulation.get('classes', [])),
        'affinities': len(_boss_affinity_choices(game, 'all')),
        'items': sum(
            row.get('kind') == 'Key item'
            and not str(row.get('name') or '').startswith('[DEV]')
            for row in catalog_rows(game, 'goods')
        ),
        'locations': len(catalog_rows(game, 'locations')),
        'goods': len(catalog_rows(game, 'goods')),
        'npcs': len(catalog_rows(game, 'npcs')),
        'quests': len(catalog_rows(game, 'quests')),
    }
    database_sections = (
        {'key': 'map', 'label': 'Interactive Map', 'icon': 'fa-map-location-dot',
         'count': None,
         'href': map_href,
         'description': 'Explore the Lands Between and Realm of Shadow with verified treasure placements.'},
        {'key': 'weapons', 'label': 'Weapons', 'icon': 'fa-khanda',
         'count': verified_counts['weapons'],
         'description': 'Compare damage, scaling, requirements, affinities, and exact maximum-upgrade AR against your build.'},
        {'key': 'affinities', 'label': 'Affinities', 'icon': 'fa-fire-flame-curved',
         'count': verified_counts['affinities'],
         'description': 'See every upgrade path the selected game version permits, its damage types, and how many weapons support it.'},
        {'key': 'armor', 'label': 'Armor', 'icon': 'fa-shirt',
         'count': verified_counts['armor'],
         'description': 'Search defense, resistance, poise, and weight from the selected game version.'},
        {'key': 'talismans', 'label': 'Talismans', 'icon': 'fa-gem',
         'count': verified_counts['talismans'],
         'description': 'Find effects and distinguish decoded calculation modifiers from descriptive catalog text.'},
        {'key': 'spells', 'label': 'Magic', 'icon': 'fa-wand-sparkles',
         'count': verified_counts['spells'],
         'description': 'Browse sorceries and incantations by school, FP cost, slots, and requirements.'},
        {'key': 'ashes', 'label': 'Ashes of War', 'icon': 'fa-burst',
         'count': verified_counts['ashes'],
         'description': 'Inspect verified FP costs, affinities, and weapon compatibility.'},
        {'key': 'classes', 'label': 'Starting Classes', 'icon': 'fa-user-shield',
         'count': verified_counts['classes'],
         'description': 'Compare starting levels and attributes before committing a journey to a class.'},
        {'key': 'spirits', 'label': 'Spirit Ashes', 'icon': 'fa-ghost',
         'count': None,
         'description': 'Search summon costs, behavior, and currently documented acquisition details.'},
        {'key': 'tears', 'label': 'Crystal Tears', 'icon': 'fa-flask',
         'count': None,
         'description': 'Review Physick effects and the deterministic modifiers included in build calculations.'},
        {'key': 'locations', 'label': 'Locations & Dungeons', 'icon': 'fa-dungeon',
         'count': verified_counts['locations'],
         'description': 'Explore interior locations with their bosses, resident enemies, fixed pickups, chests, quests, and map links.'},
        {'key': 'goods', 'label': 'Items & Goods', 'icon': 'fa-box-open',
         'count': verified_counts['goods'],
         'description': 'Browse usable items, materials, key items, remembrances, runes, tears, and other public goods.'},
        {'key': 'items', 'label': 'Quest & Key Items', 'icon': 'fa-key',
         'count': verified_counts['items'],
         'description': 'Browse the selected game version’s quest objects, keys, bell bearings, books, scrolls, and other progression items.'},
        {'key': 'npcs', 'label': 'NPCs', 'icon': 'fa-user-group',
         'count': verified_counts['npcs'],
         'description': 'Find named characters and every known appearance included in the world-map catalog.'},
        {'key': 'quests', 'label': 'Quests', 'icon': 'fa-route',
         'count': verified_counts['quests'],
         'description': 'Follow complete quest routes and see their characters, connected items, rewards, and mapped steps.'},
        {'key': 'bosses', 'label': 'Bosses', 'icon': 'fa-skull',
         'count': None,
         'description': 'Compare HP, stance, damage negation, and status resistance when exact encounter rows are available.'},
        {'key': 'patches', 'label': 'Patch Changes', 'icon': 'fa-code-compare',
         'count': None,
         'description': 'Review named additions, removals, and gameplay changes between verified game versions.'},
    )
    if game == 'err':
        database_sections = database_sections[:-1] + (
            {'key': 'difficulty', 'label': 'Difficulty & Challenges',
             'icon': 'fa-gauge-high', 'count': 11,
             'description': 'Compare all seven difficulty modes, four challenge options, and the verified enemy-scaling ladders.'},
            {'key': 'enkindling', 'label': 'Enkindling', 'icon': 'fa-burst',
             'count': 39, 'description': 'Browse Enkindling affixes, rarity tiers, eligible affinities, and calculated static effects.'},
            {'key': 'fortunes', 'label': 'Fortunes', 'icon': 'fa-clover',
             'count': None, 'description': 'Compare main and minor Fortunes, their benefits, drawbacks, unlocks, and calculated modifiers.'},
            {'key': 'curios', 'label': 'Curios', 'icon': 'fa-eye',
             'count': 9, 'description': 'Explore Shadowed Curios, activation triggers, rank effects, and acquisition information.'},
            {'key': 'runeforging', 'label': 'Runeforging', 'icon': 'fa-hammer',
             'count': None, 'description': 'Inspect Great Rune categories, forge costs, limits, and every decoded Binding Rune.'},
            database_sections[-1],
        )
    return render(request, 'questlog_web/soulslike_database.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_database',
        'database_game': game,
        'database_game_label': (
            'Elden Ring Reforged' if game == 'err' else 'Elden Ring'
        ),
        'database_category': category,
        'database_categories': categories,
        'database_category_groups': database_category_groups(
            categories, category
        ),
        'database_sections': database_sections,
        'database_build_token': build_token,
        'database_game_options': game_options,
        'database_home_url': (
            '/soulslike/err/' if game == 'err' else '/soulslike/elden-ring/'
        ),
        'database_builder_url': (
            f'/soulslike/builder/?game={game}'
            f'{"&load=" + build_token if build_token else ""}'
        ),
        'database_snapshot_ready': True,
        'database_uses_regulation': True,
        'database_base_url': database_base_url,
        'database_category_prefix': database_category_prefix,
        'database_summary': (
            'Weapons, armor, talismans, magic, classes, upgrades, and boss combat data from the selected game version.'
        ),
        'database_patch_history': patch_history,
        'err_difficulty_contract': (
            err_difficulty_challenge_contract()
            if game == 'err' and category == 'difficulty' else None
        ),
        'regulation_version': regulation['regulation_version'],
        'regulation_sha256': (
            regulation.get('regulation_sha256')
            or regulation.get('source_manifest_sha256', '')
        ),
    })

def _weapon_acquisition_source_label(source_type):
    return {
        'enemy_drop': 'Enemy drop',
        'map_pickup': 'Map pickup',
        'shop': 'Purchased',
    }.get(source_type, 'Acquisition source')


_ROUNDTABLE_HOLD_WEAPON_ACQUISITIONS = {
    'Cipher Pata': {
        'source_type': 'map_pickup',
        'label': 'Treasure in Roundtable Hold',
        'description': 'Found inside Roundtable Hold.',
    },
    "Crepus's Black-Key Crossbow": {
        'source_type': 'map_pickup',
        'label': 'Treasure in Roundtable Hold',
        'description': 'Found inside Roundtable Hold.',
    },
}


# This weapon is a purchase in the supplied ERR shop data. The same numeric
# lot is not an evidence-backed world pickup, so never inherit its unrelated
# supplemental map label or coordinates.
_ERR_EXACT_WEAPON_ACQUISITION_OVERRIDES = {
    'Scepter of Serenity': ({
        'source_type': 'shop',
        'source_id': 50001227,
        'label': shop_route(50001227)[0],
        'description': shop_route(50001227)[1],
        'price': 10,
        'currency': 'Starlight Tokens',
    },),
}


def _weapon_map_url(game, weapon_name, acquisitions):
    slug = 'elden-ring-reforged' if game == 'err' else 'elden-ring'
    params = {'q': weapon_name, 'kinds': 'weapon', 'focus': 1}
    mapped = next((
        row for row in acquisitions
        if row.get('map_layer') and row.get('map_x') is not None
        and row.get('map_y') is not None
    ), None)
    if not mapped:
        return next((place["map_url"] for row in acquisitions
                     for place in row.get("placements") or () if _is_acquisition_map_url(game, place.get("map_url"))), '')
    params['kinds'] = mapped.get('map_kind') or mapped.get('kind') or 'weapon'
    params.update({
        'layer': mapped['map_layer'],
        'x': round(float(mapped['map_x'])),
        'y': round(float(mapped['map_y'])),
        'zoom': 6,
    })
    if mapped.get('marker_id'):
        params['marker'] = str(mapped['marker_id'])[:190]
    return f'/soulslike/database/{slug}/map/?' + urlencode(params)


@lru_cache(maxsize=1200)
def weapon_acquisition_records(game, canonical_name, regulation_id=None):
    """Return the same evidence-backed weapon acquisitions used by detail pages."""
    if game == 'err':
        from .err_remaining_event_routes import REMAINING_EVENT_ROUTES
        from .er_err_weapon_release import weapon_record

        record = weapon_record(game, canonical_name, regulation_id)
        if record and (('weapon', record['id']) in REMAINING_EVENT_ROUTES or record['id'] == 17080000):
            return tuple(weapon_player_profile(game, canonical_name, regulation_id).get('acquisitions', ()))
    if game == 'err' and canonical_name == 'Lizard Greatsword':
        # The reviewed exact-actor correction supersedes older supplemental joins.
        return tuple(weapon_player_profile(game, canonical_name).get('acquisitions', ()))
    if game == 'err' and canonical_name in {'Scripture Wooden Shield', 'Iron Roundshield'}:
        profile = weapon_player_profile(game, canonical_name)
        if profile.get('release_versions', {}).get('acquisition_version') == '2.3.8.1':
            # These shop/drop bindings changed in the current handoff. Older
            # supplemental catalog rows must not reintroduce the removed source.
            mapped = map_item_acquisitions(game, 'weapon', canonical_name)
            if mapped:
                return tuple({
                    **row,
                    'source_label': _weapon_acquisition_source_label(row.get('source_type')),
                } for row in mapped)
            return tuple(profile.get('acquisitions', ()))
    if (game == 'err' and canonical_name not in _ERR_EXACT_WEAPON_ACQUISITION_OVERRIDES
            and canonical_name not in _ROUNDTABLE_HOLD_WEAPON_ACQUISITIONS):
        profile = weapon_player_profile(game, canonical_name)
        methods = [row for row in profile.get('acquisitions', ()) if row['source_type'] != 'classified_no_marker']
        if methods:
            priority = {'talk_reward': 0, 'remembrance_shop': 1, 'merchant': 2,
                        'event_reward': 3, 'treasure': 4, 'npc_map_lot': 5, 'enemy_drop': 6}
            return tuple(sorted(methods, key=lambda row: (
                row['source_label'] == 'Chance from a fixed pickup', priority.get(row['source_type'], 7),
            )))
    acquisitions = []
    for row in map_item_acquisitions(game, 'weapon', canonical_name):
        entry = dict(row)
        entry['source_label'] = _weapon_acquisition_source_label(
            entry.get('source_type')
        )
        acquisitions.append(entry)
    if game == 'elden_ring':
        named_rewards = [
            row for row in weapon_player_profile(game, canonical_name, regulation_id).get('acquisitions', ())
            if row.get('source_type') in {'named_event_reward', 'forge_altar'}
        ]
        if named_rewards:
            named_lots = {lot for row in named_rewards for lot in row['source_ids']}
            acquisitions = named_rewards + [
                row for row in acquisitions
                if row.get('source_type') != 'event_reward' or row.get('source_id') not in named_lots
            ]
    roundtable_acquisition = _ROUNDTABLE_HOLD_WEAPON_ACQUISITIONS.get(
        canonical_name
    )
    if roundtable_acquisition and not acquisitions:
        entry = dict(roundtable_acquisition)
        entry['source_label'] = _weapon_acquisition_source_label(
            entry.get('source_type')
        )
        acquisitions.append(entry)
    if game == 'err':
        supplemental_rows = list(_err_supplemental().get(
            'weapon_acquisition', {}
        ).get(canonical_name, []))
        if roundtable_acquisition:
            supplemental_rows = []
        for row in supplemental_rows:
            entry = dict(row)
            entry['source_label'] = _weapon_acquisition_source_label(
                entry.get('source_type')
            )
            if entry.get("source_type") == "shop" and isinstance(entry.get("source_id"), int):
                if route := shop_route(entry["source_id"]):
                    entry["label"], entry["description"] = route
            if not any(
                current.get('source_type') == entry.get('source_type')
                and current.get('source_id') == entry.get('source_id')
                for current in acquisitions
            ):
                acquisitions.append(entry)
        exact_override = _ERR_EXACT_WEAPON_ACQUISITION_OVERRIDES.get(
            canonical_name
        )
        if exact_override:
            acquisitions = []
            for row in exact_override:
                entry = dict(row)
                entry['source_label'] = _weapon_acquisition_source_label(
                    entry.get('source_type')
                )
                acquisitions.append(entry)
    if not acquisitions:
        # An off-world exchange/interior remains useful evidence even when it
        # cannot safely become an atlas marker. The API uses this resolver too.
        acquisitions = [{
            **row,
            'source_label': _weapon_acquisition_source_label(row.get('source_type')),
        } for row in weapon_player_profile(game, canonical_name).get('acquisitions', ())]
    return tuple(acquisitions)


@ensure_csrf_cookie
@add_web_user_context
def soulslike_weapon_detail(request, weapon_name, game_id=None):
    """Version-pinned weapon detail and deterministic AR comparison page."""
    if not weapon_name or len(weapon_name) > 160:
        raise Http404('Weapon not found')
    game = str(game_id or request.GET.get('game') or 'elden_ring')[:32]
    if game == 'dragons_dogma_2':
        from app.dragons_dogma_2.catalog import builder_catalog
        from app.dragons_dogma_2.game_wiki import reveal_requested
        from app.dragons_dogma_2.views import _dd2_map_facts
        catalog = builder_catalog(reveal=True) or {}
        canonical_name = next(
            (
                row.get('name') for row in catalog.get('weapons', ())
                if _builder_name_key(row.get('name')) == _builder_name_key(weapon_name)
            ),
            None,
        )
        weapon = next(
            (row for row in catalog.get('weapons', ()) if row.get('name') == canonical_name),
            None,
        )
        if not weapon:
            raise Http404('Weapon not found')
        map_facts = (
            _dd2_map_facts({
                'stable_id': weapon.get('id'),
                'entity_type': 'weapon',
                'payload': weapon,
            }, reveal_spoilers=reveal_requested(request))
            if hasattr(request, 'session') else None
        )
        profile = next(
            (
                row for row in catalog.get('enhancements', ())
                if row.get('id') == weapon.get('enhancement_profile_id')
            ),
            {},
        )
        style_labels = {
            str(row.get('id')): row.get('name')
            for row in catalog.get('enhancement_styles', ())
        }
        combat = weapon.get('combat') or {}
        rows = [{
            'affinity_label': 'Base weapon',
            'upgrade_level': 0,
            'physical_attack': combat.get('physical_attack', 0),
            'magick_attack': combat.get('magick_attack', 0),
            'knockdown_power': combat.get('knockdown_power', 0),
            'weight': weapon.get('weight_kg') or 0,
            'requirement_label': weapon.get('requirement_label') or 'Any vocation',
            'step_changes': [],
        }]
        for step in sorted(
            profile.get('steps') or (),
            key=lambda row: (int(row.get('rank') or 0), str(row.get('style_name') or '')),
        ):
            deltas = step.get('stat_deltas') or {}
            style_id = str(step.get('style_id') or '')
            rows.append({
                'affinity_label': (
                    step.get('style_name') or style_labels.get(style_id)
                    or style_id.replace('_', ' ').title() or 'Enhancement'
                ),
                'upgrade_level': int(step.get('rank') or 0),
                'physical_attack': deltas.get('physical_attack', 0),
                'magick_attack': deltas.get('magick_attack', 0),
                'knockdown_power': deltas.get('knockdown_power', 0),
                'weight': weapon.get('weight_kg') or 0,
                'requirement_label': weapon.get('requirement_label') or 'Any vocation',
                'step_changes': [
                    {'label': label, 'value': value}
                    for label, value in (
                        ('Physical attack', deltas.get('physical_attack')),
                        ('Magick attack', deltas.get('magick_attack')),
                        ('Knockdown power', deltas.get('knockdown_power')),
                    ) if value not in (None, 0)
                ],
            })
        return render(request, 'questlog_web/soulslike_weapon_detail.html', {
            'web_user': request.web_user,
            'active_page': 'soulslike_database',
            'database_game': game,
            'database_game_options': _SOULSLIKE_DATABASE_GAME_OPTIONS,
            'database_game_label': "Dragon's Dogma 2",
            'database_base_url': _SOULSLIKE_DATABASE_PATHS[game],
            'weapon_name': canonical_name,
            'weapon_is_fixed': True,
            'weapon_upgrade_level': 0,
            'weapon_upgrade_levels': (),
            'weapon_max_upgrade': 4 if profile else 0,
            'weapon_upgrade_material': 'Enhancement styles',
            'weapon_acquisition': (),
            'affinity_rows': rows,
            'calculator_stats': {},
            'database_build_token': '',
            'regulation_version': catalog.get('steam_build_id') or 'Current',
            'regulation_sha256': '',
            'dd2_weapon_detail': True,
            'dd2_weapon_description': weapon.get('description') or '',
            'dd2_map_facts': map_facts,
            'spoilers_revealed': (
                reveal_requested(request) if hasattr(request, 'session') else False
            ),
            'spoiler_control_kind': 'exploration',
        })
    if game not in {'elden_ring', 'err'}:
        game = 'elden_ring'
    regulation = (
        _err_builder_regulation()
        if game == 'err' else _vanilla_builder_regulation()
    )
    canonical_name = next(
        (name for name in regulation.get('weapons', {})
         if _builder_name_key(name) == _builder_name_key(weapon_name)),
        None,
    )
    if (
        canonical_name is None
        and game == 'err'
        and _builder_name_key(weapon_name) == _builder_name_key('Brass Dagger')
        and 'Erdsteel Dagger' in regulation.get('weapons', {})
    ):
        canonical_name = 'Erdsteel Dagger'
    if canonical_name is None:
        needle = _builder_name_key(weapon_name)
        is_map_entry = any(
            (
                marker.get('kind') == 'weapon'
                and _builder_name_key(marker.get('label')) == needle
            ) or any(
                item.get('category') == 'weapon'
                and _builder_name_key(item.get('name')) == needle
                for item in marker.get('loot', [])
            )
            for marker in map_payload(game).get('markers', [])
        )
        if is_map_entry:
            map_slug = (
                'elden-ring-reforged' if game == 'err' else 'elden-ring'
            )
            return redirect(
                f'/soulslike/database/{map_slug}/map/?'
                + urlencode({'q': weapon_name})
            )
        raise Http404('Weapon not found')
    variants = regulation['weapons'][canonical_name]
    game_key = 'err' if game == 'err' else 'elden_ring'
    weapon_rules = _soulslike_aow_regulation()['games'][game_key][
        'weapon_rules'
    ]
    weapon_rule = next(
        (
            values for name, values in weapon_rules.items()
            if _builder_name_key(name) == _builder_name_key(canonical_name)
        ),
        {},
    )
    standard_variant = variants.get('Standard') or next(iter(variants.values()), {})
    weapon_native_skill = deepcopy(weapon_rule.get('native_skill') or {})
    weapon_native_skill['description'] = standard_variant.get(
        'skill_description', ''
    )
    weapon_is_fixed = bool(weapon_rule.get('disable_gem_attr'))
    weapon_max_upgrade = max(
        (
            int(variant.get('max_upgrade') or 0)
            for variant in variants.values()
        ),
        default=0,
    )
    weapon_upgrade_level = safe_int(
        request.GET.get('upgrade'), weapon_max_upgrade,
        0, weapon_max_upgrade,
    )
    if weapon_max_upgrade == 10:
        weapon_upgrade_material = 'Somber Smithing Stones'
    elif weapon_max_upgrade == 25:
        weapon_upgrade_material = 'Smithing Stones'
    else:
        weapon_upgrade_material = 'Cannot be upgraded'
    stats = {
        key: safe_int(request.GET.get(key), 10, 1, 99)
        for key in (
            'vigor', 'mind', 'endurance', 'strength', 'dexterity',
            'intelligence', 'faith', 'arcane',
        )
    }
    damage_labels = {'0': 'Physical', '1': 'Magic', '2': 'Fire',
                     '3': 'Lightning', '4': 'Holy'}
    from .weapon_status_application import weapon_status_application
    affinity_rows = []
    for affinity, variant in variants.items():
        reinforce = regulation.get('reinforce', {}).get(
            str(variant.get('reinforce_type_id')), {}
        )
        max_level = int(
            variant.get('max_upgrade') or reinforce.get('max_level') or 0
        )
        selected_level = min(weapon_upgrade_level, max_level)
        levels = reinforce.get('levels') or []
        if isinstance(levels, list) and levels:
            selected_reinforce = levels[min(selected_level, len(levels) - 1)]
        elif isinstance(levels, dict):
            selected_reinforce = (
                levels.get(str(selected_level))
                or levels.get(selected_level)
                or {}
            )
        else:
            selected_reinforce = reinforce
        attack_mult = selected_reinforce.get('attack') or {}
        base_attack = {
            damage_labels[key]: int(float(value or 0))
            for key, value in (variant.get('attack') or {}).items()
            if float(value or 0) > 0
        }
        selected_attack = {
            damage_labels[key]: int(
                float(value or 0) * float(attack_mult.get(key, 1) or 1)
                + 0.000000001
            )
            for key, value in (variant.get('attack') or {}).items()
            if float(value or 0) > 0
        }
        attack_progression = [
            {'type': attack_type, 'base': value,
             'selected': selected_attack[attack_type]}
            for attack_type, value in base_attack.items()
        ]
        base_scaling = _variant_scaling_at_level(
            regulation, variant, game, 0
        )
        selected_scaling = _variant_scaling_at_level(
            regulation, variant, game, selected_level
        )
        calculated = _regulation_weapon_ar(
            regulation, variant, stats, game, selected_level
        )
        affinity_rows.append({
            'affinity': affinity,
            'affinity_label': affinity,
            'sorcery_scaling': calculated.get('sorcery_scaling'),
            'incantation_scaling': calculated.get('incantation_scaling'),
            'status_application': weapon_status_application(game, canonical_name, affinity, calculated.get('status_buildup') or {}),
            'regulation_id': variant.get('regulation_id'),
            'upgrade_level': calculated['upgrade_level'],
            'max_upgrade': max_level,
            'weight': variant.get('weight', 0),
            'requirements': variant.get('requirements') or {},
            'base_attack': base_attack,
            'selected_attack': selected_attack,
            'attack_progression': attack_progression,
            'base_scaling': base_scaling['grades'],
            'selected_scaling': selected_scaling['grades'],
            'ar': calculated['ar'],
            'ar_breakdown': {
                damage_labels[key]: value
                for key, value in calculated['breakdown'].items()
            },
            'status_buildup': [
                {
                    'label': _WEAPON_STATUS_LABELS.get(
                        key, str(key).replace('_', ' ').title(),
                    ),
                    'value': value,
                }
                for key, value in calculated.get('status_buildup', {}).items()
            ],
            'status_arcane_multiplier': calculated.get(
                'status_arcane_multiplier', 1.0,
            ),
            'requirements_met': calculated['requirements_met'],
            'unmet': calculated['unmet'],
        })
    affinity_rows.sort(
        key=lambda row: (-row['ar'], row['affinity'] != 'Standard', row['affinity'])
    )
    player_profile = weapon_player_profile(game, canonical_name)
    if skill := player_profile.get('source', {}).get('skill'):
        if skill.get('id') != weapon_native_skill.get('sword_arts_id'):
            weapon_native_skill = {}
        weapon_native_skill['name'] = skill.get('name')
    # Use the canonical acquisition resolver here as well as on the map.  The
    # catalog projection deliberately classifies global utility shop rows as
    # non-map evidence, while this resolver also carries reviewed exceptions
    # such as Scepter of Serenity and the exact Stoneshield Claws marker.
    weapon_acquisition = weapon_acquisition_records(game, canonical_name)
    build_token = _public_build_token(request.GET.get('build'))
    return render(request, 'questlog_web/soulslike_weapon_detail.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_database',
        'database_game': game,
        'database_game_options': _SOULSLIKE_DATABASE_GAME_OPTIONS,
        'database_game_label': (
            'Elden Ring Reforged' if game == 'err' else 'Elden Ring'
        ),
        'database_base_url': _SOULSLIKE_DATABASE_PATHS[game],
        'weapon_name': canonical_name,
        'weapon_icon_url': item_icon_url(game, 'weapon', canonical_name),
        'weapon_description': standard_variant.get('description', ''),
        'weapon_lore': player_profile.get('lore', ''),
        'weapon_release_versions': player_profile.get('release_versions', {}),
        'weapon_effects': player_profile.get('effects', ()),
        'weapon_remembrance': player_profile.get('remembrance'),
        'weapon_class': standard_variant.get('weapon_class', ''),
        'weapon_guard': standard_variant.get('guard') or {},
        'weapon_native_skill': weapon_native_skill,
        'weapon_map_url': (
            _weapon_map_url(game, canonical_name, weapon_acquisition)
            or player_profile.get('map_url')
        ),
        'weapon_is_fixed': weapon_is_fixed,
        'weapon_upgrade_level': weapon_upgrade_level,
        'weapon_upgrade_levels': range(weapon_max_upgrade + 1),
        'weapon_max_upgrade': weapon_max_upgrade,
        'weapon_upgrade_material': weapon_upgrade_material,
        'weapon_acquisition': weapon_acquisition,
        'affinity_rows': affinity_rows,
        'calculator_stats': stats,
        'database_build_token': build_token,
        'regulation_version': regulation['regulation_version'],
        'regulation_sha256': (
            regulation.get('regulation_sha256')
            or regulation.get('source_manifest_sha256', '')
        ),
    })

def _boss_damage_summary(combat, *, physical_label=None):
    """Build the shared damage comparisons from the supplied game profile."""
    if physical_label is None:
        physical_label = 'Standard' if combat.get('scope') == 'player_style_source_profile' else 'Physical'
    damage_rows = []
    negations = combat.get('damage_negation') or {}
    for key in (
        'physical', 'strike', 'slash', 'pierce',
        'magic', 'fire', 'lightning', 'holy',
    ):
        if key not in negations:
            continue
        negation = float(negations[key] or 0)
        multiplier = round(1 - (negation / 100), 3)
        if negation < 0:
            response_label = f'{abs(negation):g}% weakness'
            response_detail = f'Takes {abs(negation):g}% bonus damage'
            response_key = 'weakness'
        elif negation > 0:
            response_label = f'{negation:g}% absorbed'
            response_detail = f'Reduces damage by {negation:g}%'
            response_key = 'absorbed'
        else:
            response_label = 'Neutral'
            response_detail = 'No absorption or weakness'
            response_key = 'neutral'
        damage_rows.append({
            'key': key,
            'label': physical_label if key == 'physical' else key.title(),
            'negation': negation,
            'gets_through': round(100 - negation, 1),
            'multiplier': multiplier,
            'multiplier_label': f'{multiplier:.2f}×',
            'response_label': response_label,
            'response_detail': response_detail,
            'response_key': response_key,
        })
    damage_rows.sort(key=lambda row: (row['negation'], row['label']))
    best_negation = min(
        (row['negation'] for row in damage_rows), default=0
    )
    best_damage_labels = [
        row['label'] for row in damage_rows
        if row['negation'] == best_negation
    ]
    best_count = len(best_damage_labels)
    damage_meter_max = max(
        100, max((row['gets_through'] for row in damage_rows), default=100)
    )
    for row in damage_rows:
        gets_through = row['gets_through']
        row['meter_value'] = max(0, gets_through)
        row['meter_max'] = damage_meter_max
        row['gap_from_best'] = round(row['negation'] - best_negation, 1)
        if row['gap_from_best'] == 0:
            row['rating'] = row['response_label']
            row['rating_key'] = 'best'
        elif row['response_key'] == 'weakness':
            row['rating'] = row['response_label']
            row['rating_key'] = 'best'
        elif row['response_key'] == 'neutral':
            row['rating'] = 'Neutral'
            row['rating_key'] = 'strong'
        elif gets_through >= 90:
            row['rating'] = 'Lightly absorbed'
            row['rating_key'] = 'strong'
        elif gets_through >= 75:
            row['rating'] = 'Absorbed'
            row['rating_key'] = 'viable'
        elif gets_through >= 50:
            row['rating'] = 'Reduced'
            row['rating_key'] = 'reduced'
        else:
            row['rating'] = 'Heavily resisted'
            row['rating_key'] = 'poor'
    best_damage_label = (
        best_damage_labels[0] if len(best_damage_labels) == 1 else
        ' and '.join(best_damage_labels) if len(best_damage_labels) == 2 else
        f"{', '.join(best_damage_labels[:-1])}, and {best_damage_labels[-1]}"
    ) if best_damage_labels else 'N/A'
    if best_negation < 0:
        best_damage_heading = 'Weak to'
        best_damage_summary = (
            f'Takes {abs(best_negation):g}% extra damage'
        )
    elif best_negation == 0:
        best_damage_heading = 'Neutral to'
        best_damage_summary = 'No damage increase or reduction'
    else:
        best_damage_heading = 'Lowest resistance'
        best_damage_summary = f'Damage reduced by {best_negation:g}%'
    worst_negation = max(
        (row['negation'] for row in damage_rows), default=0
    )
    worst_damage_rows = [
        row for row in damage_rows if row['negation'] == worst_negation
    ]
    worst_damage_labels = [row['label'] for row in worst_damage_rows]
    worst_damage_label = (
        worst_damage_labels[0] if len(worst_damage_labels) == 1 else
        ' and '.join(worst_damage_labels) if len(worst_damage_labels) == 2 else
        f"{', '.join(worst_damage_labels[:-1])}, and {worst_damage_labels[-1]}"
    ) if worst_damage_labels else 'N/A'

    # Kept in the API for older clients; current views use the unified,
    # correctly sorted eight-lane damage_rows collection.
    physical_rows = [
        row for row in damage_rows
        if row['key'] in {'strike', 'slash', 'pierce'}
    ]

    return {
        'damage_rows': damage_rows,
        'best_damage_label': best_damage_label,
        'best_damage_heading': best_damage_heading,
        'best_damage_summary': best_damage_summary,
        'best_damage_multiplier_label': (
            f'{1 - (best_negation / 100):.2f}×'
        ),
        'best_damage_tied': best_count > 1,
        'worst_damage_label': worst_damage_label,
        'worst_damage_tied': len(worst_damage_rows) > 1,
        'worst_damage_row': worst_damage_rows[0] if worst_damage_rows else {},
        'damage_meter_max': damage_meter_max,
        'physical_rows': physical_rows,
    }


def _boss_detail_payload(
    game, boss_key, stats, equipped_names=(), weapon_scope='all',
    affinity_scope='best', include_affinity_details=True,
    upgrade_scope='maximum', reference_upgrade=0, reference_max_upgrade=0,
    equipped_specs=(), upgrade_material='all', alternative_specs=(),
    include_unusable=False, attack_multipliers=None,
    equip_attack_context=None, weapon_type_scope='all', weapon_query='',
    role_attack_multipliers=None, journey_cycle=0, encounter_phase='',
):
    mode = 'err' if game == 'err' else 'vanilla'
    combat = _boss_combat_profile('elden_ring', mode, boss_key)
    if combat is None:
        raise Http404('A verified combat profile is not available for this boss')
    combat = _select_boss_phase(combat, encounter_phase)
    from .soulslike_combat_contracts import apply_journey_cycle
    combat = apply_journey_cycle(game, combat, journey_cycle)
    combat_profile_complete = _boss_combat_profile_complete(combat)
    damage_summary = _boss_damage_summary(combat)
    status_rows = []
    for key, values in (combat.get('status_resistance') or {}).items():
        values = values if isinstance(values, dict) else {}
        threshold = _effective_boss_status_threshold(combat, values)
        correction_param_id = values.get('correction_param_id')
        status_rows.append({
            'key': key,
            'label': str(key).replace('_', ' ').title(),
            'immune': bool(values.get('immune')),
            'threshold': threshold,
            'threshold_display': _status_number(threshold or 0),
            'later_procs': (
                [] if values.get('immune') else
                _status_resistance_progression(
                    game, threshold, correction_param_id,
                )
            ),
            'correction_param_id': correction_param_id,
        })
    status_rows.sort(key=lambda row: (
        row['immune'],
        float(row['threshold']) if row['threshold'] is not None else 10 ** 9,
        row['label'],
    ))
    rankings, equipped = _boss_matchup_rows(
        game, combat, stats, equipped_names, weapon_scope, affinity_scope,
        include_affinity_details, upgrade_scope, reference_upgrade,
        reference_max_upgrade, equipped_specs, upgrade_material,
        alternative_specs, include_unusable, attack_multipliers,
        equip_attack_context, weapon_type_scope, weapon_query,
        role_attack_multipliers,
    )
    cross_game_weapon_matches = (
        _cross_game_weapon_matches(game, weapon_query)
        if weapon_query and not rankings else None
    )
    marker = _boss_map_marker(game, boss_key, combat)
    return {
        'game': game,
        'boss_key': boss_key,
        'boss': combat,
        'combat_profile_complete': combat_profile_complete,
        'damage_negation_verified': bool(
            combat.get('damage_negation_verified')
            or combat_profile_complete
        ),
        'status_resistance_verified': bool(
            combat.get('status_resistance_verified')
            or combat_profile_complete
        ),
        'combat_profile_note': (
            '' if combat_profile_complete else
            'This is a raw NPC base profile. The encounter\'s character and '
            'area scaling has not yet been resolved, so zero defenses, zero '
            'status thresholds, and stance 999 are not treated as boss facts.'
        ),
        **damage_summary,
        'cross_game_weapon_matches': cross_game_weapon_matches,
        'status_rows': status_rows,
        'status_resistance_source': _STATUS_RESIST_CORRECTION_SOURCES[game],
        'rankings': rankings,
        'equipped': equipped,
        'calculator_stats': stats,
        'weapon_scope': weapon_scope,
        'weapon_type_scope': weapon_type_scope,
        'weapon_query': weapon_query,
        'weapon_type_choices': _boss_weapon_type_choices(game, weapon_scope),
        'affinity_scope': affinity_scope,
        'upgrade_material': upgrade_material,
        'affinity_choices': _boss_affinity_choices(game, weapon_scope),
        'regulation_version': _SOULSLIKE_BOSS_REGULATION_VERSIONS[game],
        'release_payload_digest': boss_matchup_release_digest(game),
        'journey_cycle': combat['journey_cycle'],
        'encounter_phase': combat.get('selected_phase_key') or '',
        'phase_options': combat.get('phase_options') or [],
        'boss_map_url': _boss_map_link(game, marker),
        'boss_nearest_grace': _npc_map_context(game, marker)['nearest_grace'] if game == 'err' and marker else '',
    }


def _boss_map_marker(game, boss_key, boss):
    names = {
        _builder_name_key(value)
        for value in (boss_key, boss.get('name')) if value
    }
    markers = [
        marker for marker in map_payload(game).get('markers', ())
        if marker.get('kind') == 'boss' and marker.get('label')
    ]
    identity_match = [
        marker for marker in markers
        if str(marker.get('boss_key') or '') == str(boss_key or '')
    ]
    exact = [
        marker for marker in markers
        if _builder_name_key(marker.get('label')) in names
    ]
    related = [
        marker for marker in markers
        if any(
            len(name) >= 6 and (
                _builder_name_key(marker.get('label')) in name
                or name in _builder_name_key(marker.get('label'))
            )
            for name in names
        )
    ]
    if game != 'err':
        return (identity_match or exact or related or [None])[0]
    candidates = identity_match or exact
    if len(candidates) == 1:
        return candidates[0]
    # Repeated encounter names can refer to different encounters.
    place = _builder_name_key(boss.get('location') or '')
    if place:
        nearby = [marker for marker in candidates if place in (
            _builder_name_key(marker.get('description') or ''),
            _builder_name_key(_npc_map_context(game, marker)['area_name']),
        )]
        if len(nearby) == 1:
            return nearby[0]
    return None


def _boss_map_url(game, boss_key, boss):
    """Link a mapped boss profile to the corresponding encounter."""
    return _boss_map_link(game, _boss_map_marker(game, boss_key, boss))


def _boss_map_link(game, marker):
    if not marker:
        return ''
    slug = 'elden-ring-reforged' if game == 'err' else 'elden-ring'
    return f'/soulslike/database/{slug}/map/?' + urlencode({
        'layer': marker.get('layer') or 'lands_between',
        'x': round(float(marker.get('x') or 0)),
        'y': round(float(marker.get('y') or 0)),
        'zoom': 6,
        'q': marker['label'],
        'kinds': 'boss',
        'focus': 1,
        'marker': str(marker.get('id') or '')[:190],
    })

@ensure_csrf_cookie
@add_web_user_context
@require_http_methods(['GET'])
def soulslike_boss_detail(request, boss_key):
    """Explain one verified ER/ERR boss and rank weapons for the matchup."""
    game = str(request.GET.get('game') or 'elden_ring')[:32]
    boss_key = _public_boss_key(boss_key)
    if not boss_key:
        raise Http404('Boss not found')
    if game == 'mortal_shell_2':
        source_id = str(boss_key).rsplit(':', 1)[-1]
        query = {}
        build_token = _public_build_token(request.GET.get('build'))
        if build_token:
            query['build'] = build_token
        suffix = f"?{urlencode(query)}" if query else ''
        return redirect(
            f"/soulslike/mortal-shell-2/bosses/"
            f"{quote(source_id, safe='')}/{suffix}"
        )
    if game not in {'elden_ring', 'err'}:
        game = 'elden_ring'
    journey_cycle = safe_int(request.GET.get('ng_plus'), 0, 0, 7)
    encounter_phase = str(request.GET.get('phase') or '')[:32]
    stat_keys = (
        'vigor', 'mind', 'endurance', 'strength', 'dexterity',
        'intelligence', 'faith', 'arcane',
    )
    requested_stats = {
        key: safe_int(request.GET.get(key), 10, 1, 99)
        for key in stat_keys
    }
    requested_stat_preset = str(
        request.GET.get('stat_preset') or ''
    )[:24]
    if requested_stat_preset in _BOSS_STAT_PRESETS:
        stat_preset = requested_stat_preset
    elif requested_stat_preset == 'custom':
        stat_preset = 'custom'
    elif any(key in request.GET for key in stat_keys) and any(
        value != 10 for value in requested_stats.values()
    ):
        # Preserve older shared links that already contain a meaningful build.
        stat_preset = 'custom'
    else:
        # Migrate the old all-10 query-string default to a useful comparison.
        # An intentional all-10 test remains available as preset=minimum.
        stat_preset = 'balanced'
    stats = (
        dict(_BOSS_STAT_PRESETS[stat_preset]['stats'])
        if stat_preset in _BOSS_STAT_PRESETS else requested_stats
    )
    weapon_scope = str(request.GET.get('scope') or 'melee')[:16]
    if weapon_scope not in {'all', 'melee', 'ranged', 'casting', 'shields'}:
        weapon_scope = 'melee'
    affinity_scope = _boss_affinity_scope(
        game, weapon_scope, request.GET.get('affinity')
    )
    available_weapon_types = {
        row['value'] for row in _boss_weapon_type_choices(game, weapon_scope)
    }
    weapon_type_scope = str(request.GET.get('weapon_type') or 'all')[:16]
    if weapon_type_scope != 'all' and weapon_type_scope not in available_weapon_types:
        weapon_type_scope = 'all'
    weapon_query = sanitize_text(
        str(request.GET.get('weapon_query') or '')[:100]
    ).casefold()
    build_token = _public_build_token(request.GET.get('build'))
    upgrade_material = str(
        request.GET.get('upgrade_material') or 'all'
    )[:16]
    if upgrade_material not in {'all', 'smithing', 'somber'}:
        upgrade_material = 'all'
    requested_upgrade = str(
        request.GET.get('upgrade')
        or ('equipped' if build_token else 'maximum')
    )[:16]
    if requested_upgrade == 'equipped':
        upgrade_scope = 'maximum'
        reference_upgrade = 0
        reference_max_upgrade = 0
        comparison_upgrade = 'equipped'
    elif requested_upgrade == 'maximum':
        upgrade_scope = 'maximum'
        reference_upgrade = 0
        reference_max_upgrade = 0
        comparison_upgrade = 'maximum'
    elif requested_upgrade != 'equipped':
        # When both material families are visible, treat the chosen number as
        # the Smithing level and map Somber weapons to the same completed
        # upgrade progress. This keeps the selector useful without comparing
        # a +25 ordinary weapon to an impossible +25 Somber weapon.
        reference_max_upgrade = 10 if upgrade_material == 'somber' else 25
        reference_upgrade = safe_int(
            requested_upgrade, 0, 0, reference_max_upgrade,
        )
        upgrade_scope = 'equal'
        comparison_upgrade = str(reference_upgrade)
    context = _boss_detail_payload(
        game, boss_key, stats, weapon_scope=weapon_scope,
        affinity_scope=affinity_scope,
        upgrade_scope=upgrade_scope,
        reference_upgrade=reference_upgrade,
        reference_max_upgrade=reference_max_upgrade,
        upgrade_material=upgrade_material,
        weapon_type_scope=weapon_type_scope,
        weapon_query=weapon_query, journey_cycle=journey_cycle,
        encounter_phase=encounter_phase,
    )
    from .weapon_filtering import filter_weapon_rows
    try:
        context['rankings'] = filter_weapon_rows(context['rankings'],request.GET,stats,context.get('affinity_scope','best'))[:12]
    except (ValueError,TypeError):
        return JsonResponse({'error':'Invalid weapon filters'},status=400)
    context.update({
        'web_user': request.web_user,
        'active_page': 'soulslike_database',
        'database_game': game,
        'database_game_options': _SOULSLIKE_DATABASE_GAME_OPTIONS,
        'database_game_label': (
            'Elden Ring Reforged' if game == 'err' else 'Elden Ring'
        ),
        'database_base_url': _SOULSLIKE_DATABASE_PATHS[game],
        'database_build_token': build_token,
        'comparison_upgrade': comparison_upgrade,
        'comparison_upgrade_somber': _equal_investment_upgrade(
            reference_upgrade, reference_max_upgrade, 10,
        ) if upgrade_scope == 'equal' and reference_max_upgrade else 0,
        'upgrade_material': upgrade_material,
        'stat_preset': stat_preset,
        'stat_preset_choices': [
            {'value': key, 'label': value['label'], 'stats': value['stats']}
            for key, value in _BOSS_STAT_PRESETS.items()
        ],
        'journey_cycle_levels': range(8),
        'warden_user_agents_available': os.environ.get(
            'WARDEN_USER_AGENTS_AVAILABLE', 'false'
        ).lower() == 'true',
    })
    return render(
        request, 'questlog_web/soulslike_boss_detail.html', context
    )

@ratelimit(key='ip', rate='30/m', block=True)
@require_http_methods(['GET', 'POST'])
def api_sl_boss_matchup(request):
    """Return a version-pinned boss profile and build-stat weapon ranking."""
    params = request.POST if request.method == 'POST' else request.GET
    game = str(params.get('game') or 'elden_ring')[:32]
    if game not in {'elden_ring', 'err'}:
        return JsonResponse({'error': 'Unsupported game'}, status=400)
    boss_key = _public_boss_key(params.get('boss'))
    if not boss_key:
        return JsonResponse({'error': 'Invalid boss key'}, status=400)
    journey_cycle = safe_int(params.get('ng_plus'), 0, 0, 7)
    encounter_phase = str(params.get('phase') or '')[:32]
    stats = {
        key: safe_int(params.get(key), 10, 1, 99)
        for key in (
            'vigor', 'mind', 'endurance', 'strength', 'dexterity',
            'intelligence', 'faith', 'arcane',
        )
    }
    def bounded_float(name, default=1.0, minimum=0.1, maximum=3.0):
        try:
            value = float(params.get(name, default))
        except (TypeError, ValueError):
            value = default
        return max(minimum, min(maximum, value))

    attack_multipliers = {
        str(index): bounded_float(f'attack_{index}') for index in range(5)
    }
    role_attack_multipliers = {
        role: {
            str(index): bounded_float(
                f'role_attack_{role}_{index}',
                params.get(
                    f'role_attack_shield_{index}', 1.0
                ) if role == 'shields' else 1.0,
            )
            for index in range(5)
        }
        for role in ('melee', 'ranged', 'casting', 'shields')
    }
    load_mode = str(params.get('equip_load_mode') or '')[:8]
    physical_curve = str(params.get('equip_physical_curve') or '')[:16]
    elemental_curve = str(params.get('equip_elemental_curve') or '')[:16]
    equip_attack_context = {
        'load_mode': load_mode if load_mode in {'add', 'max'} else '',
        'physical_curve': (
            physical_curve if physical_curve in {'vanilla', 'err'} else ''
        ),
        'elemental_curve': elemental_curve if elemental_curve == 'err' else '',
        'load_fixed': bounded_float(
            'equip_load_fixed', 0.0, 0.0, 1000.0,
        ),
        'load_other': bounded_float(
            'equip_load_other', 0.0, 0.0, 1000.0,
        ),
    }
    equipped_names = [
        str(value)[:160] for value in params.getlist('equipped')[:6]
    ]
    equipped_specs = []
    def bounded_spec_float(value, default, minimum, maximum):
        try:
            numeric = float(value)
        except (TypeError, ValueError):
            numeric = default
        return max(minimum, min(maximum, numeric))
    for value in params.getlist('equipped_spec')[:6]:
        # Six bounded JSON objects are accepted. The additional room covers
        # the seven typed status multipliers without relaxing any field-level
        # allowlist or numeric bounds below.
        if len(value) > 1024:
            continue
        try:
            spec = json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(spec, dict):
            continue
        spec_attack = spec.get('attack_multipliers') or {}
        spec_flat_attack = spec.get('flat_attack') or {}
        spec_status_additions = spec.get('status_additions') or {}
        spec_status_multipliers = spec.get('status_multipliers') or {}
        spec_enkindling = spec.get('enkindling') or {}
        spec_equip = spec.get('equip_attack_context') or {}
        if not isinstance(spec_attack, dict):
            spec_attack = {}
        if not isinstance(spec_flat_attack, dict):
            spec_flat_attack = {}
        if not isinstance(spec_status_additions, dict):
            spec_status_additions = {}
        if not isinstance(spec_status_multipliers, dict):
            spec_status_multipliers = {}
        if not isinstance(spec_enkindling, dict):
            spec_enkindling = {}
        if not isinstance(spec_equip, dict):
            spec_equip = {}
        spec_load_mode = str(spec_equip.get('load_mode') or '')[:8]
        spec_physical_curve = str(
            spec_equip.get('physical_curve') or ''
        )[:16]
        spec_elemental_curve = str(
            spec_equip.get('elemental_curve') or ''
        )[:16]
        equipped_specs.append({
            'slot': str(spec.get('slot') or '')[:8],
            'name': str(spec.get('name') or '')[:160],
            'affinity': str(spec.get('affinity') or 'Standard')[:64],
            'upgrade_level': safe_int(spec.get('upgrade_level'), 0, 0, 25),
            'attack_multipliers': {
                str(index): bounded_spec_float(
                    spec_attack.get(str(index), 1), 1.0, 0.1, 3.0,
                )
                for index in range(5)
            },
            'flat_attack': {
                str(index): bounded_spec_float(
                    spec_flat_attack.get(str(index), 0), 0.0, 0.0, 5000.0,
                )
                for index in range(5)
            },
            'status_additions': {
                status: safe_int(
                    spec_status_additions.get(status), 0, 0, 5000,
                )
                for status in (
                    'poison', 'scarlet_rot', 'bleed', 'frost', 'sleep',
                    'madness', 'death_blight',
                )
                if spec_status_additions.get(status)
            },
            'status_multipliers': {
                status: bounded_spec_float(
                    spec_status_multipliers.get(status), 1.0, 0.1, 3.0,
                )
                for status in (
                    'poison', 'scarlet_rot', 'bleed', 'frost', 'sleep',
                    'madness', 'death_blight',
                )
                if spec_status_multipliers.get(status) is not None
            },
            'stance_addition': bounded_spec_float(
                spec.get('stance_addition', 0), 0.0, 0.0, 1000.0,
            ),
            'enkindling': {
                'affix': str(spec_enkindling.get('affix') or '')[:64],
                'rarity': str(spec_enkindling.get('rarity') or '')[:16],
            },
            'equip_attack_context': {
                'load_mode': (
                    spec_load_mode if spec_load_mode in {'add', 'max'} else ''
                ),
                'physical_curve': (
                    spec_physical_curve
                    if spec_physical_curve in {'vanilla', 'err'} else ''
                ),
                'elemental_curve': (
                    spec_elemental_curve
                    if spec_elemental_curve == 'err' else ''
                ),
                'load_fixed': bounded_spec_float(
                    spec_equip.get('load_fixed', 0), 0.0, 0.0, 1000.0,
                ),
                'load_other': bounded_spec_float(
                    spec_equip.get('load_other', 0), 0.0, 0.0, 1000.0,
                ),
            },
        })
    skill_specs = []
    for value in params.getlist('stance_skill')[:6]:
        if len(value) > 256:
            continue
        try:
            spec = json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if isinstance(spec, dict) and spec.get('name'):
            skill_specs.append({
                'slot': str(spec.get('slot') or '')[:8],
                'name': str(spec.get('name') or '')[:160],
            })
    spell_specs = []
    for value in params.getlist('stance_spell')[:20]:
        if len(value) > 256:
            continue
        try:
            spec = json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if isinstance(spec, dict) and spec.get('name'):
            spell_specs.append({'name': str(spec.get('name') or '')[:160]})
    alternative_specs = []
    for value in params.getlist('alternative_level')[:24]:
        if len(value) > 256:
            continue
        try:
            spec = json.loads(value)
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(spec, dict):
            continue
        alternative_specs.append({
            'name': str(spec.get('name') or '')[:160],
            'upgrade_level': safe_int(
                spec.get('upgrade_level'), 0, 0, 25,
            ),
        })
    regulation = (
        _err_builder_regulation()
        if game == 'err' else _vanilla_builder_regulation()
    )
    regulation_names = {
        _builder_name_key(name): name
        for name in regulation.get('weapons', {})
    }
    canonical_alternative_specs = {}
    for spec in alternative_specs:
        canonical_name = regulation_names.get(
            _builder_name_key(spec.get('name'))
        )
        if canonical_name:
            canonical_alternative_specs[canonical_name] = {
                'name': canonical_name,
                'upgrade_level': spec['upgrade_level'],
            }
    alternative_specs = list(canonical_alternative_specs.values())
    weapon_scope = str(params.get('scope') or 'all')[:16]
    if weapon_scope not in {'all', 'melee', 'ranged', 'casting', 'shields'}:
        return JsonResponse({'error': 'Unsupported weapon scope'}, status=400)
    affinity_scope = _boss_affinity_scope(
        game, weapon_scope, params.get('affinity'), strict=True
    )
    if affinity_scope is None:
        return JsonResponse({'error': 'Unsupported affinity'}, status=400)
    available_weapon_types = {
        row['value'] for row in _boss_weapon_type_choices(game, weapon_scope)
    }
    weapon_type_scope = str(params.get('weapon_type') or 'all')[:16]
    if weapon_type_scope != 'all' and weapon_type_scope not in available_weapon_types:
        return JsonResponse({'error': 'Unsupported weapon type'}, status=400)
    weapon_query = sanitize_text(
        str(params.get('weapon_query') or '')[:100]
    ).casefold()
    limit = safe_int(params.get('limit'), 12, 1, 1000)
    include_affinity_details = str(
        params.get('affinity_details') or '1'
    ) != '0'
    include_unusable = str(
        params.get('include_unusable') or '0'
    ) == '1'
    upgrade_material = str(
        params.get('upgrade_material') or 'all'
    )[:16]
    if upgrade_material not in {'all', 'smithing', 'somber'}:
        return JsonResponse({'error': 'Unsupported upgrade material'}, status=400)
    upgrade_scope = str(params.get('upgrade_scope') or 'maximum')[:16]
    if upgrade_scope not in {'equal', 'maximum'}:
        return JsonResponse({'error': 'Unsupported upgrade comparison'}, status=400)
    upgrade_basis = str(
        params.get('upgrade_basis') or 'equal_progress'
    )[:24]
    if upgrade_basis not in {'equal_progress', 'equipped', 'exact'}:
        return JsonResponse({'error': 'Unsupported upgrade level mode'}, status=400)
    reference_max_upgrade = safe_int(
        params.get('reference_max_upgrade'), 0, 0, 25,
    )
    reference_upgrade = safe_int(
        params.get('reference_upgrade'), 0, 0, reference_max_upgrade,
    )
    if upgrade_scope == 'equal' and reference_max_upgrade <= 0 and equipped_specs:
        regulation = (
            _err_builder_regulation()
            if game == 'err' else _vanilla_builder_regulation()
        )
        weapons = regulation.get('weapons', {})
        weapon_names = _regulation_weapon_name_map(regulation, game)
        reference_spec = next((
            spec for spec in equipped_specs
            if _builder_name_key(spec.get('name')) in weapon_names
        ), None)
        if reference_spec:
            reference_name = weapon_names[
                _builder_name_key(reference_spec.get('name'))
            ]
            reference_variants = weapons[reference_name]
            requested_affinity = str(
                reference_spec.get('affinity') or 'Standard'
            ).casefold()
            reference_affinity = next((
                name for name in reference_variants
                if name.casefold() == requested_affinity
            ), None)
            if reference_affinity is None and 'Standard' in reference_variants:
                reference_affinity = 'Standard'
            if reference_affinity is None and len(reference_variants) == 1:
                reference_affinity = next(iter(reference_variants))
            if reference_affinity:
                reference_max_upgrade = int(
                    reference_variants[reference_affinity].get('max_upgrade') or 0
                )
                reference_upgrade = safe_int(
                    reference_spec.get('upgrade_level'), 0,
                    0, reference_max_upgrade,
                )
    if upgrade_scope == 'equal' and reference_max_upgrade <= 0:
        return JsonResponse(
            {'error': 'Choose an equipped weapon for equal-investment comparison'},
            status=400,
        )
    try:
        payload = _boss_detail_payload(
            game, boss_key, stats, equipped_names, weapon_scope,
            affinity_scope, include_affinity_details, upgrade_scope,
            reference_upgrade, reference_max_upgrade, equipped_specs,
            upgrade_material, alternative_specs, include_unusable,
            attack_multipliers, equip_attack_context,
            weapon_type_scope, weapon_query, role_attack_multipliers,
            journey_cycle, encounter_phase,
        )
    except Http404:
        return JsonResponse(
            {'error': 'Verified boss combat profile not found'}, status=404
        )
    from .weapon_filtering import filter_weapon_rows
    try:
        payload['rankings'] = filter_weapon_rows(payload['rankings'],params,stats,affinity_scope)
    except (ValueError,TypeError):
        return JsonResponse({'error':'Invalid weapon filters'},status=400)
    stance_specs_by_slot = {
        str(spec.get('slot') or f'row-{index}'): spec
        for index, spec in enumerate(equipped_specs)
    }
    for index, spec in enumerate(payload['equipped']):
        stance_specs_by_slot[str(spec.get('slot') or f'payload-{index}')] = spec
    stance_specs = list(stance_specs_by_slot.values()) or payload['equipped']
    response = JsonResponse({
        'game': game,
        'boss_key': boss_key,
        'boss': payload['boss'],
        'damage_rows': payload['damage_rows'],
        'physical_rows': payload['physical_rows'],
        'status_rows': payload['status_rows'],
        'rankings': payload['rankings'][:limit],
        'equipped': payload['equipped'],
        'stats': stats,
        'weapon_scope': weapon_scope,
        'weapon_type_scope': weapon_type_scope,
        'weapon_query': weapon_query,
        'weapon_type_choices': payload['weapon_type_choices'],
        'upgrade_scope': upgrade_scope,
        'upgrade_basis': upgrade_basis,
        'reference_upgrade': reference_upgrade,
        'reference_max_upgrade': reference_max_upgrade,
        'upgrade_material': upgrade_material,
        'alternative_levels': {
            spec['name']: spec['upgrade_level']
            for spec in alternative_specs if spec['name']
        },
        'affinity_scope': affinity_scope,
        'affinity_choices': payload['affinity_choices'],
        'regulation_version': payload['regulation_version'],
        'combat_profile_complete': payload['combat_profile_complete'],
        'combat_profile_note': payload['combat_profile_note'],
        'journey_cycle': payload['journey_cycle'],
        'encounter_phase': payload['encounter_phase'],
        'phase_options': payload['phase_options'],
        'cross_game_weapon_matches': payload['cross_game_weapon_matches'],
        'attack_multipliers': attack_multipliers,
        'role_attack_multipliers': role_attack_multipliers,
        'equip_attack_context': equip_attack_context,
        'stance_moves': _equipped_stance_moves(
            game, stance_specs, skill_specs, spell_specs,
            (payload.get('boss') or {}).get('stance'),
        ),
        'score_scope': (
            (
                'Raw base-profile comparison only; encounter character and '
                'area scaling are unresolved. '
                if not payload['combat_profile_complete'] else ''
            )
            + 'Damage after the boss\'s defenses, using '
            + (
                (
                    f'equal upgrade progress (Smithing +{reference_upgrade} / '
                    f'Somber +{_equal_investment_upgrade(reference_upgrade, 25, 10)})'
                )
                if upgrade_scope == 'equal' and upgrade_basis == 'exact'
                and upgrade_material == 'all'
                else f'exact +{reference_upgrade} upgrades'
                if upgrade_scope == 'equal' and upgrade_basis == 'exact'
                else 'the same completed upgrade progress'
                if upgrade_scope == 'equal'
                else 'maximum upgrades'
            )
            + (
                ', Smithing Stone weapons only' if upgrade_material == 'smithing'
                else ', Somber Smithing Stone weapons only' if upgrade_material == 'somber'
                else ''
            )
            + '. Ranked by a baseline direct-hit estimate after each damage '
            'channel passes through this game version\'s boss flat defense '
            'and damage negation. Physical damage uses the strongest type '
            'supported by the weapon. Specific light, heavy, jumping, and '
            'skill attacks can produce different results. Status buildup and '
            'temporary effects are scored separately.'
            + (
                ' Individually selected weapon levels override the shared '
                'comparison level.' if alternative_specs else ''
            )
        ),
    })
    response['Cache-Control'] = 'private, max-age=60'
    return response

@web_verified_required
@ratelimit(key='user', rate='60/h', block=True)
@require_http_methods(['POST'])
def api_sl_database_weapon_to_journey(request, share_token):
    """Append one regulation-verified weapon to an owned active Journey."""
    gate = require_verified(request)
    if gate:
        return gate
    game = str(request.GET.get('game') or 'elden_ring')[:32]
    tables = {'elden_ring': 'sl_er_builds', 'err': 'sl_err_builds'}
    table = tables.get(game)
    if table is None:
        return JsonResponse({'error': 'Unsupported game'}, status=400)
    if not re.fullmatch(r'[A-Za-z0-9_-]{6,128}', str(share_token or '')):
        return JsonResponse({'error': 'Invalid build token'}, status=400)
    try:
        payload = json.loads(request.body)
    except (TypeError, ValueError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    requested_name = sanitize_text(str(payload.get('weapon_name') or '')[:160])
    regulation = (
        _err_builder_regulation()
        if game == 'err' else _vanilla_builder_regulation()
    )
    canonical_name = next(
        (name for name in regulation.get('weapons', {})
         if _builder_name_key(name) == _builder_name_key(requested_name)),
        None,
    )
    if canonical_name is None:
        return JsonResponse({'error': 'Unknown weapon'}, status=400)
    location_hint = ''
    if game == 'err':
        acquisition = _err_supplemental().get(
            'weapon_acquisition', {}
        ).get(canonical_name, [])
        if acquisition:
            first_source = acquisition[0]
            source_label = {
                'enemy_drop': 'Enemy drop',
                'map_pickup': 'Map pickup',
                'shop': 'Purchased',
            }.get(first_source.get('source_type'), 'Acquisition')
            location_hint = sanitize_text(
                f"{source_label}: {first_source.get('label') or ''}"
            )[:300]

    with get_db_session() as db:
        build = db.execute(text(
            f"SELECT id, name FROM {table} "
            "WHERE share_token=:token AND user_id=:uid LIMIT 1"
        ), {
            'token': share_token,
            'uid': request.web_user.id,
        }).fetchone()
        if not build:
            return JsonResponse({'error': 'Build not found'}, status=404)
        weapon = db.execute(text(
            "SELECT id FROM sl_weapons "
            "WHERE game=:game AND name=:name LIMIT 1"
        ), {'game': game, 'name': canonical_name}).fetchone()
        summary = _sync_linked_run_collection_items(
            db,
            build_id=build[0],
            user_id=request.web_user.id,
            game=game,
            build_name=build[1],
            desired=[{
                'item_type': 'weapon',
                'item_id': weapon[0] if weapon else None,
                'item_name': canonical_name,
                'location_hint': location_hint,
            }],
        )
        if summary['runs'] == 0:
            return JsonResponse({
                'error': 'Start a Journey with this build before adding collection targets.'
            }, status=409)
        db.commit()
    return JsonResponse({
        'ok': True,
        'weapon_name': canonical_name,
        'journeys_updated': summary['runs'],
        'added': summary['added'],
        'already_present': summary['updated'],
    })

def _regulation_weapon_ar(
    regulation, variant, stats, game, upgrade_level=None,
):
    """Calculate sheet AR at one explicit, regulation-valid upgrade level."""
    aec = regulation.get('aec', {}).get(str(variant.get('aec_id')), {})
    reinforce = regulation.get('reinforce', {}).get(
        str(variant.get('reinforce_type_id')), {}
    )
    max_level = int(variant.get('max_upgrade') or reinforce.get('max_level') or 0)
    level = max_level if upgrade_level is None else max(
        0, min(max_level, safe_int(upgrade_level, 0, 0, max_level))
    )
    reinforce_levels = reinforce.get('levels') or []
    if isinstance(reinforce_levels, list) and level < len(reinforce_levels):
        reinforce_level = reinforce_levels[level]
    elif isinstance(reinforce_levels, dict):
        reinforce_level = (
            reinforce_levels.get(str(level))
            or reinforce_levels.get(level)
            or reinforce
        )
    else:
        reinforce_level = reinforce
    attack_mult = reinforce_level.get('attack') or {}
    scaling_mult = reinforce_level.get('scaling') or {}
    requirements = variant.get('requirements') or {}
    stat_names = {
        'str': 'strength', 'dex': 'dexterity', 'int': 'intelligence',
        'fai': 'faith', 'arc': 'arcane',
    }
    unmet = [
        key for key, long_name in stat_names.items()
        if int(requirements.get(key) or 0) > int(stats.get(long_name) or 1)
    ]
    breakdown = {}
    raw_breakdown = {}
    attribute_contributions = {}
    spell_scaling = {}
    casting_contributions = {}
    is_casting_tool = bool(
        variant.get('sorcery_tool') or variant.get('incantation_tool')
    )
    total = 0.0
    for damage_index in range(5):
        damage_key = str(damage_index)
        raw_base = float((variant.get('attack') or {}).get(damage_key) or 0)
        if not raw_base and not is_casting_tool:
            continue
        maximum_base = raw_base * float(attack_mult.get(damage_key, 1) or 1)
        correction = aec.get(damage_key) or {}
        contributions = {}
        if any(correction.get(key) for key in unmet):
            total_scaling = 0.5 if game == 'err' else 0.6
        else:
            graph_id = (variant.get('calc_correct_graph_ids') or {}).get(
                damage_key, 0
            )
            curve = regulation.get('curves', {}).get(str(graph_id)) or []
            scaling_bonus = 0.0
            for key, long_name in stat_names.items():
                attribute_correct = correction.get(key)
                if not attribute_correct:
                    continue
                base_scaling = float((variant.get('scaling') or {}).get(key) or 0)
                upgraded_scaling = base_scaling * float(
                    scaling_mult.get(key, 1) or 1
                )
                if attribute_correct is True:
                    scaling = upgraded_scaling
                else:
                    scaling = (
                        float(attribute_correct) * upgraded_scaling / base_scaling
                        if base_scaling else 0
                    )
                stat_value = min(149, max(0, int(stats.get(long_name) or 1)))
                if scaling and stat_value < len(curve):
                    contribution = float(curve[stat_value] or 0) * scaling
                    scaling_bonus += contribution
                    contributions[long_name] = contribution
            total_scaling = 1 + scaling_bonus
        if is_casting_tool:
            spell_scaling[damage_key] = int(
                100 * total_scaling + 0.000000001
            )
            casting_contributions[damage_key] = {
                key: round(100 * value, 6) for key, value in contributions.items()
            }
        if not raw_base:
            continue
        damage_total = maximum_base * total_scaling
        breakdown[damage_key] = int(damage_total + 0.000000001)
        raw_breakdown[damage_key] = damage_total
        attribute_contributions[damage_key] = {
            'upgraded_base': maximum_base,
            'attributes': {key: round(maximum_base * value, 6) for key, value in contributions.items()},
            'requirement_penalty_applied': any(correction.get(key) for key in unmet),
        }
        total += damage_total
    ar = int(total + 0.000000001)
    # Keep the displayed channels arithmetically equal to displayed combined
    # AR. Each channel is calculated from the unrounded value above; any one-
    # point truncation remainder belongs in the largest visible channel.
    display_remainder = ar - sum(breakdown.values())
    if display_remainder and breakdown:
        largest_key = max(breakdown, key=breakdown.get)
        breakdown[largest_key] += display_remainder

    status_buildup = {}
    status = variant.get('status') or {}
    status_levels = status.get('base_by_level') or []
    status_at_level = (
        status_levels[level]
        if isinstance(status_levels, list) and level < len(status_levels)
        else {}
    )
    arcane = min(149, max(0, int(stats.get('arcane') or 1)))
    arcane_requirement_unmet = (
        int(requirements.get('arc') or 0) > arcane
    )
    arcane_scaling = float((variant.get('scaling') or {}).get('arc') or 0)
    arcane_scaling *= float(scaling_mult.get('arc', 1) or 1)
    err_global_status_multiplier = (
        _err_arcane_status_multiplier(regulation, arcane)
        if game == 'err' else 1.0
    )
    for status_key, base_buildup in status_at_level.items():
        base_buildup = float(base_buildup or 0)
        if not base_buildup:
            continue
        if arcane_requirement_unmet:
            total_scaling = 0.5 if game == 'err' else 0.6
        elif game == 'err':
            # Every ERR status source receives the same hidden Arcane bonus,
            # even when its weapon has no Arcane attack scaling. The source
            # SpEffects opt into status correction; the weapon correction graph
            # is not the controlling field for this Reforged-wide rule.
            total_scaling = err_global_status_multiplier
        else:
            scales_with_arcane = status_key in {
                'poison', 'bleed', 'sleep', 'madness',
            }
            scaling = arcane_scaling
            graph_id = (status.get('calc_correct_graph_ids') or {}).get(
                status_key, 6,
            )
            curve = regulation.get('curves', {}).get(str(graph_id)) or []
            scaling_bonus = (
                float(curve[arcane] or 0) * scaling
                if scales_with_arcane and scaling and arcane < len(curve)
                else 0.0
            )
            total_scaling = 1 + scaling_bonus
        exact_buildup = base_buildup * total_scaling
        # ERR's status reimplementation rounds; ER truncates the computed
        # buildup just like its other attack-power values.
        status_buildup[status_key] = (
            int(exact_buildup + 0.5)
            if game == 'err'
            else int(exact_buildup + 0.000000001)
        )
    return {
        'ar': ar,
        'breakdown': breakdown,
        # Boss mitigation must use the unrounded channel totals. Otherwise a
        # split-damage weapon can appear to lose AR against 0% negation.
        'raw_breakdown': raw_breakdown,
        'attribute_damage_contributions': attribute_contributions,
        'spell_scaling': spell_scaling,
        'casting_attribute_contributions': casting_contributions,
        'sorcery_scaling': (
            spell_scaling.get('1', spell_scaling.get('0'))
            if variant.get('sorcery_tool') else None
        ),
        'incantation_scaling': (
            spell_scaling.get('4', spell_scaling.get('0'))
            if variant.get('incantation_tool') else None
        ),
        'status_buildup': status_buildup,
        'status_arcane_multiplier': err_global_status_multiplier,
        'requirements_met': not unmet,
        'unmet': unmet,
        'upgrade_level': level,
        'max_upgrade': max_level,
    }

def _equal_investment_upgrade(reference_level, reference_max, candidate_max):
    """Map ordinary and special weapon levels by completed upgrade progress."""
    reference_max = max(0, safe_int(reference_max, 0, 0, 25))
    candidate_max = max(0, safe_int(candidate_max, 0, 0, 25))
    reference_level = max(
        0, min(reference_max, safe_int(reference_level, 0, 0, reference_max))
    )
    if not reference_max or not candidate_max:
        return 0
    if reference_max == candidate_max:
        return reference_level
    return max(0, min(
        candidate_max,
        # Never promote a weapon onto the next material tier before the
        # reference track actually reaches it.  In particular, ordinary +24
        # remains special +9; only ordinary +25 maps to special +10.
        int(reference_level * candidate_max / reference_max),
    ))

@ratelimit(key='ip', rate='30/m', block=True)
@require_http_methods(['GET'])
def api_sl_weapon_rankings(request):
    """Rank every verified ER/ERR weapon for an explicit attribute spread."""
    game = str(request.GET.get('game') or 'elden_ring')[:32]
    if game not in {'elden_ring', 'err'}:
        return JsonResponse({'error': 'Unsupported game'}, status=400)
    requested_names = request.GET.getlist('weapon')
    if len(requested_names) > 4 or any(not name.strip() or len(name) > 160 for name in requested_names):
        return JsonResponse({'error': 'Select one to four valid weapon names'}, status=400)
    name_filter = {_builder_name_key(name) for name in requested_names}
    from .weapon_filtering import native_status_profile, matches_innate_status, validate_innate_status
    try:
        innate_status = validate_innate_status(request.GET.get('innate_status'))
    except ValueError:
        return JsonResponse({'error': 'Unknown innate status filter'}, status=400)
    stats = {
        key: safe_int(request.GET.get(key), 10, 1, 99)
        for key in (
            'vigor', 'mind', 'endurance', 'strength', 'dexterity',
            'intelligence', 'faith', 'arcane',
        )
    }
    def bounded_float(name, default=1.0, minimum=0.1, maximum=3.0):
        try:
            value = float(request.GET.get(name, default))
        except (TypeError, ValueError):
            value = default
        return max(minimum, min(maximum, value))

    attack_multipliers = {
        str(index): bounded_float(f'attack_{index}') for index in range(5)
    }
    role_attack_multipliers = {
        role: {
            str(index): bounded_float(
                f'role_attack_{role}_{index}',
                request.GET.get(
                    f'role_attack_shield_{index}', 1.0
                ) if role == 'shields' else 1.0,
            )
            for index in range(5)
        }
        for role in ('melee', 'ranged', 'casting', 'shields')
    }
    load_mode = str(request.GET.get('equip_load_mode') or '')[:8]
    physical_curve = str(request.GET.get('equip_physical_curve') or '')[:16]
    elemental_curve = str(request.GET.get('equip_elemental_curve') or '')[:16]
    equip_attack_context = {
        'load_mode': load_mode if load_mode in {'add', 'max'} else '',
        'physical_curve': (
            physical_curve if physical_curve in {'vanilla', 'err'} else ''
        ),
        'elemental_curve': elemental_curve if elemental_curve == 'err' else '',
        'load_fixed': bounded_float(
            'equip_load_fixed', 0.0, 0.0, 1000.0,
        ),
        'load_other': bounded_float(
            'equip_load_other', 0.0, 0.0, 1000.0,
        ),
    }

    def candidate_attack_multipliers(variant):
        multipliers = dict(attack_multipliers)
        role = str(variant.get('weapon_role') or 'melee')
        role_values = role_attack_multipliers.get(role) or {}
        for damage_type, value in role_values.items():
            multipliers[damage_type] *= value
        if equip_attack_context['load_mode'] not in {'add', 'max'}:
            return multipliers
        weight = float(variant.get('weight') or 0)
        fixed = equip_attack_context['load_fixed']
        other = equip_attack_context['load_other']
        load = fixed + (
            max(other, weight)
            if equip_attack_context['load_mode'] == 'max' else weight
        )
        if equip_attack_context['physical_curve'] == 'vanilla':
            multipliers['0'] *= _vanilla_blue_dancer_multiplier(load)
        elif equip_attack_context['physical_curve'] == 'err':
            multipliers['0'] *= _err_low_equip_attack_multiplier(load)
        if equip_attack_context['elemental_curve'] == 'err':
            elemental = _err_low_equip_attack_multiplier(load)
            for index in range(1, 5):
                multipliers[str(index)] *= elemental
        return multipliers
    regulation = (
        _err_builder_regulation()
        if game == 'err' else _vanilla_builder_regulation()
    )
    requested_affinity = _boss_affinity_scope(
        game, 'all', request.GET.get('affinity') or 'best', strict=True,
    )
    if requested_affinity is None:
        return JsonResponse({'error': 'Unknown affinity for this game'}, status=400)
    upgrade_scope = str(request.GET.get('upgrade_scope') or 'maximum')[:16]
    if upgrade_scope not in {'equal', 'maximum'}:
        return JsonResponse({'error': 'Unsupported upgrade comparison'}, status=400)
    reference_max_upgrade = safe_int(
        request.GET.get('reference_max_upgrade'), 0, 0, 25,
    )
    reference_upgrade = safe_int(
        request.GET.get('reference_upgrade'), 0, 0, reference_max_upgrade,
    )
    if upgrade_scope == 'equal' and reference_max_upgrade <= 0:
        return JsonResponse(
            {'error': 'Choose an equipped weapon for equal-investment comparison'},
            status=400,
        )
    from .weapon_status_application import weapon_status_application
    rankings = []
    for weapon_name, variants in regulation.get('weapons', {}).items():
        if name_filter and _builder_name_key(weapon_name) not in name_filter:
            continue
        native_profile = native_status_profile(regulation, weapon_name)
        if not matches_innate_status(native_profile, innate_status):
            continue
        candidates = []
        for affinity, variant in variants.items():
            candidate_max = int(variant.get('max_upgrade') or 0)
            candidate_level = (
                _equal_investment_upgrade(
                    reference_upgrade, reference_max_upgrade, candidate_max,
                )
                if upgrade_scope == 'equal' else candidate_max
            )
            result = _regulation_weapon_ar(
                regulation, variant, stats, game, candidate_level,
            )
            multipliers = candidate_attack_multipliers(variant)
            modified_breakdown = {
                damage_key: int(
                    float(raw_value)
                    * multipliers.get(str(damage_key), 1)
                    + 0.000000001
                )
                for damage_key, raw_value in result['raw_breakdown'].items()
            }
            modified_ar = sum(modified_breakdown.values())
            candidates.append((
                modified_ar, affinity, variant, result, modified_breakdown,
            ))
        if not candidates:
            continue
        best_candidate = max(
            candidates, key=lambda candidate: candidate[0]
        )
        if requested_affinity == 'best':
            _ar, affinity, variant, result, modified_breakdown = best_candidate
        else:
            selected = next((
                candidate for candidate in candidates
                if candidate[1] == requested_affinity
            ), None)
            if selected is None:
                continue
            _ar, affinity, variant, result, modified_breakdown = selected
        standard = next((
            candidate for candidate in candidates
            if candidate[1].casefold() == 'standard'
        ), None)
        scaling = _variant_scaling_at_level(
            regulation, variant, game, result['upgrade_level'],
        )
        rankings.append({
            'name': weapon_name,
            **native_profile,
            'affinity': affinity,
            'ar': _ar,
            'base_ar': result['ar'],
            'breakdown': modified_breakdown,
            'status_buildup': result.get('status_buildup') or {},
            'status_application': weapon_status_application(game, weapon_name, affinity, result.get('status_buildup') or {}),
            'attribute_damage_contributions': result.get('attribute_damage_contributions') or {},
            'casting_attribute_contributions': result.get('casting_attribute_contributions') or {},
            'spell_scaling': result.get('spell_scaling') or {},
            'status_arcane_multiplier': result.get(
                'status_arcane_multiplier', 1.0,
            ),
            'sorcery_scaling': result.get('sorcery_scaling'),
            'incantation_scaling': result.get('incantation_scaling'),
            'standard_ar': standard[0] if standard else None,
            'difference_from_standard': (
                _ar - standard[0] if standard else None
            ),
            'best_affinity': best_candidate[1],
            'is_best_affinity': affinity == best_candidate[1],
            'requirements_met': result['requirements_met'],
            'unmet': result['unmet'],
            'requirements': variant.get('requirements') or {},
            'weight': variant.get('weight', 0),
            'scaling': scaling.get('grades') or {},
            'upgrade_level': result['upgrade_level'],
            'max_upgrade': result['max_upgrade'],
            'regulation_id': variant.get('regulation_id'),
        })
    rankings.sort(key=lambda item: (
        not item['requirements_met'], -item['ar'], item['name'].casefold()
    ))
    response = JsonResponse({
        'game': game,
        'stats': stats,
        'weapon_filter': requested_names,
        'upgrade_scope': upgrade_scope,
        'reference_upgrade': reference_upgrade,
        'reference_max_upgrade': reference_max_upgrade,
        'affinity_scope': (
            'best_verified_variant'
            if requested_affinity == 'best' else requested_affinity
        ),
        'affinity_choices': _boss_affinity_choices(game, 'all'),
        'regulation_version': regulation['regulation_version'],
        'attack_multipliers': attack_multipliers,
        'role_attack_multipliers': role_attack_multipliers,
        'equip_attack_context': equip_attack_context,
        'regulation_sha256': (
            regulation.get('regulation_sha256')
            or regulation.get('source_manifest_sha256', '')
        ),
        'rankings': rankings,
    })
    response['Cache-Control'] = 'private, max-age=60'
    return response

@require_http_methods(['GET'])
def api_sl_affinities(request):
    """Regulation-derived affinity index kept strictly within one game."""
    game = str(request.GET.get('game') or 'elden_ring')[:32]
    if game not in {'elden_ring', 'err'}:
        return JsonResponse({'error': 'Unsupported game'}, status=400)
    regulation = (
        _err_builder_regulation()
        if game == 'err' else _vanilla_builder_regulation()
    )
    editorial = {}
    general_note = ''
    if game == 'err':
        with get_db_session() as db:
            general = db.execute(text(
                "SELECT effect FROM sl_err_affinities WHERE name='__GENERAL__'"
            )).fetchone()
            rows = db.execute(text(
                "SELECT name, whetblade, scaling_increase_stat, "
                "damage_type_change, effect, is_new_to_err "
                "FROM sl_err_affinities WHERE name != '__GENERAL__'"
            )).fetchall()
        general_note = general[0] if general else ''
        editorial = {
            str(row[0]).casefold(): {
                'whetblade': row[1] or '',
                'scaling_stat': row[2] or '',
                'damage_type_change': row[3] or '',
                'effect': row[4] or '',
                'is_new': bool(row[5]),
            }
            for row in rows
        }
    damage_names = {
        '0': 'Physical', '1': 'Magic', '2': 'Fire',
        '3': 'Lightning', '4': 'Holy',
    }
    grouped = {}
    for weapon_name, variants in regulation.get('weapons', {}).items():
        for affinity, variant in variants.items():
            entry = grouped.setdefault(str(affinity), {
                'weapons': set(), 'damage_types': set(), 'scaling_stats': set(),
            })
            entry['weapons'].add(weapon_name)
            entry['damage_types'].update(
                damage_names[key]
                for key, value in (variant.get('attack') or {}).items()
                if float(value or 0) > 0 and key in damage_names
            )
            entry['scaling_stats'].update(
                key.upper()
                for key, value in (variant.get('scaling') or {}).items()
                if float(value or 0) > 0
            )
    affinity_rows = []
    for name in _boss_affinity_choices(game, 'all'):
        derived = grouped.get(name, {})
        note = editorial.get(name.casefold(), {})
        weapon_count = len(derived.get('weapons') or ())
        damage_types = sorted(derived.get('damage_types') or ())
        scaling_stats = sorted(derived.get('scaling_stats') or ())
        affinity_rows.append({
            'name': name,
            'weapon_count': weapon_count,
            'damage_types': damage_types,
            'scaling_stats': scaling_stats,
            'whetblade': note.get('whetblade', ''),
            'scaling_stat': note.get('scaling_stat') or ', '.join(scaling_stats),
            'damage_type_change': (
                note.get('damage_type_change') or ', '.join(damage_types)
            ),
            'effect': note.get('effect') or (
                f'{weapon_count} weapon records expose this affinity in the '
                'selected regulation. Exact AR and damage channels depend on '
                'the weapon and character attributes.'
            ),
            'is_new': bool(note.get('is_new')),
            'regulation_verified': True,
        })
    return JsonResponse({
        'game': game,
        'regulation_version': regulation['regulation_version'],
        'general_note': general_note,
        'affinities': affinity_rows,
    })


@require_http_methods(['GET'])
def api_sl_err_fortunes(request):
    """Return ERR Fortunes with their distinct Major and Minor slot rules."""
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT id, name, fortune_type, description, buffs, drawbacks, "
            "unique_effects, how_to_unlock, minor_effects "
            "FROM sl_err_fortunes ORDER BY fortune_type, name"
        )).fetchall()

    def _parse(value):
        if not value:
            return []
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return [value]

    fortune_contract = _err_builder_regulation()['fortune_calculation_contract']
    main_modifiers = fortune_contract['main_fortunes']
    minor_modifiers = fortune_contract['minor_fortune']
    fortunes = []
    for row in rows:
        fortune_type = row[2] or 'common'
        minor_effect = row[8] or ''
        available_as_minor = fortune_type != 'basic' and bool(minor_effect)
        fortunes.append({
            'id': row[0],
            'name': row[1],
            'fortune_type': fortune_type,
            'description': row[3] or '',
            'buffs': _parse(row[4]),
            'drawbacks': _parse(row[5]),
            'unique_effects': row[6] or '',
            'how_to_unlock': row[7] or '',
            'minor_effects': minor_effect,
            'modifiers': main_modifiers.get(row[1], {}),
            'minor_modifiers': minor_modifiers if available_as_minor else {},
            'available_as_major': True,
            'available_as_minor': available_as_minor,
            'minor_drawbacks': [],
        })

    from .views_er_err_catalog import err_system_map_details

    for item in fortunes:
        item.update(err_system_map_details("fortunes", item))
    return JsonResponse({
        'regulation_version': _err_builder_regulation()['regulation_version'],
        'fortune_slot_rules': {
            'major': 'Uses the Major benefits and drawbacks.',
            'minor': (
                'Uses only the listed Minor effect. Major benefits and '
                'drawbacks do not carry over.'
            ),
            'basic_fortunes_can_be_minor': False,
        },
        'fortunes': fortunes,
    })

@require_http_methods(['GET'])
def api_sl_boss_registry(request):
    """GET /api/soulslike/bosses/?game=elden_ring&mode=vanilla - Boss list for mortality tracker."""
    requested_game = request.GET.get('game', 'elden_ring')[:32] or 'elden_ring'
    mode = (request.GET.get('mode', '') or 'vanilla')[:32]
    if requested_game == 'nrftw':
        from app.no_rest_for_the_wicked.releases import nrftw_boss_registry
        bosses = nrftw_boss_registry()
        return JsonResponse({
            'game': requested_game, 'mode': 'early_access', 'total': len(bosses),
            'bosses': bosses,
        })
    if requested_game == 'mortal_shell_2':
        from app.mortal_shell_2.mortal_shell_2_releases import mortal_shell_2_boss_registry
        bosses = mortal_shell_2_boss_registry()
        return JsonResponse({
            'game': requested_game, 'mode': 'retail', 'total': len(bosses),
            'bosses': bosses,
        })
    if requested_game not in {'elden_ring', 'err'}:
        return JsonResponse({'error': 'Unsupported game'}, status=400)
    # ERR is a separate public data product even though older run tables store
    # its encounter registry under game='elden_ring', game_mode='err'. Keep
    # that legacy identity inside this function so clients never need to ask
    # for Elden Ring data while displaying an ERR build.
    if requested_game == 'err':
        public_game = 'err'
        registry_game = 'elden_ring'
        mode = 'err'
    else:
        public_game = 'err' if mode == 'err' else 'elden_ring'
        registry_game = 'elden_ring'
    if mode not in ('vanilla', 'err'):
        mode = 'vanilla'
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT boss_key, boss_name, location, region, tier, sort_order "
            "FROM sl_boss_registry WHERE game=:g AND game_mode=:m ORDER BY sort_order"
        ), {'g': registry_game, 'm': mode}).fetchall()
    bosses = [
        {'key': r[0], 'name': r[1], 'location': r[2],
         'region': r[3], 'tier': r[4]}
        for r in rows
    ]
    existing_keys = {boss['key'] for boss in bosses}
    bosses.extend(
        boss for boss in supplemental_bosses(registry_game, mode)
        if boss['key'] not in existing_keys
    )
    bosses = [player_facing_boss(boss) for boss in bosses]
    bosses, combat = _boss_combat_profiles(registry_game, mode, bosses)
    return JsonResponse({
        'game': public_game, 'mode': mode, 'total': len(bosses),
        'data_product': public_game,
        'bosses': bosses, 'combat_data': combat,
    })
