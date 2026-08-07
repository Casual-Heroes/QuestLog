# QuestLog Web - template renderers (GET only, return render())

import json
import logging
import re
import time
import unicodedata
from copy import deepcopy
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote, urlparse

from django.shortcuts import render, redirect
from django.http import JsonResponse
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
from .helpers import (
    web_login_required, web_verified_required, api_login_required, require_verified, add_web_user_context, safe_int, EXCLUDED_USER_IDS,
    fluxer_login_required, create_notification, sanitize_text, get_web_user,
    _is_valid_giphy_url,
)
from .fluxer_webhooks import queue_lfg_embed_edit_for_group as _queue_lfg_embed_edit
from .soulslike_boss_catalog import supplemental_bosses

logger = logging.getLogger(__name__)


_ERR_BUILDER_REGULATION_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'err_builder_regulation_v2_2_9_5.json'
)
_ERR_ENKINDLING_DETERMINISTIC_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'err_enkindling_deterministic_v2_2_9_5.json'
)
_ERR_TALISMAN_DETERMINISTIC_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'err_talisman_deterministic_v2_2_9_5.json'
)
_ERR_TALISMAN_EFFECT_TEXT_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'err_talisman_effect_text_v2_2_9_5.json'
)
_ERR_BINDING_RUNE_DETERMINISTIC_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'err_binding_rune_deterministic_v2_2_9_5.json'
)
_ERR_FORTUNE_DETERMINISTIC_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'err_fortune_deterministic_v2_2_9_5.json'
)
_VANILLA_BUILDER_REGULATION_PATH = (
    Path(__file__).resolve().parent
    / 'data'
    / 'vanilla_builder_regulation_7b6d07c3.json'
)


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


@lru_cache(maxsize=1)
def _err_builder_regulation():
    """Load ERR regulation values plus the deterministic Enkindling contract.

    Enkindling is packaged with the immutable calculation bundle so the desktop
    app can calculate saved/local builds on a first offline launch. The live
    Enkindling endpoint remains the source for descriptions and AoW eligibility.
    """
    with _ERR_BUILDER_REGULATION_PATH.open(encoding='utf-8') as source:
        regulation = json.load(source)
    with _ERR_ENKINDLING_DETERMINISTIC_PATH.open(encoding='utf-8') as source:
        regulation['enkindling'] = json.load(source)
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
    return _err_regulation_armor_by_name().get(key)


def _current_vanilla_armor(name):
    return _vanilla_regulation_armor_by_name().get(_builder_name_key(name))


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
    """Rename active runs tied to a saved build and repair legacy name links."""
    game_mode = 'err' if game == 'err' else 'vanilla'
    result = db.execute(text(
        "UPDATE sl_collection_sessions SET "
        "build_id=COALESCE(build_id, :bid), build_name=:new_name "
        "WHERE user_id=:uid AND ended_at IS NULL AND game_mode=:mode "
        "AND (build_id=:bid OR (build_id IS NULL AND build_name=:old_name))"
    ), {
        'bid': build_id,
        'uid': user_id,
        'mode': game_mode,
        'old_name': old_name,
        'new_name': new_name,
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
# max-upgrade values come from the local ERR v2.2.9.5 ReinforceParamWeapon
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
    """Casual Heroes / QuestLog landing page - accessible to all users."""
    from .landing_context import build_public_landing_context

    context = {
        'web_user': request.web_user,
        'active_page': 'home',
    }
    context.update(build_public_landing_context())
    return render(request, 'questlog_web/landing.html', context)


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
    if destination == 'soulslike':
        return {
            'destination': destination,
            'game_name': game_name,
            'eyebrow': 'Track the journey',
            'title': f'{game_name} tools',
            'description': 'Continue a run, update a build, track progress, or find other players.',
            'href': '/soulslike/',
            'action': 'Open SoulsLike tools',
            'icon': 'skull',
        }
    if destination == 'ffxiv':
        return {
            'destination': destination,
            'game_name': game_name,
            'eyebrow': 'Tools and community',
            'title': 'Final Fantasy XIV',
            'description': 'Open collection, progression, FC recruiting, guide, and community tools.',
            'href': '/ffxiv/tools/',
            'action': 'Open FFXIV tools',
            'icon': 'toolbox',
        }
    if destination == 'survival':
        return {
            'destination': destination,
            'game_name': game_name,
            'eyebrow': 'Servers and players',
            'title': game_name,
            'description': 'Check hosted servers, find players, and open available survival tools.',
            'href': '/survival/',
            'action': 'Open survival tools',
            'icon': 'server',
        }
    return {
        'destination': destination,
        'game_name': game_name,
        'eyebrow': 'Play together',
        'title': game_name,
        'description': 'Find players, groups, communities, creators, and posts for this game.',
        'href': '/lfg/',
        'action': 'Find people to play with',
        'icon': 'users',
    }


def _build_member_home_state(web_user):
    """Build the signed-in homepage's next-action state from durable web data."""
    state = {
        'stage': 'start',
        'game_count': 0,
        'community_count': 0,
        'active_group': None,
        'active_run': None,
        'active_run_count': 0,
        'latest_build': None,
        'focus_game': '',
        'focus_destination': 'generic',
        'recent_games': [],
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
        from .models import WebUserGame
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
            recent_game_rows = db.query(WebUserGame).filter(
                WebUserGame.web_user_id == user_id,
            ).order_by(
                WebUserGame.is_favorite.desc(),
                WebUserGame.updated_at.desc(),
            ).limit(4).all()
            creator_profile = db.query(WebCreatorProfile).filter(
                WebCreatorProfile.user_id == user_id,
            ).first()
            community_count = db.query(WebCommunityMember).filter(
                WebCommunityMember.user_id == user_id,
            ).count()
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
                game_member_count = db.query(WebUserGame.web_user_id).filter(
                    func.lower(WebUserGame.name) == normalized_focus,
                    WebUserGame.web_user_id != user_id,
                ).distinct().count()
                play_together_count = db.query(WebUserGame.web_user_id).filter(
                    func.lower(WebUserGame.name) == normalized_focus,
                    WebUserGame.web_user_id != user_id,
                    WebUserGame.status == 'play_together',
                ).distinct().count()

        active_run = None
        active_run_count = 0
        latest_build = None
        if 'sl_collection_sessions' in available_soulslike_tables:
            with get_db_session() as db:
                active_run_count = db.execute(text("""
                    SELECT COUNT(*)
                    FROM sl_collection_sessions
                    WHERE user_id=:uid AND ended_at IS NULL
                """), {'uid': user_id}).scalar() or 0
                row = None
                if 'sl_user_preferences' in available_soulslike_tables:
                    row = db.execute(text("""
                        SELECT s.session_token, s.build_name, s.game_mode,
                               s.death_count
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
                if row:
                    active_run = {
                        'token': row[0],
                        'build_name': row[1] or 'Active SoulsLike Run',
                        'game_mode': row[2] or 'vanilla',
                        'deaths': row[3] or 0,
                    }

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

        from .game_artwork import normalize_game_artwork_url
        recent_games = [{
            'id': game.id,
            'igdb_id': game.igdb_id,
            'steam_app_id': game.steam_app_id,
            'name': game.name,
            'cover_url': normalize_game_artwork_url(
                game.cover_url,
                game.steam_app_id,
            ),
            'status': game.status,
            'destination': _questlog_game_destination(game.name),
            'is_favorite': bool(game.is_favorite),
        } for game in recent_game_rows]
        if web_user.current_game and not any(
            game['name'].lower() == web_user.current_game.lower()
            for game in recent_games
        ):
            recent_games.insert(0, {
                'id': None,
                'igdb_id': None,
                'steam_app_id': web_user.current_game_appid,
                'name': web_user.current_game,
                'cover_url': _steam_library_cover(
                    web_user.current_game_appid
                ),
                'status': 'playing',
                'destination': _questlog_game_destination(web_user.current_game),
            })
            recent_games = recent_games[:4]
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
            'active_run_count': active_run_count,
            'latest_build': latest_build,
            'focus_game': focus_game,
            'focus_destination': _questlog_game_destination(focus_game),
            'recent_games': recent_games,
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


def _build_member_people_state(web_user):
    """Return privacy-aware people and community context for the member homepage."""
    state = {
        'featured_gamers': [],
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
            import random as _random
            newcomer_users = _random.sample(
                recent_newcomer_pool,
                min(4, len(recent_newcomer_pool)),
            )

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
                    WebCommunity.name,
                    WebCommunity.icon_url,
                    WebCommunity.platform,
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
            for user_id, name, icon_url, platform in community_rows:
                communities.setdefault(user_id, []).append({
                    'name': name,
                    'icon_url': icon_url or '',
                    'platform': platform.value if hasattr(platform, 'value') else str(platform),
                })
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
                if current_game_match:
                    reasons.append(f"Playing {user.current_game}")
                if user.is_live:
                    reasons.insert(0, 'Live now')
                recommendation_score = (
                    len(common_game_names) * 20
                    + len(shared_communities) * 12
                    + len(matching_playstyle) * 6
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
                    'platforms': parse_json_list(user.gaming_platforms)[:4],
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
            spotlight_pool = ranked_members[:12]
            _random.shuffle(spotlight_pool)
            state['featured_gamers'] = spotlight_pool[:2]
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
def discover(request):
    """Discovery homepage - Communities + LFG groups + Streamers + Game servers."""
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

            # Deduplicate by owner - one card per owner, preferring is_primary=True
            seen_owners = set()
            serialized_communities = []
            for c in all_communities:
                if c.owner_id and c.owner_id in seen_owners:
                    continue
                seen_owners.add(c.owner_id)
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
                    resp = _req.get(
                        'https://api.steampowered.com/IPlayerService/GetRecentlyPlayedGames/v1/',
                        params={'key': _STEAM_KEY, 'steamid': steam_id, 'count': 0},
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
                    resp2 = _req.get(
                        'https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/',
                        params={'key': _STEAM_KEY, 'steamid': steam_id,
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
    }
    return render(request, 'questlog_web/discover.html', context)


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
def discover(request):
    """Discovery homepage - Communities + LFG groups + Streamers + Game servers."""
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

            # Deduplicate by owner - one card per owner, preferring is_primary=True
            seen_owners = set()
            serialized_communities = []
            for c in all_communities:
                if c.owner_id and c.owner_id in seen_owners:
                    continue
                seen_owners.add(c.owner_id)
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
                                resp = _req.get(
                                    'https://api.steampowered.com/IPlayerService/GetRecentlyPlayedGames/v1/',
                                    params={'key': _KEY, 'steamid': steam_id, 'count': 0},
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
                                resp2 = _req.get(
                                    'https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/',
                                    params={'key': _KEY, 'steamid': steam_id,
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
        'active_page': 'discover',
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
    return render(request, 'questlog_web/discover.html', context)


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
    context = {
        'web_user': request.web_user,
        'active_page': 'lfg_browse',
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
                'type': 'game_night',
                'rsvp_going': e.rsvp_going,
                'duration_mins': e.duration_mins,
                'rsvp_maybe': e.rsvp_maybe,
                'my_rsvp': gn_rsvp_map.get(e.id),
            }
            for e in game_nights
            if e.community_id in community_map
        ]

        # Web-native LFG groups (QuestLog web, scheduled)
        web_lfg_groups = db.query(WebLFGGroup).filter(
            WebLFGGroup.scheduled_time.isnot(None),
            WebLFGGroup.scheduled_time >= cutoff,
            WebLFGGroup.status.in_(['open', 'full']),
            WebLFGGroup.allow_network_discovery == True,
        ).order_by(WebLFGGroup.scheduled_time).limit(200).all()

        web_lfg_events = [
            {
                'id': g.id,
                'share_token': g.share_token or '',
                'share_url': f'/ql/lfg/{g.share_token}/' if g.share_token else f'/ql/lfg/{g.id}/',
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


@web_verified_required
@add_web_user_context
def lfg_create(request):
    """Create LFG group."""
    import json as _json
    from .models import WebUserGame
    profile_games = []
    if request.web_user:
        with get_db_session() as db:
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
    context = {
        'web_user': request.web_user,
        'active_page': 'lfg_create',
        'profile_games_json': _json.dumps(profile_games),
        'profile_games': profile_games,
        'prefill_game': request.GET.get('game', '').strip()[:200],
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

    now = int(time.time())
    with get_db_session() as db:
        group = db.query(WebLFGGroup).filter_by(id=group_id).with_for_update().first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)
        if group.status not in ('open',):
            return JsonResponse({'error': 'Group is not open for joining'}, status=400)
        if group.current_size >= group.group_size:
            return JsonResponse({'error': 'Group is full'}, status=400)

        existing = db.query(WebLFGMember).filter_by(
            group_id=group_id, user_id=request.web_user.id
        ).first()
        if existing:
            if existing.status == 'joined':
                return JsonResponse({'error': 'You are already in this group'}, status=400)
            # Rejoin capacity check - must re-verify even though we checked above (TOCTOU)
            if group.current_size >= group.group_size:
                return JsonResponse({'error': 'Group is full'}, status=400)
            # Rejoining after leaving - update the existing row
            existing.status = 'joined'
            existing.left_at = None
            raw_role = data.get('role') or None
            existing.role = sanitize_text(raw_role) if raw_role else None
            raw_sel = data.get('selections') or {}
            if isinstance(raw_sel, dict):
                raw_sel = {k: sanitize_text(str(v) if not isinstance(v, str) else v) for k, v in raw_sel.items() if isinstance(k, str)}
            existing.selections = json.dumps(raw_sel) if raw_sel else None
            existing.joined_at = now
        else:
            raw_sel = data.get('selections') or {}
            if isinstance(raw_sel, dict):
                raw_sel = {k: sanitize_text(str(v) if not isinstance(v, str) else v) for k, v in raw_sel.items() if isinstance(k, str)}
            raw_role = data.get('role') or None
            db.add(WebLFGMember(
                group_id=group_id,
                user_id=request.web_user.id,
                role=sanitize_text(raw_role) if raw_role else None,
                selections=json.dumps(raw_sel) if raw_sel else None,
                is_creator=False,
                is_co_leader=False,
                status='joined',
                joined_at=now,
            ))

        group.current_size += 1
        if group.current_size >= group.group_size:
            group.status = 'full'
        group.updated_at = now

        # Capture for embed update before session closes
        origin_platform = group.origin_platform
        origin_group_id = group.origin_group_id
        web_group_id = group.id
        web_group_token = group.share_token or str(group.id)
        web_group_title = group.title
        web_group_game = group.game_name
        allow_network = group.allow_network_discovery
        group_creator_id = group.creator_id
        joiner_name = request.web_user.display_name or request.web_user.username
        joiner_username = request.web_user.username
        raw_sel = data.get('selections') or {}
        joiner_role = data.get('role') or None

        db.commit()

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
        with get_db_session() as db:
            _grp = db.query(WebLFGGroup).filter_by(id=web_group_id).first()
            is_now_full = _grp and _grp.status == 'full'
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
    now = int(time.time())
    with get_db_session() as db:
        group = db.query(WebLFGGroup).filter_by(id=group_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)

        member = db.query(WebLFGMember).filter_by(
            group_id=group_id, user_id=request.web_user.id, status='joined'
        ).first()
        if not member:
            return JsonResponse({'error': 'You are not in this group'}, status=400)
        if member.is_creator:
            return JsonResponse({'error': 'Creators cannot leave their own group - delete it instead'}, status=400)

        member.status = 'left'
        member.left_at = now
        group.current_size = max(0, group.current_size - 1)
        reopened = group.status == 'full'
        if group.status == 'full':
            group.status = 'open'
        group.updated_at = now
        db.commit()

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

    with get_db_session() as db:
        member = db.query(WebLFGMember).filter_by(
            group_id=group_id, user_id=request.web_user.id, status='joined'
        ).first()
        if not member:
            return JsonResponse({'error': 'You are not in this group'}, status=400)

        member.role = sanitize_text(data.get('role') or '', max_length=100) or None
        raw_sel = data.get('selections') or {}
        if isinstance(raw_sel, dict):
            raw_sel = {k: sanitize_text(str(v) if not isinstance(v, str) else v) for k, v in raw_sel.items() if isinstance(k, str)}
        member.selections = json.dumps(raw_sel) if raw_sel else None
        db.commit()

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

    now = int(time.time())
    with get_db_session() as db:
        group = db.query(WebLFGGroup).filter_by(id=group_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)
        is_site_admin = bool(getattr(request.web_user, 'is_admin', False) or getattr(request.web_user, 'is_mod', False))
        if group.creator_id != request.web_user.id and not is_site_admin:
            return JsonResponse({'error': 'Only the group creator can edit it'}, status=403)

        title = (data.get('title') or '').strip()
        if not title:
            return JsonResponse({'error': 'Title is required'}, status=400)
        if len(title) > 200:
            return JsonResponse({'error': 'Title too long (max 200 chars)'}, status=400)

        group_size = safe_int(data.get('group_size') or group.group_size, default=group.group_size, min_val=2, max_val=40)
        if not (2 <= group_size <= 40):
            return JsonResponse({'error': 'Group size must be between 2 and 40'}, status=400)
        if group_size < group.current_size:
            return JsonResponse({'error': f'Group size cannot be less than current member count ({group.current_size})'}, status=400)

        group.title = title
        group.description = (data.get('description') or '')[:2000] or None
        group.group_size = group_size
        group.scheduled_time = data.get('scheduled_time') or None
        group.voice_platform = (data.get('voice_platform') or '')[:50] or None
        group.voice_link = (data.get('voice_link') or '')[:500] or None
        group.updated_at = now
        db.commit()

    return JsonResponse({'success': True})


@web_verified_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='10/h', method='POST', block=True)
def lfg_delete(request, group_id):
    """Cancel an active group, or permanently delete an already-cancelled group."""
    now = int(time.time())
    with get_db_session() as db:
        group = db.query(WebLFGGroup).filter_by(id=group_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)
        is_site_admin = bool(getattr(request.web_user, 'is_admin', False) or getattr(request.web_user, 'is_mod', False))
        if group.creator_id != request.web_user.id and not is_site_admin:
            return JsonResponse({'error': 'Only the group creator can delete it'}, status=403)

        already_cancelled = group.status == 'cancelled'
        ran = group.status == 'full' or (group.current_size or 1) > 1
        creator_id = group.creator_id

        if already_cancelled:
            # Hard delete - remove members then the group (posts cascade via FK)
            db.query(WebLFGMember).filter_by(group_id=group_id).delete()
            db.delete(group)
            db.commit()
            return JsonResponse({'success': True, 'deleted': True})

        group.status = 'cancelled'
        group.updated_at = now
        db.commit()

    # Award legacy if group actually ran
    if ran and creator_id:
        try:
            from .helpers import award_legacy
            award_legacy(creator_id, 'lfg_completed', source='web', ref_id=f"lfg_done_{group_id}")
        except Exception as e:
            logger.warning(f"[LFG] Failed to award legacy for completion on group {group_id}: {e}")

    return JsonResponse({'success': True, 'deleted': False})


@web_verified_required
@require_http_methods(["POST"])
@ratelimit(key='ip', rate='20/h', method='POST', block=True)
def lfg_kick(request, group_id, user_id):
    """Kick a member - creator or co-leader only."""
    now = int(time.time())
    with get_db_session() as db:
        group = db.query(WebLFGGroup).filter_by(id=group_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)

        actor = db.query(WebLFGMember).filter_by(
            group_id=group_id, user_id=request.web_user.id, status='joined'
        ).first()
        if not actor or (not actor.is_creator and not actor.is_co_leader):
            return JsonResponse({'error': 'Only the creator or co-leaders can kick members'}, status=403)

        target = db.query(WebLFGMember).filter_by(
            group_id=group_id, user_id=user_id, status='joined'
        ).first()
        if not target:
            return JsonResponse({'error': 'Member not found'}, status=404)
        if target.is_creator:
            return JsonResponse({'error': 'Cannot kick the group creator'}, status=400)

        target.status = 'kicked'
        target.left_at = now
        group.current_size = max(0, group.current_size - 1)
        if group.status == 'full':
            group.status = 'open'
        group.updated_at = now
        db.commit()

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

    co_leader_ids = set(int(uid) for uid in (data.get('co_leader_ids') or []))

    with get_db_session() as db:
        group = db.query(WebLFGGroup).filter_by(id=group_id).first()
        if not group:
            return JsonResponse({'error': 'Group not found'}, status=404)
        if group.creator_id != request.web_user.id:
            return JsonResponse({'error': 'Only the creator can set co-leaders'}, status=403)

        members = db.query(WebLFGMember).filter_by(
            group_id=group_id, status='joined'
        ).all()
        for m in members:
            if m.is_creator:
                continue
            m.is_co_leader = m.user_id in co_leader_ids
        db.commit()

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
    """QuestLog Network leaderboard - top users by unified web_xp."""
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
            "       wu.current_game, wu.current_game_appid, wu.show_playing_status "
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
                      'sl_leaderboard_entries',
                      'palworld_snapshots',
                      'palworld_player_snapshots'
                  )
            """)).fetchall()
        }

        if 'sl_leaderboard_entries' in available_tables:
            souls_rows = db.execute(text("""
                SELECT le.username, MAX(le.bosses_defeated) AS best_bosses
                FROM sl_leaderboard_entries le
                JOIN web_users wu ON wu.id = le.user_id
                WHERE wu.is_banned=0 AND wu.is_disabled=0
                  AND le.bosses_defeated > 0
                GROUP BY le.user_id, le.username
                ORDER BY best_bosses DESC, le.username ASC
                LIMIT 3
            """)).fetchall()
            soulslike_spotlight = [
                {'username': row[0], 'value': int(row[1] or 0)}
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
            "SELECT wu.id, wu.username, wu.avatar_url, wu.web_xp, wu.web_level "
            "FROM web_users wu "
            "WHERE wu.is_banned=0 AND wu.is_disabled=0 AND wu.is_hidden=0 AND wu.email_verified=1 AND wu.web_xp > 0 "
            "AND wu.id NOT IN :excl "
            "ORDER BY wu.web_xp DESC LIMIT :lim"
        ), {'lim': limit, 'excl': tuple(EXCLUDED_USER_IDS) or (0,)}).fetchall()
    return JsonResponse({'entries': [
        {'rank': i + 1, 'username': r[1], 'avatar_url': r[2] or '', 'xp': r[3], 'level': r[4]}
        for i, r in enumerate(rows)
    ]})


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
    context = {
        'web_user': request.web_user,
        'active_page': 'communities',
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

    # Determine if we're showing status page vs registration form
    show_status_page = bool(active_communities or rejoinable_communities)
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

    # --- Matrix spaces owned by this user ---
    matrix_spaces_data = []
    registered_matrix_ids = set()
    matrix_id = str(getattr(request.web_user, 'matrix_id', '') or '')

    if matrix_id:
        try:
            with get_db_session() as db:
                rows = db.execute(
                    sa_text(
                        "SELECT space_id, space_name, member_count FROM web_matrix_space_settings "
                        "WHERE owner_matrix_id = :mid"
                    ),
                    {'mid': matrix_id},
                ).fetchall()
                matrix_spaces_data = [
                    {'id': r[0], 'name': r[1] or r[0], 'member_count': r[2] or 0}
                    for r in rows
                ]
                if matrix_spaces_data:
                    space_ids = [s['id'] for s in matrix_spaces_data]
                    ph = ','.join(f':m{i}' for i in range(len(space_ids)))
                    params = {f'm{i}': v for i, v in enumerate(space_ids)}
                    rows4 = db.execute(
                        sa_text(f"SELECT platform_id FROM web_communities WHERE platform='matrix' AND platform_id IN ({ph})"),
                        params,
                    ).fetchall()
                    registered_matrix_ids = {r[0] for r in rows4}
        except Exception:
            pass

    picker_context = {
        'fluxer_guilds_json': _json.dumps(fluxer_guilds_data),
        'discord_guilds_json': _json.dumps(discord_guilds_data),
        'matrix_spaces_json': _json.dumps(matrix_spaces_data),
        'registered_fluxer_ids_json': _json.dumps(list(registered_fluxer_ids)),
        'registered_discord_ids_json': _json.dumps(list(registered_discord_ids)),
        'registered_matrix_ids_json': _json.dumps(list(registered_matrix_ids)),
    }

    u = request.web_user
    context = {
        'web_user': u,
        'active_page': 'community_register',
        'has_discord': bool(getattr(u, 'discord_id', None)),
        'has_fluxer': bool(getattr(u, 'fluxer_id', None)),
        'has_matrix': bool(getattr(u, 'matrix_id', None)),
        'existing_revolt_url': getattr(u, 'revolt_url', None) or '',
        'existing_root_url': getattr(u, 'root_url', None) or '',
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
    seen_ids = set()
    library_games_list = []
    ffxiv_char = None
    ffxiv_rewards = []
    steam_ach_events = []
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
            if c.id not in seen_ids:
                seen_ids.add(c.id)
                user_communities.append({
                    'id': c.id, 'name': c.name,
                    'platform': c.platform.value if hasattr(c.platform, 'value') else c.platform,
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
        'user_communities': user_communities,
        'playstyle_choices': ['Casual', 'Hardcore', 'Competitive', 'Completionist', 'Explorer', 'Social'],
        'platform_choices': ['PC', 'PS5', 'PS4', 'Xbox Series', 'Xbox One', 'Switch', 'Mobile', 'Steam Deck'],
        'genre_choices': ['RPG', 'FPS', 'MOBA', 'MMO', 'Strategy', 'Simulation', 'Survival', 'Horror', 'Souls-like', 'Platformer', 'Roguelike', 'Sports', 'Racing', 'Fighting', 'Puzzle'],
        'ffxiv_char': ffxiv_char,
        'ffxiv_rewards': ffxiv_rewards,
        'steam_ach_events': steam_ach_events,
        'legacy_tier_names': {1: 'Wanderer', 2: 'Ranger', 3: 'Warden', 4: 'Champion', 5: 'Ascendant'},
        'listener_api_key': wu.listener_api_key or '',
    }
    return render(request, 'questlog_web/profile.html', context)


@web_verified_required
@add_web_user_context
def profile_edit(request):
    """Edit own profile."""
    user_communities = []
    seen_ids = set()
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
                seen_ids.add(c.id)
                user_communities.append({
                    'id': c.id,
                    'name': c.name,
                    'platform': c.platform.value if hasattr(c.platform, 'value') else c.platform,
                    'icon_url': c.icon_url or '',
                })
        # Also include communities the user owns (owners are implicit members)
        owned = db.query(WebCommunity).filter(
            WebCommunity.owner_id == request.web_user.id,
            WebCommunity.is_active == True,
            WebCommunity.network_status == 'approved',
        ).order_by(WebCommunity.name).all()
        for c in owned:
            if c.id not in seen_ids:
                seen_ids.add(c.id)
                user_communities.append({
                    'id': c.id,
                    'name': c.name,
                    'platform': c.platform.value if hasattr(c.platform, 'value') else c.platform,
                    'icon_url': c.icon_url or '',
                })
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
                    if c.id not in seen_ids:
                        seen_ids.add(c.id)
                        user_communities.append({
                            'id': c.id, 'name': c.name,
                            'platform': c.platform.value if hasattr(c.platform, 'value') else c.platform,
                            'icon_url': c.icon_url or '',
                        })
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
                    if c.id not in seen_ids:
                        seen_ids.add(c.id)
                        user_communities.append({
                            'id': c.id, 'name': c.name,
                            'platform': c.platform.value if hasattr(c.platform, 'value') else c.platform,
                            'icon_url': c.icon_url or '',
                        })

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
    """Getting Started guide - how QuestLog works."""
    return render(request, 'questlog_web/getting_started.html', {
        'web_user': request.web_user,
        'active_page': 'getting_started',
    })


@web_login_required
@add_web_user_context
def hero_shop(request):
    """Hero Shop - browse and buy flairs with Hero Points."""
    context = {
        'web_user': request.web_user,
        'active_page': 'shop',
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
                servers.append({
                    'id': db_game.game_key,
                    'online': amp.get('online', '-') if amp else '-',
                    'max': amp.get('max', '-') if amp else '-',
                    'status_label': amp.get('status_label', 'Unknown') if amp else 'Unknown',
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
    if request.web_user:
        score = request.web_user.legacy_score or 0
        current_tier = request.web_user.legacy_tier or 1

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
    }
    return render(request, 'questlog_web/legacy.html', context)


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
                "footer": "QuestLog Network - casual-heroes.comlfg/",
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


@add_web_user_context
@require_http_methods(['GET'])
@ratelimit(key='ip', rate='30/m', block=True)
def api_steamquest_library(request):
    """GET /ql/api/steamquest/library/ - fetch + cache user's Steam owned games."""
    from .helpers import STEAM_API_KEY
    from .steam_auth import get_steam_owned_games
    from django.core.cache import cache

    web_user = request.web_user
    if not web_user or not web_user.steam_id:
        return JsonResponse({'ok': False, 'error': 'Steam account not linked. Link Steam in your settings.'}, status=400)

    cache_key = f'steamquest_library_{web_user.steam_id}'
    cached = cache.get(cache_key)
    if cached is not None:
        return JsonResponse({'ok': True, 'games': cached, 'cached': True})

    games = get_steam_owned_games(web_user.steam_id, STEAM_API_KEY, include_free=True)
    if games is None:
        return JsonResponse({'ok': False, 'error': 'Could not fetch Steam library. Make sure your Steam profile is set to Public in Steam privacy settings.'}, status=502)

    cache.set(cache_key, games, 600)
    return JsonResponse({'ok': True, 'games': games, 'cached': False})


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
            'has_multiplayer':     1  in cats or 9 in cats,
            'has_co_op':           9  in cats or 38 in cats,
            'has_controller':      28 in cats or 33 in cats or 18 in cats,
            'has_full_controller': 28 in cats,
            'has_trading_cards':   29 in cats,
            'has_cloud':           23 in cats,
            'has_workshop':        30 in cats,
            'has_achievements':    22 in cats,
            'has_remote_play':     41 in cats or 42 in cats or 43 in cats,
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
            ach_resp = http_requests.get(
                f'https://api.steampowered.com/ISteamUserStats/GetPlayerAchievements/v1/',
                params={'key': STEAM_API_KEY, 'steamid': web_user.steam_id, 'appid': app_id},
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


@web_login_required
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
    to_sync = [aid for aid in all_ids if aid not in synced]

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
                'type': 'game_night',
                'rsvp_going': e.rsvp_going,
                'duration_mins': e.duration_mins,
                'rsvp_maybe': e.rsvp_maybe,
                'my_rsvp': gn_rsvp_map.get(e.id),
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
                'share_url': f'/ql/lfg/{g.share_token}/' if g.share_token else f'/ql/lfg/{g.id}/',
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
@add_web_user_context
@ratelimit(key='ip', rate='5/h', block=True)
def api_submit_feedback(request):
    """Submit user feedback. Logged-in preferred but anonymous allowed."""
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
    user_id = request.web_user.id if request.web_user else None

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
        discord_webhook_url = discord_webhook_cfg.value if discord_webhook_cfg else None

    author_name = 'Anonymous'
    if request.web_user:
        author_name = request.web_user.display_name or request.web_user.username

    admin_url = f'https://questlog.casual-heroes.com/admin/?tab=feedback'
    embed = {
        'title': f'[{category.upper()}] {subject}',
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
    if discord_webhook_url and discord_webhook_url.startswith('https://discord.com/api/webhooks/'):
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
            for key, val in [
                ('feedback_fluxer_channel_id', data.get('fluxer_channel_id', '').strip()),
                ('feedback_discord_webhook_url', data.get('discord_webhook_url', '').strip()),
            ]:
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
            'discord_webhook_url': discord_cfg.value or '' if discord_cfg else '',
        })


@add_web_user_context
@require_http_methods(['GET'])
def page_feedback(request):
    """Public feedback submission page."""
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
    Validates one weapon slot's Enkindling selection before saving. Rejects (returns
    None, None) if the affix isn't actually eligible for that AoW (per
    sl_err_aow_eligible_affixes) or the rarity is invalid - prevents a client sending
    an arbitrary affix name to get an effect that AoW was never meant to grant.
    Returns (affix_name, rarity) both normalized, or (None, None) to store nothing.
    """
    if not aow_name or not affix_name or not rarity:
        return None, None
    rarity = str(rarity).strip().lower()
    rarity = _ENKINDLE_RARITY_ALIASES.get(rarity, rarity)
    if rarity not in _ENKINDLE_RARITIES:
        return None, None
    affix_name = sanitize_text(str(affix_name)[:64])
    def _find_eligible(active_db):
        # Mundane is universal and is also what the eligible-affix endpoint
        # returns when an Ash of War has no matching/seeded eligibility rows.
        if affix_name.casefold() == 'mundane':
            return active_db.execute(text("""
                SELECT name FROM sl_err_enkindling_affixes
                WHERE LOWER(name) = 'mundane'
            """)).fetchone()
        return active_db.execute(text("""
                SELECT 1 FROM sl_err_aow_eligible_affixes e
                JOIN sl_err_aow_skills s ON s.id = e.aow_id
                JOIN sl_err_enkindling_affixes a ON a.id = e.affix_id
                WHERE LOWER(s.name) = LOWER(:aow) AND LOWER(a.name) = LOWER(:affix)
            """), {'aow': str(aow_name)[:200], 'affix': affix_name}).fetchone()

    try:
        if db is not None:
            row = _find_eligible(db)
        else:
            with get_db_session() as active_db:
                row = _find_eligible(active_db)
    except Exception:
        logger.warning("_sanitize_enkindling: DB unavailable, rejecting")
        return None, None
    if not row:
        logger.warning(
            "Rejected Enkindling selection aow=%r affix=%r rarity=%r",
            aow_name, affix_name, rarity,
        )
        return None, None
    return affix_name, rarity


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
    sl_err_aow_eligible_affixes, keyed by each slot's already-equipped aow_name.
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


@ensure_csrf_cookie
@add_web_user_context
def soulslike_hub(request):
    """SoulsLike hub landing page with live community stats."""
    stats = {
        'total_runs': 0,
        'active_runs': 0,
        'total_deaths': 0,
        'bosses_killed': 0,
        'items_collected': 0,
        'total_builds': 0,
        'leaderboard': 0,
    }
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
                          'sl_leaderboard_entries'
                      )
                """)).fetchall()
            }
            # Only count public non-archived runs from non-banned users
            PUBLIC = "JOIN web_users u ON u.id = s.user_id WHERE s.is_public=1 AND u.is_banned=0 AND (s.is_archived=0 OR s.is_archived IS NULL)"
            if 'sl_collection_sessions' in available_tables:
                stats['total_runs'] = db.execute(text(
                    f'SELECT COUNT(*) FROM sl_collection_sessions s {PUBLIC}'
                )).scalar() or 0
                stats['active_runs'] = db.execute(text(
                    f'SELECT COUNT(*) FROM sl_collection_sessions s {PUBLIC} AND s.ended_at IS NULL'
                )).scalar() or 0
                stats['total_deaths'] = db.execute(text(
                    f'SELECT COALESCE(SUM(s.death_count),0) FROM sl_collection_sessions s {PUBLIC}'
                )).scalar() or 0
                if 'sl_session_bosses' in available_tables:
                    stats['bosses_killed'] = db.execute(text(
                        f'SELECT COUNT(*) FROM sl_session_bosses sb '
                        f'JOIN sl_collection_sessions s ON s.id=sb.session_id {PUBLIC} AND sb.is_defeated=1'
                    )).scalar() or 0
                if 'sl_collection_item_status' in available_tables:
                    stats['items_collected'] = db.execute(text(
                        f'SELECT COUNT(*) FROM sl_collection_item_status si '
                        f'JOIN sl_collection_sessions s ON s.id=si.session_id {PUBLIC} AND si.is_collected=1'
                    )).scalar() or 0
            if 'sl_er_builds' in available_tables:
                stats['total_builds'] += db.execute(text(
                    'SELECT COUNT(*) FROM sl_er_builds WHERE is_public=1'
                )).scalar() or 0
            if 'sl_err_builds' in available_tables:
                stats['total_builds'] += db.execute(text(
                    'SELECT COUNT(*) FROM sl_err_builds WHERE is_public=1'
                )).scalar() or 0
            if 'sl_collection_sessions' in available_tables:
                stats['leaderboard'] = db.execute(text(
                    'SELECT COUNT(DISTINCT s.user_id) '
                    'FROM sl_collection_sessions s '
                    'JOIN web_users u ON u.id=s.user_id '
                    'WHERE s.is_public=1 AND u.is_banned=0'
                )).scalar() or 0
    except Exception as e:
        logger.warning('soulslike_hub: stats query failed: %s', e)

    return render(request, 'questlog_web/soulslike_hub.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_hub',
        'stats': stats,
        'games_list': [
            'Elden Ring', 'Elden Ring Reforged',
        ],
    })


def api_sl_hub_stats(request):
    """GET /api/soulslike/hub-stats/?game=all|elden_ring|err"""
    game = request.GET.get('game', 'all')[:16]
    if game not in {'all', 'elden_ring', 'err'}:
        return JsonResponse({'error': 'unsupported game'}, status=404)
    stats = {}
    try:
        with get_db_session() as db:
            PUBLIC = "JOIN web_users u ON u.id = s.user_id WHERE s.is_public=1 AND u.is_banned=0 AND (s.is_archived=0 OR s.is_archived IS NULL)"
            game_filter = ''
            if game == 'elden_ring':
                game_filter = " AND s.game='elden_ring' AND (s.game_mode IS NULL OR s.game_mode != 'err')"
            elif game == 'err':
                game_filter = " AND s.game_mode='err'"
            stats['total_runs']      = db.execute(text(f'SELECT COUNT(*) FROM sl_collection_sessions s {PUBLIC}{game_filter}')).scalar() or 0
            stats['active_runs']     = db.execute(text(f'SELECT COUNT(*) FROM sl_collection_sessions s {PUBLIC}{game_filter} AND s.ended_at IS NULL')).scalar() or 0
            stats['total_deaths']    = db.execute(text(f'SELECT COALESCE(SUM(s.death_count),0) FROM sl_collection_sessions s {PUBLIC}{game_filter}')).scalar() or 0
            stats['bosses_killed']   = db.execute(text(f'SELECT COUNT(*) FROM sl_session_bosses sb JOIN sl_collection_sessions s ON s.id=sb.session_id {PUBLIC}{game_filter} AND sb.is_defeated=1')).scalar() or 0
            stats['items_collected'] = db.execute(text(f'SELECT COUNT(*) FROM sl_collection_item_status si JOIN sl_collection_sessions s ON s.id=si.session_id {PUBLIC}{game_filter} AND si.is_collected=1')).scalar() or 0
            if game == 'elden_ring':
                stats['total_builds'] = db.execute(text('SELECT COUNT(*) FROM sl_er_builds WHERE is_public=1')).scalar() or 0
            elif game == 'err':
                stats['total_builds'] = db.execute(text('SELECT COUNT(*) FROM sl_err_builds WHERE is_public=1')).scalar() or 0
            else:  # all enabled games
                er_builds  = db.execute(text('SELECT COUNT(*) FROM sl_er_builds WHERE is_public=1')).scalar() or 0
                err_builds = db.execute(text('SELECT COUNT(*) FROM sl_err_builds WHERE is_public=1')).scalar() or 0
                stats['total_builds'] = er_builds + err_builds
            leaderboard_game_filter = ''
            if game == 'elden_ring':
                leaderboard_game_filter = (
                    " AND s.game='elden_ring'"
                    " AND (s.game_mode IS NULL OR s.game_mode != 'err')"
                )
            elif game == 'err':
                leaderboard_game_filter = (
                    " AND (s.game='err' OR s.game_mode='err')"
                )
            stats['leaderboard'] = db.execute(text(
                'SELECT COUNT(DISTINCT s.user_id) '
                'FROM sl_collection_sessions s '
                'JOIN web_users u ON u.id=s.user_id '
                'WHERE s.is_public=1 AND u.is_banned=0'
                f'{leaderboard_game_filter}'
            )).scalar() or 0
    except Exception:
        stats = {'total_runs':0,'active_runs':0,'total_deaths':0,'bosses_killed':0,'items_collected':0,'total_builds':0,'leaderboard':0}
    return JsonResponse(stats)


# ============================================================================
# SURVIVAL HUB (Palworld today, other survival games later)
# ============================================================================

@ensure_csrf_cookie
@add_web_user_context
def survival_hub(request):
    """Survival and hosted-games landing page.

    Palworld has a dedicated analytics pipeline, while the hosted-game catalog
    is driven by the same SiteActivityGame records used by Hosted Games.
    """
    import asyncio
    from app.models import SiteActivityGame
    from app.views import fetch_instance_data

    stats = {'total_players': 0, 'total_pals': 0, 'total_guilds': 0, 'total_captures': 0}
    hosted_games = []
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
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

            amp_instance_names = [
                game.amp_instance_id
                for game in db_games
                if game.amp_instance_id
            ]
            amp_data_map = {}
            if amp_instance_names:
                amp_results = loop.run_until_complete(asyncio.gather(
                    *(fetch_instance_data(name) for name in amp_instance_names),
                    return_exceptions=True,
                ))
                amp_data_map = {
                    result.get('id'): result
                    for result in amp_results
                    if isinstance(result, dict)
                }

            hosted_games = [
                {
                    'id': game.game_key,
                    'name': game.display_name,
                    'steam_appid': game.steam_appid,
                    'steam_header_url': game.steam_header_url,
                    'custom_img': game.custom_img,
                    'online': amp_data_map[game.amp_instance_id].get('online', '-'),
                    'max': amp_data_map[game.amp_instance_id].get('max', '-'),
                }
                for game in db_games
                if game.amp_instance_id
                and game.amp_instance_id in amp_data_map
                and amp_data_map[game.amp_instance_id].get('live_now', False)
            ]

            palworld_tables = {
                row[0]
                for row in db.execute(text("""
                    SELECT TABLE_NAME
                    FROM information_schema.TABLES
                    WHERE TABLE_SCHEMA=DATABASE()
                      AND TABLE_NAME IN (
                          'palworld_snapshots',
                          'palworld_player_snapshots',
                          'palworld_pal_snapshots'
                      )
                """)).fetchall()
            }
            if {
                'palworld_snapshots',
                'palworld_player_snapshots',
                'palworld_pal_snapshots',
            } <= palworld_tables:
                latest_ids = db.execute(text(
                    "SELECT id FROM palworld_snapshots ps "
                    "WHERE snapshot_date = (SELECT MAX(snapshot_date) FROM palworld_snapshots WHERE instance_name = ps.instance_name) "
                    "AND parse_ok = 1"
                )).fetchall()
                ids = [r[0] for r in latest_ids]
                if ids:
                    stats['total_players'] = db.execute(text(
                        "SELECT COUNT(*) FROM palworld_player_snapshots WHERE snapshot_id IN :ids"
                    ).bindparams(bindparam('ids', expanding=True)), {'ids': ids}).scalar() or 0
                    stats['total_pals'] = db.execute(text(
                        "SELECT COUNT(*) FROM palworld_pal_snapshots WHERE snapshot_id IN :ids"
                    ).bindparams(bindparam('ids', expanding=True)), {'ids': ids}).scalar() or 0
                    stats['total_guilds'] = db.execute(text(
                        "SELECT COUNT(DISTINCT guild_id) FROM palworld_player_snapshots WHERE snapshot_id IN :ids AND guild_id IS NOT NULL"
                    ).bindparams(bindparam('ids', expanding=True)), {'ids': ids}).scalar() or 0
                    stats['total_captures'] = db.execute(text(
                        "SELECT COALESCE(SUM(total_captures), 0) FROM palworld_player_snapshots WHERE snapshot_id IN :ids"
                    ).bindparams(bindparam('ids', expanding=True)), {'ids': ids}).scalar() or 0
    except Exception as e:
        logger.warning('survival_hub: stats query failed: %s', e)
    finally:
        loop.close()

    return render(request, 'questlog_web/survival_hub.html', {
        'web_user': request.web_user,
        'active_page': 'survival_hub',
        'stats': stats,
        'hosted_games': hosted_games,
    })


def _palworld_display_name(character_id: str) -> tuple[str, bool]:
    """Palworld's raw CharacterID is a CamelCase code (e.g. 'KendoFrog',
    'BOSS_LeafMomonga') - not something to show a player directly. Splits
    CamelCase into spaced words and strips the BOSS_ prefix, returning
    (display_name, is_boss) so the template can badge boss variants instead of
    showing an ugly raw prefix."""
    is_boss = character_id.startswith('BOSS_') or character_id.lower().startswith('boss_')
    name = character_id[5:] if is_boss else character_id
    # Insert a space before each capital that follows a lowercase letter/digit
    spaced = re.sub(r'(?<=[a-z0-9])(?=[A-Z])', ' ', name)
    return spaced, is_boss


@ensure_csrf_cookie
@add_web_user_context
def survival_palworld(request):
    """Palworld detail page - Best Pals (IV leaderboard), Top Catcher, Highest
    Level, then Community Health. Reads the latest daily snapshot only (not
    historical trends - that's a future addition once there's demand)."""
    context_data = {
        'best_pals': [], 'top_catchers': [], 'top_levels': [],
        'guilds': [], 'snapshot': None,
    }
    try:
        with get_db_session() as db:
            # Most recent successfully-parsed snapshot per instance - if multiple
            # Palworld instances exist later, this takes the newest snapshot
            # across all of them combined (fine while there's only one instance).
            snapshot_row = db.execute(text(
                "SELECT id, instance_name, snapshot_date, taken_at, total_players, total_pals, total_guilds "
                "FROM palworld_snapshots WHERE parse_ok = 1 ORDER BY snapshot_date DESC, taken_at DESC LIMIT 1"
            )).fetchone()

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
    ip = request.META.get('HTTP_CF_CONNECTING_IP') or request.META.get('REMOTE_ADDR', '')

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
        'url': '/static/downloads/EldenTracker-latest-1.1.zip',
    })


# =============================================================================
# SOULSLIKE BUILD PLANNER
# =============================================================================

@add_web_user_context
def soulslike_builder(request):
    """Build planner for Elden Ring. All item data loaded client-side via API."""
    return render(request, 'questlog_web/soulslike_builder.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_builder',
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
    return render(request, 'questlog_web/soulslike_builds_browse.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_builds_browse',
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
    """My builds page - lists all of the user's ER and ERR builds."""
    uid = request.web_user.id

    def optional_rows(statement, params, label):
        try:
            with get_db_session() as db:
                return db.execute(text(statement), params).fetchall()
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

    # Get active run tokens keyed by build name (for linking)
    active_runs = optional_rows("""
            SELECT build_id, build_name, session_token
            FROM sl_collection_sessions
            WHERE user_id=:uid AND ended_at IS NULL
        """, {'uid': uid}, 'active run')

    # Map by build_id and build_name for fallback matching
    active_by_id   = {r[0]: r[2] for r in active_runs if r[0]}
    active_by_name = {r[1]: r[2] for r in active_runs}

    import datetime

    def fmt_row(r, game_mode):
        try:
            updated = datetime.datetime.utcfromtimestamp(r[7]).strftime('%b %d, %Y')
        except Exception:
            updated = ''
        build_id = r[0]
        name     = r[1]
        # Find active run token by id first, then name
        run_token = active_by_id.get(build_id) or active_by_name.get(name)
        return {
            'id':          build_id,
            'name':        name,
            'level':       r[2] or 1,
            'playstyle':   r[3] or 'pve',
            'is_public':   bool(r[4]),
            'share_token': r[5] or '',
            'updated':     updated,
            'game_mode':   game_mode,
            'game_label':  'ERR' if game_mode == 'err' else 'ER',
            'run_token':   run_token or '',
        }

    builds = [fmt_row(r, 'vanilla') for r in er_rows] + \
             [fmt_row(r, 'err') for r in err_rows]
    builds.sort(key=lambda b: b['updated'], reverse=True)

    # R2 builds
    r2_rows = optional_rows("""
        SELECT b.id, b.name, b.share_token, b.is_public, b.playstyle,
               b.updated_at, a1.name as primary_arch, a2.name as secondary_arch
        FROM r2_builds b
        LEFT JOIN r2_archetypes a1 ON b.primary_archetype_id = a1.id
        LEFT JOIN r2_archetypes a2 ON b.secondary_archetype_id = a2.id
        WHERE b.user_id = :uid
        ORDER BY b.updated_at DESC
    """, {'uid': uid}, 'Remnant 2 build')

    r2_builds = []
    for r in r2_rows:
        try:
            updated = datetime.datetime.utcfromtimestamp(r[5]).strftime('%b %d, %Y')
        except Exception:
            updated = ''
        r2_builds.append({
            'id': r[0], 'name': r[1], 'token': r[2], 'is_public': bool(r[3]),
            'playstyle': r[4] or '', 'updated': updated,
            'primary_arch': r[6] or '', 'secondary_arch': r[7] or '',
        })

    return render(request, 'questlog_web/sl_my_builds.html', {
        'web_user':    request.web_user,
        'active_page': 'sl_my_builds',
        'builds':      builds,
        'r2_builds':   r2_builds,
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
        for value in classes:
            current = current_by_name.get(value['name'].casefold())
            if current:
                value.update({
                    key: current[key]
                    for key in (
                        'level', 'vigor', 'mind', 'endurance', 'strength',
                        'dexterity', 'intelligence', 'faith', 'arcane'
                    )
                })
        if game == 'err':
            response['regulation_version'] = regulation['regulation_version']
        else:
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
        if game == 'err':
            response['regulation_version'] = regulation['regulation_version']
        else:
            response['regulation_sha256'] = regulation['regulation_sha256']
        return JsonResponse(response)
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT stat, curve_json FROM sl_derived_stat_curves WHERE game = :g"
        ), {'g': game}).fetchall()
    return JsonResponse({'curves': {r[0]: json.loads(r[1]) for r in rows}})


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
    for r in rows:
        affinities = _err_weapon_affinities(r[26], r[25]) if game == 'err' else []
        current_variant = None
        if game in ('elden_ring', 'err'):
            current_variants = (
                current_builder_weapons.get(r[1], {})
                if game == 'err'
                else (_current_vanilla_weapon_variants(r[1]) or {})
            )
            current_variant = current_variants.get('Standard')
            if current_variant is None and current_variants:
                current_variant = next(iter(current_variants.values()))
        current_attack = (current_variant or {}).get('attack', {})
        current_requirements = (current_variant or {}).get('requirements', {})
        weapons.append(
            {'id': r[0], 'name': r[1], 'type': r[2],
             'damage': {
                 'phy': current_attack.get('0', 0) if current_variant else r[3],
                 'mag': current_attack.get('1', 0) if current_variant else r[4],
                 'fir': current_attack.get('2', 0) if current_variant else r[5],
                 'lit': current_attack.get('3', 0) if current_variant else r[6],
                 'hol': current_attack.get('4', 0) if current_variant else r[7],
             },
             'critical': r[8],
             'weight': float((current_variant or {}).get('weight', r[9]) or 0),
             'scaling': {'str': r[10], 'dex': r[11], 'int': r[12], 'fai': r[13], 'arc': r[14]},
             'requirements': {
                 'str': current_requirements.get('str', 0) if current_variant else r[15],
                 'dex': current_requirements.get('dex', 0) if current_variant else r[16],
                 'int': current_requirements.get('int', 0) if current_variant else r[17],
                 'fai': current_requirements.get('fai', 0) if current_variant else r[18],
                 'arc': current_requirements.get('arc', 0) if current_variant else r[19],
             },
             'is_somber': (
                 current_variant.get('max_upgrade') == 10
                 if current_variant else bool(r[20])
             ), 'special': r[21] or '', 'image_url': r[22] or '',
             # is_infusable: can apply affinities (Heavy/Blood/etc)
             'is_infusable': r[23] != 1,
             # is_locked_skill: AoW/skill CANNOT be swapped - true for unique weapons
             'is_locked_skill': bool(r[24]),
             'default_skill': r[21] or '',
             # ERR fixed affinity effects. `affinity` keeps simple clients
             # compatible; `affinities` preserves multi-affinity weapons.
             'affinity': affinities[0] if affinities else None,
             'affinities': affinities}
        )

    return JsonResponse({
        'weapons': weapons,
        'weapon_types': [r[0] for r in types],
    })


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

    return JsonResponse({'spells': [
        {'id': r[0], 'name': r[1], 'type': r[2] or 'Sorcery', 'fp_cost': r[3] or 0,
         'slots': r[4] or 0,
         'requirements': {'int': r[5] or 0, 'fai': r[6] or 0, 'arc': r[7] or 0},
         'image_url': r[8] or '',
         'school': r[9] or ''}
        for r in rows
    ]})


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
            'modifiers': (current or {}).get('modifiers', {}),
            'image_url': r[4] or '',
        })
    response = {'talismans': talismans}
    if game == 'err':
        response['regulation_version'] = _err_builder_regulation()['regulation_version']
    elif game == 'elden_ring':
        response['regulation_sha256'] = _vanilla_builder_regulation()[
            'regulation_sha256'
        ]
    return JsonResponse(response)


@require_http_methods(['GET'])
def api_sl_aow(request):
    game  = request.GET.get('game', 'elden_ring')[:32]
    q     = request.GET.get('q', '')[:100]
    limit = safe_int(request.GET.get('limit', 1000), 1000, 1, 1000)

    with get_db_session() as db:
        if q:
            rows = db.execute(text(
                "SELECT id, name, affinity, fp_cost, compatible_weapon_types, image_url "
                "FROM sl_ashes_of_war WHERE game = :g AND name LIKE :q "
                "ORDER BY name LIMIT :lim"
            ), {'g': game, 'q': f'%{q}%', 'lim': limit}).fetchall()
        else:
            rows = db.execute(text(
                "SELECT id, name, affinity, fp_cost, compatible_weapon_types, image_url "
                "FROM sl_ashes_of_war WHERE game = :g ORDER BY name LIMIT :lim"
            ), {'g': game, 'lim': limit}).fetchall()

    return JsonResponse({'aow': [
        {'id': r[0], 'name': r[1], 'affinity': r[2] or 'standard',
         'fp_cost': r[3] or 0, 'compatible': r[4] or '', 'image_url': r[5] or ''}
        for r in rows
    ]})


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

    return JsonResponse({
        'general_changes': general[0] if general else '',
        'skills': [
            {
                'name': r[0], 'armaments': r[1] or '', 'affinity': r[2] or '',
                'effect': r[3] or '', 'scaling_note': r[4] or '',
                'acquisition': r[5] or '', 'is_new': bool(r[6]),
                'is_unique_skill': bool(r[7]), 'unique_weapon_name': r[8] or '',
            }
            for r in rows
        ],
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

    return JsonResponse({
        'system_overview': system[0] if system else '',
        'curios': [
            {
                'name': r[0], 'trigger': r[1] or '',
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
    Returns the affixes a specific base Ash of War can roll when enkindled, sourced
    from sl_err_aow_eligible_affixes (per-AoW eligibility, separate from
    sl_err_enkindled_aow which tracks actual rolled instances). Falls back to "Mundane
    only" if the AoW has no eligibility rows seeded yet (rather than showing all 39,
    which would be wrong) - only Mundane is documented as universally available.
    """
    aow_name = request.GET.get('aow', '').strip()[:200]
    if not aow_name:
        return JsonResponse({'error': 'aow parameter required'}, status=400)

    with get_db_session() as db:
        # Unknown AoW name (naming mismatch between what a build saved and what's in
        # sl_err_aow_skills, e.g. a unique-skill variant name or stale/renamed entry) -
        # degrade to "Mundane only" instead of erroring, since Mundane is documented
        # as universally available on every Ash of War regardless of eligibility data.
        aow_row = db.execute(text(
            "SELECT id FROM sl_err_aow_skills WHERE name=:name"
        ), {'name': aow_name}).fetchone()

        rows = []
        if aow_row:
            rows = db.execute(text("""
                SELECT a.name, a.affinity, a.effect_1_star, a.effect_2_star, a.effect_3_star,
                       a.static_effect_1, a.static_effect_2, a.static_effect_3
                FROM sl_err_aow_eligible_affixes e
                JOIN sl_err_enkindling_affixes a ON a.id = e.affix_id
                WHERE e.aow_id = :aow_id
                ORDER BY a.name
            """), {'aow_id': aow_row[0]}).fetchall()

        # Degrade to "Mundane only" whenever there are zero eligibility rows - either the
        # AoW name has no match at all (naming mismatch/stale entry), or it matched but has
        # no seeded eligibility data (e.g. Shield Strike). Mundane is documented as
        # universally available on every Ash of War regardless of eligibility data.
        if not rows:
            rows = db.execute(text("""
                SELECT name, affinity, effect_1_star, effect_2_star, effect_3_star,
                       static_effect_1, static_effect_2, static_effect_3
                FROM sl_err_enkindling_affixes WHERE name='Mundane'
            """)).fetchall()

    def _parse(raw):
        if not raw:
            return None
        try:
            return json.loads(raw)
        except (TypeError, ValueError):
            return None

    return JsonResponse({
        'aow': aow_name,
        'affixes': [
            {
                'name': r[0], 'affinity': r[1],
                'tiers': [
                    {'star': 1, 'text': r[2] or '', 'static_effect': _parse(r[5])},
                    {'star': 2, 'text': r[3] or '', 'static_effect': _parse(r[6])},
                    {'star': 3, 'text': r[4] or '', 'static_effect': _parse(r[7])},
                ],
            }
            for r in rows
        ],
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
    return JsonResponse({'fortunes': [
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
        runes_by_category.setdefault(rune_type, []).append({
            'name': name, 'effect': effect or '',
            'max_forge_level': max_forge, 'ng_plus_only': bool(ng_plus),
            'modifiers': rune_contract.get(name, {}),
        })

    return JsonResponse({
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

    return JsonResponse({'tears': [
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
        }
        if game == 'err':
            response['regulation_version'] = regulation['regulation_version']
        else:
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
            regulation['weapons'].get(weapon_name)
            if game == 'err'
            else _current_vanilla_weapon_variants(weapon_name)
        )
        if current_variants is not None:
            response = {
                'variants': [
                    {
                        'affinity': affinity,
                        'is_dlc': bool(values.get('is_dlc', False)),
                        **values,
                    }
                    for affinity, values in current_variants.items()
                ]
            }
            if game == 'err':
                response['regulation_version'] = regulation[
                    'regulation_version'
                ]
            else:
                response['regulation_sha256'] = regulation[
                    'regulation_sha256'
                ]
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
    return JsonResponse({'ashes': [
        {'name': r[0], 'fp_cost': r[1] or 0, 'hp_cost': r[2] or 0,
         'enrage_fp_cost': r[3] or 0, 'summon_type': r[4] or 'grave',
         'passive_behavior': r[5] or '', 'enraged_behavior': r[6] or '',
         'acquisition': r[7] or '', 'is_new_to_err': bool(r[8])}
        for r in rows
    ]})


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
            return JsonResponse({'tears': [
                {'name': r[0], 'effect': r[1] or '', 'location': r[2] or '',
                 'duration': r[3] or '', 'is_new': bool(r[4])}
                for r in rows
            ]})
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
                {'name': 'Opaline Hardtear', 'effect': 'Temporarily boosts all damage negation'},
                {'name': 'Bloodsucking Cracked Tear', 'effect': 'Temporarily boosts attack power but continuously drains HP'},
                {'name': 'Spiked Cracked Tear', 'effect': 'Temporarily boosts charged attack power'},
                {'name': 'Twiggy Cracked Tear', 'effect': 'Prevents rune loss upon death for a time'},
                {'name': 'Purifying Crystal Tear', 'effect': 'Negates Mohg\'s Shackle curse'},
                {'name': 'Leaden Hardtear', 'effect': 'Temporarily increases poise'},
                {'name': 'Cerulean Hidden Tear', 'effect': 'Eliminates all FP consumption for a brief time'},
                {'name': 'Perfume Bottle (Crystal Tear form)', 'effect': 'Temporarily boosts Perfumer\'s power'},
                {'name': 'Deflecting Hardtear', 'effect': 'Temporarily allows attacking without breaking guard'},
                {'name': 'Crimsonspill Crystal Tear', 'effect': 'Temporarily boosts max HP'},
            ]
            regulation = _vanilla_builder_regulation()
            regulation_tears = regulation.get('crystal_tears', {})
            for tear in er_tears:
                current = regulation_tears.get(tear['name']) or {}
                tear.update(deepcopy(current))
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
    for r in rows:
        current = (
            _current_err_armor(r[1])
            if game == 'err'
            else (
                _current_vanilla_armor(r[1])
                if game == 'elden_ring'
                else None
            )
        )
        armor.append({'id': r[0], 'name': r[1], 'type': r[2] or 'set',
         'defense': {'phy': float(r[3] or 0), 'mag': float(r[4] or 0),
                     'fir': float(r[5] or 0), 'lit': float(r[6] or 0), 'hol': float(r[7] or 0)},
         'poise': float((current or {}).get('poise', r[8]) or 0),
         'weight': float((current or {}).get('weight', r[9]) or 0),
         'image_url': r[10] or ''})
    response = {'armor': armor}
    if game == 'err':
        response['regulation_version'] = _err_builder_regulation()['regulation_version']
    elif game == 'elden_ring':
        response['regulation_sha256'] = _vanilla_builder_regulation()[
            'regulation_sha256'
        ]
    return JsonResponse(response)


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
    table = _GAME_TABLES.get(game, 'sl_er_builds')
    uid   = request.web_user.id

    if request.method == 'GET':
        with get_db_session() as db:
            rows = db.execute(text(
                "SELECT id, name, total_level, playstyle_tag, is_public, "
                "upvotes, share_token, created_at, updated_at "
                f"FROM {table} WHERE user_id = :uid ORDER BY updated_at DESC LIMIT 50"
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

    name = sanitize_text(str(data.get('name', 'Untitled Build'))[:200])
    if not name:
        return JsonResponse({'error': 'Build name required'}, status=400)
    requested_build_id = safe_int(data.get('build_id'), None)

    if not safe_int(data.get("class_id"), None):
        return JsonResponse({"error": "A class must be selected before saving a build"}, status=400)
    now   = int(time.time())
    token = _sec.token_urlsafe(10)

    def _si(key, default=None, mn=None, mx=None):
        return safe_int(data.get(key, default), default, mn, mx)

    stats = {s: _si(s, 10, 1, 99)
             for s in ('vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane')}

    # Validate spells: must be list of ints, max 20 entries
    _VALID_TAGS = {'pve', 'pvp', 'boss_rush', 'challenge', 'beginner'}
    raw_spells = data.get('spells', [])
    if not isinstance(raw_spells, list):
        raw_spells = []
    spell_ids = [int(s) for s in raw_spells if isinstance(s, int) and s > 0][:20]

    tag_raw = str(data.get('playstyle_tag', 'pve'))
    validated_tag = tag_raw if tag_raw in _VALID_TAGS else 'pve'

    with get_db_session() as db:
        # A loaded build is identified by its stable ID, not its editable name.
        # Name matching remains only as backwards compatibility for older
        # clients that do not send build_id.
        if requested_build_id:
            existing = db.execute(text(
                f"SELECT id, share_token, name FROM {table} "
                "WHERE id=:bid AND user_id=:uid"
            ), {'bid': requested_build_id, 'uid': uid}).fetchone()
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
                f"SELECT id, share_token, name FROM {table} "
                "WHERE user_id=:uid AND name=:name"
            ), {'uid': uid, 'name': name}).fetchone()

        if existing:
            # Update existing build in place - same share_token preserved
            build_id = existing[0]
            existing_token = existing[1]
            old_name = existing[2]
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
            enk_data = _build_enkindling_save_data(data, game, db=db)
            db.execute(text(
                f"UPDATE {table} SET "
                "name=:name, description=:desc, class_id=:cls, "
                "vigor=:vigor, mind=:mind, endurance=:endurance, strength=:strength, "
                "dexterity=:dex, intelligence=:int, faith=:faith, arcane=:arc, "
                "total_level=:level, "
                "rh1_weapon_id=:rh1, rh1_aow_name=:rh1aow, rh1_affinity=:rh1aff, "
                "rh2_weapon_id=:rh2, rh2_aow_name=:rh2aow, rh2_affinity=:rh2aff, "
                "rh3_weapon_id=:rh3, rh3_aow_name=:rh3aow, rh3_affinity=:rh3aff, "
                "lh1_weapon_id=:lh1, lh1_aow_name=:lh1aow, lh1_affinity=:lh1aff, "
                "lh2_weapon_id=:lh2, lh2_aow_name=:lh2aow, lh2_affinity=:lh2aff, "
                "lh3_weapon_id=:lh3, lh3_aow_name=:lh3aow, lh3_affinity=:lh3aff, "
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
                'rh1': _si('rh1_weapon_id'), 'rh1aow': sanitize_text(str(data.get('rh1_aow_name') or '')[:200]) or None, 'rh1aff': sanitize_text(str(data.get('rh1_affinity') or '')[:50]) or None,
                'rh2': _si('rh2_weapon_id'), 'rh2aow': sanitize_text(str(data.get('rh2_aow_name') or '')[:200]) or None, 'rh2aff': sanitize_text(str(data.get('rh2_affinity') or '')[:50]) or None,
                'rh3': _si('rh3_weapon_id'), 'rh3aow': sanitize_text(str(data.get('rh3_aow_name') or '')[:200]) or None, 'rh3aff': sanitize_text(str(data.get('rh3_affinity') or '')[:50]) or None,
                'lh1': _si('lh1_weapon_id'), 'lh1aow': sanitize_text(str(data.get('lh1_aow_name') or '')[:200]) or None, 'lh1aff': sanitize_text(str(data.get('lh1_affinity') or '')[:50]) or None,
                'lh2': _si('lh2_weapon_id'), 'lh2aow': sanitize_text(str(data.get('lh2_aow_name') or '')[:200]) or None, 'lh2aff': sanitize_text(str(data.get('lh2_affinity') or '')[:50]) or None,
                'lh3': _si('lh3_weapon_id'), 'lh3aow': sanitize_text(str(data.get('lh3_aow_name') or '')[:200]) or None, 'lh3aff': sanitize_text(str(data.get('lh3_affinity') or '')[:50]) or None,
                'helm': _si('helm_id'), 'chest': _si('chest_id'), 'gaunt': _si('gauntlet_id'),
                'leg': _si('leg_id'),
                't1': _si('talisman_1_id'), 't2': _si('talisman_2_id'),
                't3': _si('talisman_3_id'), 't4': _si('talisman_4_id'),
                'spells': _json.dumps(spell_ids), 'tag': validated_tag,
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
                'item_sync': item_sync,
                'talisman_sync': item_sync,
            })

        # New build - cap at 50
        build_count = db.execute(text(
            f"SELECT COUNT(*) FROM {table} WHERE user_id = :uid"
        ), {'uid': uid}).scalar() or 0
        if build_count >= 50:
            return JsonResponse({'error': 'Build limit reached (50 max)'}, status=429)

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
            'rh1': _si('rh1_weapon_id'), 'rh1aow': _aow('rh1_aow_name'), 'rh1aff': _aow('rh1_affinity'),
            'rh2': _si('rh2_weapon_id'), 'rh2aow': _aow('rh2_aow_name'), 'rh2aff': _aow('rh2_affinity'),
            'rh3': _si('rh3_weapon_id'), 'rh3aow': _aow('rh3_aow_name'), 'rh3aff': _aow('rh3_affinity'),
            'lh1': _si('lh1_weapon_id'), 'lh1aow': _aow('lh1_aow_name'), 'lh1aff': _aow('lh1_affinity'),
            'lh2': _si('lh2_weapon_id'), 'lh2aow': _aow('lh2_aow_name'), 'lh2aff': _aow('lh2_affinity'),
            'lh3': _si('lh3_weapon_id'), 'lh3aow': _aow('lh3_aow_name'), 'lh3aff': _aow('lh3_affinity'),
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
            enk_data = _build_enkindling_save_data(data, game, db=db)
            db.execute(text(f"""
                INSERT INTO sl_err_builds
                    (user_id, name, description, class_id,
                     vigor, mind, endurance, strength, dexterity, intelligence, faith, arcane,
                     total_level,
                     rh1_weapon_id, rh1_aow_name, rh1_affinity,
                     rh2_weapon_id, rh2_aow_name, rh2_affinity,
                     rh3_weapon_id, rh3_aow_name, rh3_affinity,
                     lh1_weapon_id, lh1_aow_name, lh1_affinity,
                     lh2_weapon_id, lh2_aow_name, lh2_affinity,
                     lh3_weapon_id, lh3_aow_name, lh3_affinity,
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
                     :level,
                     :rh1, :rh1aow, :rh1aff, :rh2, :rh2aow, :rh2aff, :rh3, :rh3aow, :rh3aff,
                     :lh1, :lh1aow, :lh1aff, :lh2, :lh2aow, :lh2aff, :lh3, :lh3aow, :lh3aff,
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
                     total_level,
                     rh1_weapon_id, rh1_aow_name, rh1_affinity,
                     rh2_weapon_id, rh2_aow_name, rh2_affinity,
                     rh3_weapon_id, rh3_aow_name, rh3_affinity,
                     lh1_weapon_id, lh1_aow_name, lh1_affinity,
                     lh2_weapon_id, lh2_aow_name, lh2_affinity,
                     lh3_weapon_id, lh3_aow_name, lh3_affinity,
                     helm_id, chest_id, gauntlet_id, leg_id,
                     talisman_1_id, talisman_2_id, talisman_3_id, talisman_4_id,
                     spells, playstyle_tag, is_public, share_token,
                     spirit_ash_name, spirit_ash_upgrade, tear_1_name, tear_2_name, scadutree_level,
                     created_at, updated_at)
                VALUES
                    (:uid, :name, :desc, :cls,
                     :vigor, :mind, :endurance, :strength, :dex, :int, :faith, :arc,
                     :level,
                     :rh1, :rh1aow, :rh1aff, :rh2, :rh2aow, :rh2aff, :rh3, :rh3aow, :rh3aff,
                     :lh1, :lh1aow, :lh1aff, :lh2, :lh2aow, :lh2aff, :lh3, :lh3aow, :lh3aff,
                     :helm, :chest, :gaunt, :leg,
                     :t1, :t2, :t3, :t4,
                     :spells, :tag, :pub, :token,
                     :ash, :ash_upg, :tear1, :tear2, :scadu,
                     :now, :now)
            """), _common)

        build_id = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()
        db.commit()

    logger.info("sl_build_save uid=%s game=%s build_id=%s public=%s", uid, game, build_id, data.get('is_public', False))
    return JsonResponse({'ok': True, 'build_id': build_id, 'share_token': token})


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
            f"b.total_level, "
            f"b.rh1_weapon_id, b.rh1_aow_name, b.rh1_affinity, b.rh2_weapon_id, b.rh2_aow_name, b.rh2_affinity, b.rh3_weapon_id, b.rh3_aow_name, b.rh3_affinity, "
            f"b.lh1_weapon_id, b.lh1_aow_name, b.lh1_affinity, b.lh2_weapon_id, b.lh2_aow_name, b.lh2_affinity, b.lh3_weapon_id, b.lh3_aow_name, b.lh3_affinity, "
            f"b.helm_id, b.chest_id, b.gauntlet_id, b.leg_id, "
            f"b.talisman_1_id, b.talisman_2_id, b.talisman_3_id, b.talisman_4_id, "
            f"b.spells, b.playstyle_tag, b.is_public, b.upvotes, b.share_token, b.created_at, "
            f"u.username, u.avatar_url, "
            f"b.spirit_ash_name, b.spirit_ash_upgrade, b.tear_1_name, b.tear_2_name, b.scadutree_level, "
            f"{'b.curio_selections, b.rune_inventory' if table == 'sl_err_builds' else 'NULL as curio_selections, NULL as rune_inventory'}, "
            f"{'b.fortune_name, b.minor_fortune_name' if table == 'sl_err_builds' else 'NULL as fortune_name, NULL as minor_fortune_name'}, "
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

        return JsonResponse({
            'id': row['id'], 'name': row['name'], 'description': row['description'] or '',
            'author': row['username'], 'author_username': row['username'], 'author_avatar': row['avatar_url'] or '',
            'level': row['total_level'], 'tag': row['playstyle_tag'],
            'is_public': bool(row['is_public']), 'upvotes': row['upvotes'],
            'share_token': row['share_token'],
            'stats': {s: row[s] for s in ('vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane')},
            'class_id': row.get('class_id'),
            'weapons': {
                'rh1': _weapon_id_name(row.get('rh1_weapon_id')), 'rh1_aow': row.get('rh1_aow_name'), 'rh1_affinity': row.get('rh1_affinity'),
                'rh1_enkindle_affix': row.get('rh1_enkindle_affix'), 'rh1_enkindle_rarity': row.get('rh1_enkindle_rarity'),
                'rh2': _weapon_id_name(row.get('rh2_weapon_id')), 'rh2_aow': row.get('rh2_aow_name'), 'rh2_affinity': row.get('rh2_affinity'),
                'rh2_enkindle_affix': row.get('rh2_enkindle_affix'), 'rh2_enkindle_rarity': row.get('rh2_enkindle_rarity'),
                'rh3': _weapon_id_name(row.get('rh3_weapon_id')), 'rh3_aow': row.get('rh3_aow_name'), 'rh3_affinity': row.get('rh3_affinity'),
                'rh3_enkindle_affix': row.get('rh3_enkindle_affix'), 'rh3_enkindle_rarity': row.get('rh3_enkindle_rarity'),
                'lh1': _weapon_id_name(row.get('lh1_weapon_id')), 'lh1_aow': row.get('lh1_aow_name'), 'lh1_affinity': row.get('lh1_affinity'),
                'lh1_enkindle_affix': row.get('lh1_enkindle_affix'), 'lh1_enkindle_rarity': row.get('lh1_enkindle_rarity'),
                'lh2': _weapon_id_name(row.get('lh2_weapon_id')), 'lh2_aow': row.get('lh2_aow_name'), 'lh2_affinity': row.get('lh2_affinity'),
                'lh2_enkindle_affix': row.get('lh2_enkindle_affix'), 'lh2_enkindle_rarity': row.get('lh2_enkindle_rarity'),
                'lh3': _weapon_id_name(row.get('lh3_weapon_id')), 'lh3_aow': row.get('lh3_aow_name'), 'lh3_affinity': row.get('lh3_affinity'),
                'lh3_enkindle_affix': row.get('lh3_enkindle_affix'), 'lh3_enkindle_rarity': row.get('lh3_enkindle_rarity'),
            },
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


_SL_BUILD_TABLES = {
    'elden_ring': 'sl_er_builds',
    'err': 'sl_err_builds',
}


def _sl_build_game_and_table(request):
    game = request.GET.get('game', 'elden_ring')[:32]
    return game, _SL_BUILD_TABLES.get(game)


def _sl_public_build_row(db, share_token, game, table):
    if not table:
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
    GET /api/soulslike/builds/browse/?game=all&tag=pve&sort=popular&q=spellsword
    Public build browsing - no login required.
    """
    game  = request.GET.get('game', 'all')[:32]
    tag   = request.GET.get('tag', '')[:32]
    sort  = request.GET.get('sort', 'recent')[:16]
    q     = request.GET.get('q', '')[:100]
    limit = safe_int(request.GET.get('limit', 30), 30, 1, 100)
    _GAME_TABLES = _SL_BUILD_TABLES
    if game not in {'all', *list(_GAME_TABLES)}:
        game = 'all'
    selected_tables = (
        list(_GAME_TABLES.items())
        if game == 'all'
        else [(game, _GAME_TABLES[game])]
    )

    order_clause = {
        'popular': 'upvotes DESC, created_at DESC',
        'recent':  'created_at DESC',
        'level':   'total_level DESC',
    }.get(sort, 'created_at DESC')

    with get_db_session() as db:
        where = ['b.is_public = 1']
        params = {
            'lim': limit,
            'viewer_id': safe_int(request.session.get('web_user_id'), -1),
        }
        if tag:
            where.append('b.playstyle_tag = :tag')
            params['tag'] = tag
        if q:
            where.append('b.name LIKE :q')
            params['q'] = f'%{q}%'
        where_clause = ' AND '.join(where)

        selects = []
        for game_key, table in selected_tables:
            selects.append(
                f"SELECT b.id, b.name, b.description, b.total_level, b.playstyle_tag, "
                f"b.upvotes, b.share_token, b.created_at, b.class_id, "
                f"u.username, u.avatar_url, '{game_key}' AS game, "
                f"(SELECT COUNT(*) FROM sl_build_comments c "
                f" WHERE c.game='{game_key}' AND c.build_id=b.id) AS comment_count, "
                f"(SELECT COUNT(*) FROM sl_build_votes v "
                f" WHERE v.game='{game_key}' AND v.build_id=b.id AND v.vote=-1) AS downvotes, "
                f"(SELECT v.vote FROM sl_build_votes v "
                f" WHERE v.game='{game_key}' AND v.build_id=b.id AND v.user_id=:viewer_id LIMIT 1) AS viewer_vote "
                f"FROM {table} b JOIN web_users u ON u.id = b.user_id "
                f"WHERE {where_clause}"
            )
        union_query = ' UNION ALL '.join(selects)
        rows = db.execute(text(
            f"SELECT * FROM ({union_query}) public_builds "
            f"ORDER BY {order_clause} LIMIT :lim"
        ), params).fetchall()

        class_rows = db.execute(text(
            "SELECT id, name, game FROM sl_classes "
            "WHERE game IN ('elden_ring', 'err')"
        )).fetchall()
        class_names = {(r[2], r[0]): r[1] for r in class_rows}

    return JsonResponse({'builds': [
        {
            'id': r[0], 'name': r[1], 'description': r[2] or '',
            'level': r[3], 'tag': r[4], 'upvotes': r[5],
            'share_token': r[6], 'created_at': r[7],
            'class_name': class_names.get((r[11], r[8]), ''),
            'author': r[9], 'author_avatar': r[10] or '',
            'game': r[11],
            'game_label': 'ERR' if r[11] == 'err' else 'Elden Ring',
            'comment_count': int(r[12] or 0),
            'downvotes': int(r[13] or 0),
            'viewer_vote': int(r[14]) if r[14] in (-1, 1) else None,
        }
        for r in rows
    ]})


@require_http_methods(['GET'])
def api_sl_build_detail(request, share_token):
    """GET /api/soulslike/builds/<share_token>/ - full build detail for viewing/forking."""
    game  = request.GET.get('game', 'elden_ring')[:32]
    _GAME_TABLES = {'elden_ring': 'sl_er_builds', 'err': 'sl_err_builds'}
    table = _GAME_TABLES.get(game, 'sl_er_builds')

    with get_db_session() as db:
        row = db.execute(text(
            f"SELECT b.id, b.name, b.description, b.class_id, "
            f"b.vigor, b.mind, b.endurance, b.strength, b.dexterity, b.intelligence, b.faith, b.arcane, "
            f"b.total_level, "
            f"b.rh1_weapon_id, b.rh1_aow_name, b.rh1_affinity, b.rh2_weapon_id, b.rh2_aow_name, b.rh2_affinity, b.rh3_weapon_id, b.rh3_aow_name, b.rh3_affinity, "
            f"b.lh1_weapon_id, b.lh1_aow_name, b.lh1_affinity, b.lh2_weapon_id, b.lh2_aow_name, b.lh2_affinity, b.lh3_weapon_id, b.lh3_aow_name, b.lh3_affinity, "
            f"b.helm_id, b.chest_id, b.gauntlet_id, b.leg_id, "
            f"b.talisman_1_id, b.talisman_2_id, b.talisman_3_id, b.talisman_4_id, "
            f"b.spells, b.playstyle_tag, b.is_public, b.upvotes, b.share_token, b.created_at, "
            f"u.username, u.avatar_url, "
            f"b.spirit_ash_name, b.spirit_ash_upgrade, b.tear_1_name, b.tear_2_name, b.scadutree_level, "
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

    return JsonResponse({
        'id': row['id'], 'name': row['name'], 'description': row['description'] or '',
        'author': row['username'], 'author_username': row['username'], 'author_avatar': row['avatar_url'] or '',
        'level': row['total_level'], 'tag': row['playstyle_tag'],
        'is_public': bool(row['is_public']), 'upvotes': row['upvotes'],
        'share_token': row['share_token'],
        'stats': {s: row[s] for s in ('vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane')},
        'class_id': row.get('class_id'),
        'weapons': {
            'rh1': _weapon_id_name(row.get('rh1_weapon_id')), 'rh1_aow': row.get('rh1_aow_name'), 'rh1_affinity': row.get('rh1_affinity'),
            'rh1_enkindle_affix': row.get('rh1_enkindle_affix'), 'rh1_enkindle_rarity': row.get('rh1_enkindle_rarity'),
            'rh2': _weapon_id_name(row.get('rh2_weapon_id')), 'rh2_aow': row.get('rh2_aow_name'), 'rh2_affinity': row.get('rh2_affinity'),
            'rh2_enkindle_affix': row.get('rh2_enkindle_affix'), 'rh2_enkindle_rarity': row.get('rh2_enkindle_rarity'),
            'rh3': _weapon_id_name(row.get('rh3_weapon_id')), 'rh3_aow': row.get('rh3_aow_name'), 'rh3_affinity': row.get('rh3_affinity'),
            'rh3_enkindle_affix': row.get('rh3_enkindle_affix'), 'rh3_enkindle_rarity': row.get('rh3_enkindle_rarity'),
            'lh1': _weapon_id_name(row.get('lh1_weapon_id')), 'lh1_aow': row.get('lh1_aow_name'), 'lh1_affinity': row.get('lh1_affinity'),
            'lh1_enkindle_affix': row.get('lh1_enkindle_affix'), 'lh1_enkindle_rarity': row.get('lh1_enkindle_rarity'),
            'lh2': _weapon_id_name(row.get('lh2_weapon_id')), 'lh2_aow': row.get('lh2_aow_name'), 'lh2_affinity': row.get('lh2_affinity'),
            'lh2_enkindle_affix': row.get('lh2_enkindle_affix'), 'lh2_enkindle_rarity': row.get('lh2_enkindle_rarity'),
            'lh3': _weapon_id_name(row.get('lh3_weapon_id')), 'lh3_aow': row.get('lh3_aow_name'), 'lh3_affinity': row.get('lh3_affinity'),
            'lh3_enkindle_affix': row.get('lh3_enkindle_affix'), 'lh3_enkindle_rarity': row.get('lh3_enkindle_rarity'),
        },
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
    })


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
    with get_db_session() as db:
        db.execute(text(
            "UPDATE web_users SET listener_api_key=:key WHERE id=:uid"
        ), {'key': key, 'uid': uid})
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
        ), {'key': key}).fetchone()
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
    to http://localhost:9457/callback?code=xxx
    If not logged in: show login form, then redirect after login.
    """
    import secrets as _sec
    state = request.GET.get('state', '')[:64]

    if not request.session.get('web_user_id'):
        # Not logged in - redirect to login with next= pointing back here
        from urllib.parse import urlencode
        params = urlencode({'next': f'/listener/auth/?state={state}'})
        return redirect(f'/login/?{params}')

    uid = request.session['web_user_id']
    now = int(time.time())
    code = _sec.token_urlsafe(32)

    with get_db_session() as db:
        # Ensure user has a listener_api_key, generate if missing
        row = db.execute(text(
            "SELECT listener_api_key FROM web_users WHERE id=:uid"
        ), {'uid': uid}).fetchone()
        if not row[0]:
            api_key = 'ql_' + _sec.token_urlsafe(32)
            db.execute(text(
                "UPDATE web_users SET listener_api_key=:key WHERE id=:uid"
            ), {'key': api_key, 'uid': uid})
        # Store the short-lived auth code (60s expiry)
        db.execute(text(
            "UPDATE web_users SET listener_auth_code=:code, listener_auth_code_exp=:exp WHERE id=:uid"
        ), {'code': code, 'exp': now + 60, 'uid': uid})
        db.commit()

    # Redirect to local Listener callback server - echo state back for CSRF validation
    state_param = f'&state={state}' if state else ''
    return redirect(f'http://localhost:9457/callback?code={code}{state_param}')


@require_http_methods(['GET'])
def api_listener_auth_exchange(request):
    """
    GET /api/listener/auth/exchange/?code=xxx
    Exchanges the one-time code for the user's listener_api_key.
    Code expires after 60 seconds and is single-use.
    """
    import secrets as _sec
    code = request.GET.get('code', '')[:64]
    if not code:
        return JsonResponse({'error': 'code required'}, status=400)

    now = int(time.time())
    with get_db_session() as db:
        row = db.execute(text(
            "SELECT id, username, listener_api_key, listener_auth_code_exp "
            "FROM web_users WHERE listener_auth_code=:code"
        ), {'code': code}).fetchone()

        if not row:
            return JsonResponse({'error': 'Invalid or already used code'}, status=401)

        uid, username, api_key, exp = row

        if exp and now > exp:
            return JsonResponse({'error': 'Code expired - please try again'}, status=401)

        # Invalidate the code immediately (single-use)
        db.execute(text(
            "UPDATE web_users SET listener_auth_code=NULL, listener_auth_code_exp=NULL WHERE id=:uid"
        ), {'uid': uid})

        # Generate api_key if somehow missing
        if not api_key:
            api_key = 'ql_' + _sec.token_urlsafe(32)
            db.execute(text(
                "UPDATE web_users SET listener_api_key=:key WHERE id=:uid"
            ), {'key': api_key, 'uid': uid})

        db.commit()

    return JsonResponse({
        'ok': True,
        'username': username,
        'api_key': api_key,
    })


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
        ), {'key': key}).fetchone()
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
            "id, name, total_level, playstyle_tag, is_public, share_token, "
            "rh1_weapon_id, rh1_aow_name, rh1_affinity, rh2_weapon_id, rh2_aow_name, rh2_affinity, "
            "rh3_weapon_id, rh3_aow_name, rh3_affinity, lh1_weapon_id, lh1_aow_name, lh1_affinity, "
            "lh2_weapon_id, lh2_aow_name, lh2_affinity, lh3_weapon_id, lh3_aow_name, lh3_affinity, "
            "helm_id, chest_id, gauntlet_id, leg_id, "
            "talisman_1_id, talisman_2_id, talisman_3_id, talisman_4_id, "
            "spells, vigor, mind, endurance, strength, dexterity, "
            "intelligence, faith, arcane, class_id, updated_at, "
            "spirit_ash_name, spirit_ash_upgrade, tear_1_name, tear_2_name, scadutree_level"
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
        ), {'uid': uid}).fetchall()

        err_builds = db.execute(text(
            f"SELECT {_BUILD_COLS}, fortune_name, minor_fortune_name, "
            f"curio_selections, rune_inventory, {_PROFILE_ENKINDLE_COLS} "
            "FROM sl_err_builds WHERE user_id=:uid ORDER BY updated_at DESC LIMIT 50"
        ), {'uid': uid}).fetchall()

        def _build_row(r, game):
            import json as _j
            # Columns: id,name,level,tag,is_public,share_token,
            #   rh1_id,rh1_aow,rh1_aff, rh2_id,rh2_aow,rh2_aff, rh3_id,rh3_aow,rh3_aff,
            #   lh1_id,lh1_aow,lh1_aff, lh2_id,lh2_aow,lh2_aff, lh3_id,lh3_aow,lh3_aff,
            #   helm,chest,gauntlet,leg, t1,t2,t3,t4, spells,
            #   vigor,mind,end,str,dex,int,fai,arc, class_id, updated_at,
            #   ash_name,ash_upg,tear1,tear2,scadu [,curio,runes]
            return {
                'id': r[0], 'name': r[1], 'level': r[2], 'tag': r[3],
                'is_public': bool(r[4]), 'share_token': r[5],
                'game': game,
                'weapons': {
                    'rh1': r[6],  'rh1_aow': r[7],  'rh1_affinity': r[8],
                    'rh2': r[9],  'rh2_aow': r[10], 'rh2_affinity': r[11],
                    'rh3': r[12], 'rh3_aow': r[13], 'rh3_affinity': r[14],
                    'lh1': r[15], 'lh1_aow': r[16], 'lh1_affinity': r[17],
                    'lh2': r[18], 'lh2_aow': r[19], 'lh2_affinity': r[20],
                    'lh3': r[21], 'lh3_aow': r[22], 'lh3_affinity': r[23],
                    'rh1_enkindle_affix': r[52], 'rh1_enkindle_rarity': r[53],
                    'rh2_enkindle_affix': r[54], 'rh2_enkindle_rarity': r[55],
                    'rh3_enkindle_affix': r[56], 'rh3_enkindle_rarity': r[57],
                    'lh1_enkindle_affix': r[58], 'lh1_enkindle_rarity': r[59],
                    'lh2_enkindle_affix': r[60], 'lh2_enkindle_rarity': r[61],
                    'lh3_enkindle_affix': r[62], 'lh3_enkindle_rarity': r[63],
                },
                'armor': {
                    'helm': r[24], 'chest': r[25],
                    'gauntlet': r[26], 'leg': r[27],
                },
                'talismans': [r[28], r[29], r[30], r[31]],
                'spell_ids': _j.loads(r[32] or '[]'),
                'stats': {
                    'vigor': r[33], 'mind': r[34], 'endurance': r[35],
                    'strength': r[36], 'dexterity': r[37],
                    'intelligence': r[38], 'faith': r[39], 'arcane': r[40],
                },
                'spirit_ash_name':    r[43],
                'spirit_ash_upgrade': r[44] or 0,
                'tear_1_name':        r[45],
                'tear_2_name':        r[46],
                'scadutree_level':    r[47] or 0,
                'fortune_name':       r[48] or '',
                'minor_fortune_name': r[49] or '',
                'curio_selections':   _safe_json_loads(r[50] if len(r) > 50 else None, {}),
                'rune_inventory':     _safe_json_loads(r[51] if len(r) > 51 else None, []),
                'class_id': r[41],
                'updated_at': r[42],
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
    table = _GAME_TABLES.get(game, 'sl_er_builds')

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

    name = sanitize_text(str(data.get('name', 'Untitled Build'))[:200])
    if not name:
        return JsonResponse({'error': 'Build name required'}, status=400)
    if not safe_int(data.get("class_id"), None):
        return JsonResponse({"error": "A class must be selected before saving a build"}, status=400)

    now   = int(time.time())
    token = _sec.token_urlsafe(10)

    def _si(key, default=None, mn=None, mx=None):
        return safe_int(data.get(key, default), default, mn, mx)

    stats = {s: _si(s, 10, 1, 99)
             for s in ('vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane')}

    _VALID_TAGS = {'pve','pvp','boss_rush','challenge','beginner'}
    raw_spells = data.get('spells', [])
    if not isinstance(raw_spells, list): raw_spells = []
    spell_ids = [int(s) for s in raw_spells if isinstance(s, int) and s > 0][:20]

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
        existing = db.execute(text(
            f"SELECT id, share_token FROM {table} WHERE user_id=:uid AND name=:name"
        ), {'uid': uid, 'name': name}).fetchone()

        if existing:
            build_id = existing[0]
            err_set_d = (
                "curio_selections=:curio, rune_inventory=:runes, "
                "fortune_name=:fortune, minor_fortune_name=:mfortune, "
            ) if game == 'err' else ""
            enk_data = _build_enkindling_save_data(data, game, db=db)
            db.execute(text(
                f"UPDATE {table} SET "
                "description=:desc, class_id=:cls, "
                "vigor=:vigor, mind=:mind, endurance=:endurance, strength=:strength, "
                "dexterity=:dex, intelligence=:int, faith=:faith, arcane=:arc, "
                "total_level=:level, "
                "rh1_weapon_id=:rh1, rh1_aow_name=:rh1aow, rh1_affinity=:rh1aff, "
                "rh2_weapon_id=:rh2, rh2_aow_name=:rh2aow, rh2_affinity=:rh2aff, "
                "rh3_weapon_id=:rh3, rh3_aow_name=:rh3aow, rh3_affinity=:rh3aff, "
                "lh1_weapon_id=:lh1, lh1_aow_name=:lh1aow, lh1_affinity=:lh1aff, "
                "lh2_weapon_id=:lh2, lh2_aow_name=:lh2aow, lh2_affinity=:lh2aff, "
                "lh3_weapon_id=:lh3, lh3_aow_name=:lh3aow, lh3_affinity=:lh3aff, "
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
                'desc': sanitize_text(str(data.get('description',''))[:1000]),
                'cls': _si('class_id'),
                'vigor': stats['vigor'], 'mind': stats['mind'], 'endurance': stats['endurance'],
                'strength': stats['strength'], 'dex': stats['dexterity'],
                'int': stats['intelligence'], 'faith': stats['faith'], 'arc': stats['arcane'],
                'level': _si('total_level', 1, 1, 200 if game == 'err' else 713),
                'rh1': _si('rh1_weapon_id'), 'rh1aow': _aow('rh1_aow_name'), 'rh1aff': _aow('rh1_affinity'),
                'rh2': _si('rh2_weapon_id'), 'rh2aow': _aow('rh2_aow_name'), 'rh2aff': _aow('rh2_affinity'),
                'rh3': _si('rh3_weapon_id'), 'rh3aow': _aow('rh3_aow_name'), 'rh3aff': _aow('rh3_affinity'),
                'lh1': _si('lh1_weapon_id'), 'lh1aow': _aow('lh1_aow_name'), 'lh1aff': _aow('lh1_affinity'),
                'lh2': _si('lh2_weapon_id'), 'lh2aow': _aow('lh2_aow_name'), 'lh2aff': _aow('lh2_affinity'),
                'lh3': _si('lh3_weapon_id'), 'lh3aow': _aow('lh3_aow_name'), 'lh3aff': _aow('lh3_affinity'),
                'helm': _si('helm_id'), 'chest': _si('chest_id'),
                'gaunt': _si('gauntlet_id'), 'leg': _si('leg_id'),
                't1': _si('talisman_1_id'), 't2': _si('talisman_2_id'),
                't3': _si('talisman_3_id'), 't4': _si('talisman_4_id'),
                'spells': _json.dumps(spell_ids), 'tag': validated_tag,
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
            db.commit()
            return JsonResponse({
                'ok': True,
                'build_id': build_id,
                'share_token': existing[1],
                'updated': True,
                'item_sync': item_sync,
                'talisman_sync': item_sync,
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
            'rh1': _si('rh1_weapon_id'), 'rh1aow': _aow('rh1_aow_name'), 'rh1aff': _aow('rh1_affinity'),
            'rh2': _si('rh2_weapon_id'), 'rh2aow': _aow('rh2_aow_name'), 'rh2aff': _aow('rh2_affinity'),
            'rh3': _si('rh3_weapon_id'), 'rh3aow': _aow('rh3_aow_name'), 'rh3aff': _aow('rh3_affinity'),
            'lh1': _si('lh1_weapon_id'), 'lh1aow': _aow('lh1_aow_name'), 'lh1aff': _aow('lh1_affinity'),
            'lh2': _si('lh2_weapon_id'), 'lh2aow': _aow('lh2_aow_name'), 'lh2aff': _aow('lh2_affinity'),
            'lh3': _si('lh3_weapon_id'), 'lh3aow': _aow('lh3_aow_name'), 'lh3aff': _aow('lh3_affinity'),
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
                     total_level,
                     rh1_weapon_id, rh1_aow_name, rh1_affinity,
                     rh2_weapon_id, rh2_aow_name, rh2_affinity,
                     rh3_weapon_id, rh3_aow_name, rh3_affinity,
                     lh1_weapon_id, lh1_aow_name, lh1_affinity,
                     lh2_weapon_id, lh2_aow_name, lh2_affinity,
                     lh3_weapon_id, lh3_aow_name, lh3_affinity,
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
                     :level,
                     :rh1, :rh1aow, :rh1aff, :rh2, :rh2aow, :rh2aff, :rh3, :rh3aow, :rh3aff,
                     :lh1, :lh1aow, :lh1aff, :lh2, :lh2aow, :lh2aff, :lh3, :lh3aow, :lh3aff,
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
                     total_level,
                     rh1_weapon_id, rh1_aow_name, rh1_affinity,
                     rh2_weapon_id, rh2_aow_name, rh2_affinity,
                     rh3_weapon_id, rh3_aow_name, rh3_affinity,
                     lh1_weapon_id, lh1_aow_name, lh1_affinity,
                     lh2_weapon_id, lh2_aow_name, lh2_affinity,
                     lh3_weapon_id, lh3_aow_name, lh3_affinity,
                     helm_id, chest_id, gauntlet_id, leg_id,
                     talisman_1_id, talisman_2_id, talisman_3_id, talisman_4_id,
                     spells, playstyle_tag, is_public, share_token,
                     spirit_ash_name, spirit_ash_upgrade, tear_1_name, tear_2_name, scadutree_level,
                     created_at, updated_at)
                VALUES
                    (:uid, :name, :desc, :cls,
                     :vigor, :mind, :endurance, :strength, :dex, :int, :faith, :arc,
                     :level,
                     :rh1, :rh1aow, :rh1aff, :rh2, :rh2aow, :rh2aff, :rh3, :rh3aow, :rh3aff,
                     :lh1, :lh1aow, :lh1aff, :lh2, :lh2aow, :lh2aff, :lh3, :lh3aow, :lh3aff,
                     :helm, :chest, :gaunt, :leg,
                     :t1, :t2, :t3, :t4,
                     :spells, :tag, :pub, :token,
                     :ash, :ash_upg, :tear1, :tear2, :scadu,
                     :now, :now)
            """), _common_params)
        build_id = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()
        db.commit()

    return JsonResponse({'ok': True, 'build_id': build_id, 'share_token': token, 'updated': False})
