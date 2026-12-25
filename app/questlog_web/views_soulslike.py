"""QuestLog Soulslike collection sessions, death tracking, and overlays."""
import json
import time
import secrets
import logging
import queue as _queue
import re
import html
import hashlib
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

from django.http import Http404, JsonResponse, HttpResponse, StreamingHttpResponse
from django.middleware.csrf import CsrfViewMiddleware
from django.shortcuts import render, get_object_or_404, redirect
from django.urls import reverse
from django.views.decorators.http import require_http_methods
from django.views.decorators.csrf import csrf_exempt, csrf_protect
from django.views.decorators.cache import never_cache

from app.public_errors import public_validation_message
from app.db import get_db_session
from app.trusted_client_ip import trusted_client_ip
from sqlalchemy import bindparam, text
from sqlalchemy.exc import SQLAlchemyError

from django_ratelimit.decorators import ratelimit
from .helpers import (
    add_web_user_context,
    build_admin_audit_log,
    api_login_required,
    web_login_required,
    web_admin_required,
    safe_int,
    sanitize_text,
)
from .listener_credentials import hash_listener_secret
from .soulslike_read_access import (
    PUBLIC_REFERENCE, overlay_boss_list, overlay_reference, replace_overlay_credential, resolve_journey_read,
)
from app.alfador_tracker.gameplay_bridge import legacy_write_conflict as _native_tracker_conflict
from app.alfador_tracker.gameplay_bridge import native_clocks
from .soulslike_boss_catalog import (
    boss_is_superseded,
    boss_was_defeated,
    canonical_boss_key,
    find_supplemental_boss,
    supplemental_bosses,
)
from .soulslike_intelligence import (
    SCHEMA_VERSION as INTELLIGENCE_SCHEMA_VERSION,
    comparable_owned_runs,
    compare_owned_runs,
    load_owned_boss_wall_analysis,
    owned_run_trends,
)
from .soulslike_run_snapshots import (
    RUN_SEGMENT_TABLE,
    RUN_SNAPSHOT_TABLE,
    capture_run_build_snapshot,
    close_active_run_build_segment,
)
from .soulslike_play_sessions import (
    DEBRIEF_SCHEMA_VERSION,
    SCHEMA_VERSION as PLAY_SESSION_SCHEMA_VERSION,
    close_play_session,
    compare_owned_play_sessions,
    delete_owned_play_session,
    latest_owned_play_session_debrief,
    load_owned_play_sessions,
    open_play_session,
)
from .soulslike_games import get_soulslike_community_games
from app.journeys.state import (
    JourneyStateUnavailable,
    SOURCE_SOULSLIKE,
    delete_owned_journey_state,
    load_journey_state,
    mutate_owned_soulslike_plan,
    save_owned_soulslike_state,
    validate_state_payload,
)

logger = logging.getLogger(__name__)
SL_USER_PREFERENCES_TABLE = 'sl_user_preferences'
SOULSLIKE_SERVICE_WORKER_PATH = (
    Path(__file__).resolve().parent
    / 'static'
    / 'questlog_web'
    / 'sw-soulslike.js'
)
ENCOUNTER_OVERLAY_THEME_VERSION = '2026.10.04.1'
ENCOUNTER_OVERLAY_CSS_RELATIVE_URL = (
    '/static/questlog_web/overlays/encounter-v1.css?v=20261004-1'
)
ENCOUNTER_OVERLAY_CSS_PATH = (
    Path(__file__).resolve().parent
    / 'static'
    / 'questlog_web'
    / 'overlays'
    / 'encounter-v1.css'
)

# Rage tier constants (matching EldenTracker)
RAGE_TIER_ENEMY       = 'enemy'
RAGE_TIER_GREAT_ENEMY = 'great_enemy'
RAGE_TIER_LEGEND      = 'legend'
RAGE_TIER_DEMIGOD     = 'demigod'
RAGE_TIER_GOD         = 'god'

# Reconnects inside this window belong to the same sitting. A longer gap is a
# new play session even when a crash prevented the client from sending the
# normal ``game_running: false`` heartbeat.
LISTENER_SESSION_GRACE_SEC = 300
LISTENER_CONNECTED_SEC = 10


def _listener_session_boundary_expired(
    *, now, was_game_running, last_ping, game_stopped_at,
):
    """Return True once a clean stop or crashed heartbeat exceeds grace."""
    if game_stopped_at:
        return (
            int(now) - int(game_stopped_at)
        ) > LISTENER_SESSION_GRACE_SEC
    # An app/game crash leaves listener_game_running=1 and never records a
    # game_stopped_at value. The last successful heartbeat is the only durable
    # boundary available in that recovery path.
    if was_game_running and last_ping:
        return (int(now) - int(last_ping)) > LISTENER_SESSION_GRACE_SEC
    return False


def _listener_reconnect_starts_new_session(
    *, now, game_running, was_game_running, last_ping, game_stopped_at,
):
    """Return True when a running heartbeat crosses a sitting boundary."""
    return bool(game_running) and _listener_session_boundary_expired(
        now=now,
        was_game_running=was_game_running,
        last_ping=last_ping,
        game_stopped_at=game_stopped_at,
    )


def _credible_life_duration(
    *, now, life_start, source, timing_mode, session_start,
    listener_game_running, listener_session_sec, app_session_sec,
    app_streak_sec,
):
    """Measure one life only inside the active sitting's known time window."""
    raw_duration = max(0, int(now) - int(life_start)) if life_start else 0
    if source == 'listener':
        if not listener_game_running:
            return 0
        session_elapsed = max(
            0, int(listener_session_sec or 0), int(app_session_sec or 0),
        )
        if session_elapsed <= 0:
            return 0
        # Despite the legacy column name, app_streak_sec is maintained by
        # QuestLog. Never fall back to wall-clock timestamps for listener play.
        canonical_streak = max(0, int(app_streak_sec or 0))
        return min(canonical_streak, session_elapsed)
    if timing_mode == 'manual' and session_start:
        manual_elapsed = max(0, int(now) - int(session_start))
        return min(raw_duration, manual_elapsed)
    return 0

RAGE_DECAY = {
    RAGE_TIER_ENEMY:       25,
    RAGE_TIER_GREAT_ENEMY: 50,
    RAGE_TIER_LEGEND:      100,
    RAGE_TIER_DEMIGOD:     125,
    RAGE_TIER_GOD:         100,  # Full reset handled separately
}

RAGE_RECOVERY_UNITS = {
    RAGE_TIER_ENEMY:       1,
    RAGE_TIER_GREAT_ENEMY: 2,
    RAGE_TIER_LEGEND:      4,
    RAGE_TIER_DEMIGOD:     5,
    RAGE_TIER_GOD:         None,  # God-tier bosses clear all Fury debt.
}

# Matches the run death ceiling and remains exactly representable by JavaScript.
# The database column must be BIGINT UNSIGNED; run
# ``manage.py upgrade_soulslike_hollow_counters`` before deploying this code.
HOLLOW_STREAK_DB_MAX = 999_999_999_999

# EldenTracker 1.0.2c can repeat a held F9 roughly once per second. This matches
# the detector's existing cooldown and is still comfortably shorter than a real
# death/respawn/death cycle.
DEATH_DEDUPE_WINDOW_SEC = 8

# ── Hardcore mode point values ────────────────────────────────────────────────
HC_POINTS = {
    RAGE_TIER_ENEMY:       10,   # mini-boss / field boss
    RAGE_TIER_GREAT_ENEMY: 25,   # great enemy
    RAGE_TIER_LEGEND:      50,   # legend
    RAGE_TIER_DEMIGOD:     100,  # demigod
    RAGE_TIER_GOD:         250,  # god / final boss
}
HC_ITEM_POINTS        = 5    # per item collected
HC_COMPLETION_MULT    = 2.0  # score multiplier for deathless full clear

def _rage_name(pct):
    if pct >= 100: return 'HOLLOW'
    if pct >= 75:  return 'Cursed'
    if pct >= 50:  return 'Frenzied'
    if pct >= 25:  return 'Staggered'
    return "Maiden's Grace"


def _fury_units(rage_pct, hollow_streak):
    """Represent Fury plus excess HOLLOW deaths as 25-point debt units."""
    rage_units = max(0, min(4, (int(rage_pct or 0) + 24) // 25))
    return rage_units + max(0, int(hollow_streak or 0))


def _fury_from_units(units):
    units = max(0, min(HOLLOW_STREAK_DB_MAX + 4, int(units or 0)))
    return min(100, units * 25), max(0, units - 4)


def _fury_after_death(rage_pct, hollow_streak):
    return _fury_from_units(_fury_units(rage_pct, hollow_streak) + 1)


def _fury_after_recovery(rage_pct, hollow_streak, recovery_units=1, reset=False):
    """Apply a kill/undo to Fury debt, consuming HOLLOW stacks before Fury."""
    if reset:
        return 0, 0
    return _fury_from_units(
        _fury_units(rage_pct, hollow_streak) - max(0, int(recovery_units or 0))
    )


def _normalize_rage_tier(tier):
    """Return one canonical boss tier for registry and app variants."""
    normalized = str(tier or '').strip().lower().replace('-', '_').replace(' ', '_')
    aliases = {
        'greatenemy': RAGE_TIER_GREAT_ENEMY,
        'legendary': RAGE_TIER_LEGEND,
        'demi_god': RAGE_TIER_DEMIGOD,
    }
    normalized = aliases.get(normalized, normalized)
    return normalized if normalized in RAGE_RECOVERY_UNITS else RAGE_TIER_ENEMY


def _boss_fury_recovery(rage_pct, hollow_streak, tier):
    """Apply the deterministic Fury recovery for one newly defeated boss."""
    normalized_tier = _normalize_rage_tier(tier)
    recovery_units = RAGE_RECOVERY_UNITS[normalized_tier]
    before_units = _fury_units(rage_pct, hollow_streak)
    new_rage, new_hollow_streak = _fury_after_recovery(
        rage_pct,
        hollow_streak,
        recovery_units=recovery_units or 0,
        reset=normalized_tier == RAGE_TIER_GOD,
    )
    after_units = _fury_units(new_rage, new_hollow_streak)
    return {
        'tier': normalized_tier,
        'recovery_units': before_units - after_units,
        'rage_pct': new_rage,
        'hollow_streak': new_hollow_streak,
    }


def _rage_from_event_history(death_times, boss_events):
    """Rebuild Fury from real death and defeated-boss timestamps."""
    events = [(int(ts or 0), 0, 'death', None) for ts in death_times]
    events.extend(
        (int(defeated_at or 0), 1, 'boss', tier)
        for defeated_at, tier in boss_events
    )
    events.sort()

    rage = 0
    hollow_streak = 0
    hollow_entered = None
    time_in_hollow = 0
    hollow_boss_kills = 0
    for timestamp, _, kind, tier in events:
        was_hollow = rage >= 100
        if kind == 'death':
            rage, hollow_streak = _fury_after_death(rage, hollow_streak)
            if rage >= 100 and not was_hollow:
                hollow_entered = timestamp
            continue

        if was_hollow:
            hollow_boss_kills += 1
        recovered = _boss_fury_recovery(rage, hollow_streak, tier)
        rage = recovered['rage_pct']
        hollow_streak = recovered['hollow_streak']
        if was_hollow and rage < 100:
            if hollow_entered is not None:
                time_in_hollow += max(0, timestamp - hollow_entered)
            hollow_entered = None

    return {
        'rage_pct': rage,
        'rage_name': _rage_name(rage),
        'hollow_streak': hollow_streak,
        'hollow_entered_at': hollow_entered,
        'time_in_hollow_sec': time_in_hollow,
        'hollow_boss_kills': hollow_boss_kills,
    }

def _fmt_time(seconds):
    seconds = int(seconds or 0)
    h = seconds // 3600
    m = (seconds % 3600) // 60
    s = seconds % 60
    return f'{h:02d}:{m:02d}:{s:02d}'


def _deaths_per_hour(deaths, played_seconds):
    """Return the live rate for any positive amount of actual played time."""
    seconds = max(0, int(played_seconds or 0))
    if seconds == 0:
        return None
    return round((max(0, int(deaths or 0)) * 3600) / seconds, 1)


def _authoritative_death_breakdown(
    db, session_id, total_deaths, boss_name='', boss_key=''
):
    """
    Return mutually exclusive run-wide death buckets.

    session_deaths is deliberately not part of this calculation: it is a time
    window contained within total_deaths, not a third death category.
    """
    boss_deaths = int(db.execute(text("""
        SELECT COUNT(*) FROM sl_death_events
        WHERE session_id=:sid AND boss_name IS NOT NULL
    """), {'sid': session_id}).scalar() or 0)
    non_boss_deaths = max(0, int(total_deaths or 0) - boss_deaths)

    current_boss_deaths = 0
    if boss_key:
        current_boss_deaths = int(db.execute(text("""
            SELECT COUNT(*) FROM sl_death_events
            WHERE session_id=:sid AND boss_key=:boss_key
        """), {
            'sid': session_id,
            'boss_key': boss_key,
        }).scalar() or 0)
    elif boss_name:
        # A display name is only a safe identity when it maps to one encounter
        # in this run. Several Elden Ring bosses share a name across locations.
        matching_keys = db.execute(text("""
            SELECT boss_key FROM sl_session_bosses
            WHERE session_id=:sid AND boss_name=:boss_name
        """), {
            'sid': session_id,
            'boss_name': boss_name,
        }).fetchall()
        if len(matching_keys) == 1:
            current_boss_deaths = int(db.execute(text("""
                SELECT COUNT(*) FROM sl_death_events
                WHERE session_id=:sid AND boss_name=:boss_name
            """), {
                'sid': session_id,
                'boss_name': boss_name,
            }).scalar() or 0)

    return {
        'boss_deaths_total': boss_deaths,
        'non_boss_deaths_total': non_boss_deaths,
        'current_boss_deaths': current_boss_deaths,
        'death_breakdown_total': boss_deaths + non_boss_deaths,
        'death_breakdown_valid': (
            boss_deaths + non_boss_deaths == int(total_deaths or 0)
        ),
    }


def _merge_linked_err_fortunes(db, items, build_id, user_id, game_mode):
    """Ensure a linked ERR build's main and minor Fortunes are collectibles."""
    merged = (
        [dict(item) for item in items if isinstance(item, dict)]
        if isinstance(items, list) else []
    )
    if not build_id or game_mode != 'err':
        return merged

    row = db.execute(text(
        "SELECT fortune_name, minor_fortune_name FROM sl_err_builds "
        "WHERE id=:bid AND user_id=:uid"
    ), {'bid': build_id, 'uid': user_id}).fetchone()
    if not row:
        return merged

    # ERR does not allow the same Fortune to occupy both the main and minor
    # slots. Older/imported builds could nevertheless contain that invalid
    # pairing, which produced two identically named checklist rows that the
    # name-based save scanner could not distinguish.
    main_fortune_name = next((
        sanitize_text(str(item.get('item_name') or '')[:200])
        for item in merged
        if str(item.get('item_type') or '').casefold() == 'fortune'
        and item.get('item_name')
    ), sanitize_text(str(row[0] or '')[:200]))
    main_fortune_key = main_fortune_name.casefold()
    if main_fortune_key:
        merged = [
            item for item in merged
            if not (
                str(item.get('item_type') or '').casefold() == 'minor_fortune'
                and sanitize_text(
                    str(item.get('item_name') or '')[:200]
                ).casefold() == main_fortune_key
            )
        ]

    existing_types = {
        str(item.get('item_type') or '').casefold()
        for item in merged
    }
    for item_type, item_name, hint in (
        ('fortune', row[0], 'Main Fortune'),
        ('minor_fortune', row[1], 'Minor Fortune'),
    ):
        clean_name = sanitize_text(str(item_name or '')[:200])
        if item_type == 'minor_fortune' and clean_name.casefold() == main_fortune_key:
            continue
        if clean_name and item_type not in existing_types:
            merged.append({
                'item_type': item_type,
                'item_id': None,
                'item_name': clean_name,
                'location_hint': hint,
            })
            existing_types.add(item_type)
    return merged


# ── Session creation ──────────────────────────────────────────────────────────

def _normalize_session_game(raw_game, game_mode):
    """Map public game choices to the stable run-storage identity."""
    if raw_game == 'ffxiv':
        return 'ffxiv', 'online'
    if raw_game == 'err':
        return 'elden_ring', 'err'
    if raw_game == 'nrftw':
        return 'nrftw', 'early_access'
    if raw_game in {'mortal_shell_2', 'mortal_shell_ii'}:
        return 'mortal_shell_2', 'retail'
    if raw_game in {'crimson_desert', 'crimsondesert'}:
        return 'crimson_desert', 'retail'
    if raw_game in {'remnant_2', 'remnant2'}:
        return 'remnant_2', 'retail'
    if raw_game in {'dragons_dogma_2', 'dragonsdogma2', 'dd2'}:
        return 'dragons_dogma_2', 'vanilla'
    if raw_game in {'enshrouded', 'shroudquest'}:
        return 'enshrouded', 'retail'
    return (
        'elden_ring',
        game_mode if game_mode in {'vanilla', 'err'} else 'vanilla',
    )


def _boss_identifier(value, max_length=200):
    """Normalize a registry identity without HTML-encoding meaningful text.

    Boss keys are compared as exact database identifiers. ``sanitize_text`` is
    correct for rendered prose but turns ``&`` into ``&amp;``, breaking bosses
    such as Nox Swordstress & Nox Priest. SQL parameters provide the injection
    boundary here; remove markup/control characters while preserving the
    registry's punctuation.
    """
    normalized = html.unescape(str(value or ''))[:max_length]
    # A complete tag starts at the first opening bracket before each closing one.
    *closed, tail = normalized.split('>')
    normalized = ''.join(
        part.partition('<')[0] if '<' in part else part + '>'
        for part in closed
    ) + tail
    normalized = re.sub(r'[\x00-\x1f\x7f]', '', normalized)
    return normalized.strip()


def _recent_defeated_bosses(bosses, limit=3):
    """Return newest clears first using the run's durable clear sequence."""
    defeated = [boss for boss in bosses if boss.get('defeated')]
    defeated.sort(key=lambda boss: (
        safe_int(boss.get('display_order'), 0),
        safe_int(boss.get('defeated_at'), 0),
        str(boss.get('key') or ''),
    ), reverse=True)
    return defeated[:max(0, int(limit or 0))]


def _dd2_session_boss_rows(db):
    """Return one Journey encounter per public DD2 boss family."""
    rows = db.execute(text("""
        SELECT e.canonical_label, e.payload_json
        FROM sl_wiki_releases r
        JOIN sl_wiki_entities e ON e.release_row_id=r.id
        WHERE r.game_id='dragons_dogma_2' AND r.status='active'
          AND e.entity_type='boss' AND e.is_public=1
        ORDER BY e.canonical_label, e.stable_id
    """)).mappings().all()
    families = {}
    for row in rows:
        name = str(row.get('canonical_label') or '').strip()
        if not name:
            continue
        try:
            payload = json.loads(row.get('payload_json') or '{}')
        except (TypeError, ValueError, json.JSONDecodeError):
            payload = {}
        family = families.setdefault(name.casefold(), {
            'name': name, 'locations': set(), 'catalogs': set(),
        })
        location_data = payload.get('locations') or {}
        areas = (
            location_data
            if isinstance(location_data, list)
            else location_data.get('player_facing_areas') or []
        )
        for area in areas:
            location = (
                str(area.get('name') or '').strip()
                if isinstance(area, dict) else ''
            )
            if location:
                family['locations'].add(location)
        family['catalogs'].update(
            str(value).strip().casefold()
            for value in (payload.get('content_catalogs') or [])
            if str(value).strip()
        )

    result = []
    for family in sorted(families.values(), key=lambda row: row['name'].casefold()):
        locations = sorted(family['locations'], key=str.casefold)
        if len(locations) == 1:
            location = locations[0]
        elif locations:
            location = f"Multiple locations ({len(locations)})"
        else:
            location = 'No mapped location'
        catalogs = family['catalogs']
        has_base = not catalogs or 'base' in catalogs
        has_expansion = any(value != 'base' for value in catalogs)
        if has_base and has_expansion:
            region = 'Base game + Dark Arisen'
        elif has_expansion:
            region = 'Dark Arisen'
        else:
            region = 'Base game'
        digest = hashlib.sha256(
            family['name'].casefold().encode('utf-8')
        ).hexdigest()[:24]
        result.append((
            f'dd2:boss-family:{digest}', family['name'], location,
            region, 'boss',
        ))
    return result


def _session_boss_rows(db, game, game_mode):
    if game == 'enshrouded':
        from app.enshrouded.catalog import catalog as enshrouded_catalog

        return [
            (
                row['stable_id'], row['label'],
                str(row.get('location') or 'Embervale'),
                str(row.get('region') or 'Embervale'), 'boss',
            )
            for row in enshrouded_catalog()['by_category']['bosses']
        ]
    if game == 'dragons_dogma_2':
        return _dd2_session_boss_rows(db)
    if game == 'nrftw':
        from app.no_rest_for_the_wicked.releases import nrftw_boss_registry
        return [
            (row['key'], row['name'], row['location'], row['region'], row['tier'])
            for row in nrftw_boss_registry()
        ]
    if game == 'mortal_shell_2':
        from app.mortal_shell_2.mortal_shell_2_releases import mortal_shell_2_boss_registry
        return [
            (row['key'], row['name'], row['location'], row['region'], row['tier'])
            for row in mortal_shell_2_boss_registry()
        ]
    if game == 'crimson_desert':
        # Build 2976 contains no publication-approved encounter registry.
        return []
    rows = list(db.execute(text(
        "SELECT boss_key, boss_name, location, region, tier FROM sl_boss_registry "
        "WHERE game=:g AND game_mode=:gm ORDER BY sort_order"
    ), {'g': game, 'gm': game_mode}).fetchall())
    existing_keys = {canonical_boss_key(row[0]) for row in rows}
    rows.extend(
        (
            boss['key'], boss['name'], boss['location'], boss['region'],
            boss['tier'],
        )
        for boss in supplemental_bosses(game, game_mode)
        if boss['key'] not in existing_keys
    )
    return rows


def _ms2_run_snapshot_json(db, session_id):
    """Return the build revision active for an MS2 run, never a later draft."""
    queries = (
        f"""
        SELECT payload_json FROM {RUN_SEGMENT_TABLE}
        WHERE session_id=:session_id
          AND game_key='mortal_shell_2'
          AND ends_at IS NULL
        ORDER BY starts_at DESC, id DESC LIMIT 1
        """,
        f"""
        SELECT payload_json FROM {RUN_SNAPSHOT_TABLE}
        WHERE session_id=:session_id AND game_key='mortal_shell_2'
        LIMIT 1
        """,
        """
        SELECT b.snapshot_json
        FROM sl_collection_sessions s
        JOIN ms2_builds b ON b.id=s.build_id AND b.user_id=s.user_id
        WHERE s.id=:session_id AND s.game='mortal_shell_2'
        LIMIT 1
        """,
    )
    for query in queries:
        try:
            payload = db.execute(
                text(query), {'session_id': session_id},
            ).scalar()
        except SQLAlchemyError:
            continue
        if payload:
            return str(payload)
    return ''


@lru_cache(maxsize=256)
def _cached_ms2_overlay_context(payload_json, boss_key=''):
    """Build the compact, verified MS2 overlay model from immutable inputs."""
    try:
        snapshot = json.loads(payload_json or '{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        return {}
    if not isinstance(snapshot, dict):
        return {}

    from app.mortal_shell_2.mortal_shell_2_builds import present_snapshot
    from app.mortal_shell_2.mortal_shell_2_matchup import build_matchup_context
    from app.mortal_shell_2.mortal_shell_2_releases import (
        active_release,
        mortal_shell_2_boss_registry,
    )

    release = active_release()
    try:
        loadout = present_snapshot(snapshot, release)
    except (TypeError, ValueError, KeyError):
        logger.exception('Could not present the MS2 overlay build snapshot')
        return {}

    def equipped_label(item):
        if not item:
            return ''
        level = safe_int(item.get('level'), 0, 0, 20)
        return f"{item.get('name') or 'Unknown'} +{level}"

    shell = loadout.get('shell') or {}
    calculations = loadout.get('calculations') or {}
    seal = loadout.get('seal') or {}
    result = {
        'game_label': 'Mortal Shell II',
        'build': {
            'level': safe_int(calculations.get('character_level'), 1, 1, 160),
            'shell': str(shell.get('name') or ''),
            'primary': equipped_label(loadout.get('primary')),
            'sidearm': equipped_label(loadout.get('sidearm')),
            'seal': str(seal.get('name') or ''),
            'active_pickup': str(
                (loadout.get('active_permanent_pickup') or {}).get('name') or ''
            ),
            'passive_pickup': str(
                (loadout.get('passive_permanent_pickup') or {}).get('name') or ''
            ),
        },
        'boss': None,
    }

    encounter = next((
        row for row in mortal_shell_2_boss_registry()
        if str(row.get('key') or '') == str(boss_key or '')
    ), None)
    if not encounter:
        return result

    try:
        matchup = build_matchup_context(encounter, snapshot, release, ng_plus=0)
    except (TypeError, ValueError, KeyError):
        logger.exception('Could not calculate the focused MS2 overlay matchup')
        return result

    boss = matchup.get('boss') or encounter
    easiest_statuses = [
        row for row in matchup.get('status_plan') or []
        if row.get('easiest') and not row.get('immune')
    ]
    weakest_status = ', '.join(
        str(row.get('label') or '') for row in easiest_statuses
        if row.get('label')
    )
    result['boss'] = {
        'name': str(boss.get('name') or encounter.get('name') or ''),
        'tier': str(boss.get('tier') or encounter.get('tier') or ''),
        # These are verified maximum/static matchup values, not live memory.
        'health': str(boss.get('health_display') or ' - '),
        'poise': str(boss.get('poise_display') or ' - '),
        'break_resistance': str(
            boss.get('break_resistance_display') or ' - '
        ),
        'weakness': str(
            boss.get('weakness_display')
            or boss.get('weakness_summary')
            or ''
        ),
        'weakest_status': weakest_status,
    }
    return result


_JOURNEY_CYCLE_COLUMN_AVAILABLE = None


def _journey_cycle_column_available(db):
    global _JOURNEY_CYCLE_COLUMN_AVAILABLE
    if _JOURNEY_CYCLE_COLUMN_AVAILABLE is not None:
        return _JOURNEY_CYCLE_COLUMN_AVAILABLE
    _JOURNEY_CYCLE_COLUMN_AVAILABLE = bool(db.execute(text("""
        SELECT 1 FROM information_schema.columns
        WHERE table_schema=DATABASE()
          AND table_name='sl_collection_sessions'
          AND column_name='journey_cycle'
        LIMIT 1
    """)).scalar())
    return _JOURNEY_CYCLE_COLUMN_AVAILABLE


def _requested_run_visibility(data, inherited_visibility):
    """Use an explicit run choice, falling back for older clients."""
    if 'is_public' not in data:
        return 1 if inherited_visibility else 0
    return 1 if data.get('is_public') in (
        True, 1, '1', 'true', 'True', 'on', 'yes',
    ) else 0


def _locked_build_journey(
    db, *, user_id, game, game_mode, build_id, exclude_session_id=None,
):
    """Return another Journey using this build while locking its game scope."""
    if not build_id:
        return None
    lock = '' if db.bind.dialect.name == 'sqlite' else ' FOR UPDATE'
    rows = db.execute(text("""
        SELECT id, session_token, build_name, build_id
        FROM sl_collection_sessions
        WHERE user_id=:uid AND game=:game
          AND COALESCE(game_mode, 'vanilla')=:game_mode
          AND COALESCE(is_archived, 0) != 2
    """ + lock), {
        'uid': user_id,
        'game': game,
        'game_mode': game_mode,
    }).mappings().all()
    return next((
        row for row in rows
        if safe_int(row.get('build_id'), None, 1) == build_id
        and (
            exclude_session_id is None
            or int(row['id']) != int(exclude_session_id)
        )
    ), None)

@web_login_required
@ratelimit(key='user', rate='10/m', method='POST', block=True)
@require_http_methods(['POST'])
def api_sl_session_create(request):
    """
    POST /api/soulslike/session/create/
    Web session auth + CSRF. For desktop app use /api/soulslike/desktop/session/create/ instead.
    """
    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    user_id      = request.web_user.id
    raw_game     = str(data.get('game', 'elden_ring'))[:32]
    if raw_game == 'ffxiv':
        from questlog_ffxiv_journeys.workspace import create_from_shared_flow
        return create_from_shared_flow(request, data)
    build_name   = sanitize_text(str(data.get('build_name', 'My Journey'))[:200]) or 'My Journey'
    spoiler_mode = str(data.get('spoiler_mode', 'region'))[:16]
    game_mode    = str(data.get('game_mode', 'vanilla'))[:32]
    if spoiler_mode not in ('blind', 'region', 'full'):
        spoiler_mode = 'region'
    # Normalize: boss registry uses game='elden_ring' with game_mode='err' for ERR.
    # If the builder sends game='err', translate to game='elden_ring', game_mode='err'.
    game, game_mode = _normalize_session_game(raw_game, game_mode)
    # All runs are unified - one type with bosses + items + deaths
    session_type = 'run'
    timing_mode  = str(data.get('timing_mode', 'listener'))[:10]
    if timing_mode not in ('listener', 'manual'):
        timing_mode = 'listener'
    if game in {'mortal_shell_2', 'crimson_desert', 'remnant_2', 'dragons_dogma_2', 'enshrouded'}:
        # These games do not have a desktop listener yet. Persist honest
        # manual session boundaries instead of implying automatic detection.
        timing_mode = 'manual'
    is_hardcore  = 1 if data.get('is_hardcore') else 0
    items = data.get('items', [])
    now   = int(time.time())
    token = secrets.token_urlsafe(16)
    build_id = safe_int(data.get('build_id'), None)
    journey_cycle = safe_int(data.get('journey_cycle'), 0, 0, 7)
    if game != 'elden_ring':
        journey_cycle = 0
    initial_state_payload = None
    if data.get('current_goal') or data.get('next_action'):
        initial_state_payload = {
            'current_goal': data.get('current_goal'),
            'next_action': data.get('next_action'),
            'current_objective_type': data.get('current_objective_type', 'goal'),
            'next_objective_type': data.get('next_objective_type', 'goal'),
            'private_notes': None,
            'share_current_goal': False,
            'share_next_action': False,
        }
        try:
            validate_state_payload(initial_state_payload)
        except ValueError as exc:
            return JsonResponse({'ok': False, 'error': public_validation_message(exc, 'Invalid Journey request.')}, status=400)

    with get_db_session() as db:
        cycle_column_available = _journey_cycle_column_available(db)
        if journey_cycle and not cycle_column_available:
            return JsonResponse({
                'ok': False,
                'error': 'Journey cycle storage is not installed yet.',
            }, status=503)
        ms2_build = None
        cd_build = None
        er_build = None
        r2_build = None
        nrftw_build = None
        dd2_build = None
        enshrouded_build = None
        if game == 'mortal_shell_2' and build_id:
            ms2_build = db.execute(text("""
                SELECT id, name, snapshot_json, is_public
                FROM ms2_builds
                WHERE id=:bid AND user_id=:uid
                LIMIT 1
            """), {'bid': build_id, 'uid': user_id}).mappings().first()
            if not ms2_build:
                return JsonResponse({
                    'ok': False,
                    'error': 'That Mortal Shell II build is not available.',
                }, status=404)
        elif game == 'crimson_desert' and build_id:
            cd_build = db.execute(text("""
                SELECT id, name, is_public
                FROM cd_builds
                WHERE id=:bid AND user_id=:uid
                LIMIT 1
            """), {'bid': build_id, 'uid': user_id}).mappings().first()
            if not cd_build:
                return JsonResponse({
                    'ok': False,
                    'error': 'That Crimson Desert build is not available.',
                }, status=404)
        elif game == 'dragons_dogma_2' and build_id:
            dd2_build = db.execute(text("""
                SELECT id, name, is_public
                FROM sl_wiki_builds
                WHERE id=:bid AND user_id=:uid
                  AND game_id='dragons_dogma_2' LIMIT 1
            """), {'bid': build_id, 'uid': user_id}).mappings().first()
            if not dd2_build:
                return JsonResponse({
                    'ok': False,
                    'error': "That Dragon's Dogma 2 build is not available.",
                }, status=404)
        elif game == 'enshrouded' and build_id:
            enshrouded_build = db.execute(text("""
                SELECT id, name, is_public
                FROM sl_wiki_builds
                WHERE id=:bid AND user_id=:uid
                  AND game_id='enshrouded' LIMIT 1
            """), {'bid': build_id, 'uid': user_id}).mappings().first()
            if not enshrouded_build:
                return JsonResponse({
                    'ok': False,
                    'error': 'That Enshrouded build is not available.',
                }, status=404)
        elif game == 'elden_ring' and build_id:
            build_table = (
                'sl_err_builds' if game_mode == 'err' else 'sl_er_builds'
            )
            er_build = db.execute(text(f"""
                SELECT id, name, is_public
                FROM {build_table}
                WHERE id=:bid AND user_id=:uid
                LIMIT 1
            """), {'bid': build_id, 'uid': user_id}).mappings().first()
            if not er_build:
                return JsonResponse({
                    'ok': False,
                    'error': 'That saved build is not available.',
                }, status=404)
        elif game == 'nrftw' and build_id:
            nrftw_build = db.execute(text("""
                SELECT id, name, is_public
                FROM sl_builds_v2
                WHERE id=:bid AND user_id=:uid
                  AND game_key='no_rest_for_the_wicked'
                LIMIT 1
            """), {'bid': build_id, 'uid': user_id}).mappings().first()
            if not nrftw_build:
                return JsonResponse({
                    'ok': False,
                    'error': 'That No Rest for the Wicked build is not available.',
                }, status=404)
        elif game == 'remnant_2' and build_id:
            r2_build = db.execute(text("""
                SELECT id, name, is_public
                FROM r2_builds
                WHERE id=:bid AND user_id=:uid
                LIMIT 1
            """), {'bid': build_id, 'uid': user_id}).mappings().first()
            if not r2_build:
                return JsonResponse({
                    'ok': False,
                    'error': 'That Remnant II build is not available.',
                }, status=404)

        connected_journey = _locked_build_journey(
            db,
            user_id=user_id,
            game=game,
            game_mode=game_mode,
            build_id=build_id,
        )
        if connected_journey:
            return JsonResponse({
                'ok': False,
                'error': (
                    'This build is already connected to '
                    f"{connected_journey.get('build_name') or 'another Journey'}. "
                    'Create a new build for a new Journey or NG+.'
                ),
                'code': 'build_already_connected',
                'journey_token': str(connected_journey['session_token']),
            }, status=409)

        # Journey identity belongs to the Journey. A compatible build enriches
        # it but must not silently replace the player-supplied Journey name.

        # Older clients inherit build visibility. Current clients submit the
        # run choice explicitly so an unsaved checkbox change cannot be lost.
        inherited_public = 0
        if ms2_build:
            inherited_public = 1 if ms2_build['is_public'] else 0
        elif cd_build:
            inherited_public = 1 if cd_build['is_public'] else 0
        elif er_build:
            inherited_public = 1 if er_build['is_public'] else 0
        elif nrftw_build:
            inherited_public = 1 if nrftw_build['is_public'] else 0
        elif r2_build:
            inherited_public = 1 if r2_build['is_public'] else 0
        elif dd2_build:
            inherited_public = 1 if dd2_build['is_public'] else 0
        elif enshrouded_build:
            inherited_public = 1 if enshrouded_build['is_public'] else 0
        is_public = _requested_run_visibility(data, inherited_public)

        if not bool(getattr(request.web_user, 'email_verified', False)):
            existing_private = int(db.execute(text("""
                SELECT COUNT(*) FROM sl_collection_sessions
                WHERE user_id=:uid AND COALESCE(is_archived, 0) != 2
            """), {'uid': user_id}).scalar() or 0)
            if existing_private >= 1:
                return JsonResponse({
                    'ok': False,
                    'error': 'verify_email',
                    'message': 'Verify your email to create another Journey.',
                }, status=403)
            is_public = 0

        items = _merge_linked_err_fortunes(
            db, items, build_id, user_id, game_mode
        )

        cycle_column = ', journey_cycle' if cycle_column_available else ''
        cycle_value = ', :journey_cycle' if cycle_column_available else ''
        db.execute(text(f"""
            INSERT INTO sl_collection_sessions
                (build_id, game, user_id, spoiler_mode, build_name, started_at,
                 session_type, game_mode{cycle_column}, timing_mode, is_hardcore, is_public,
                 session_start_ts, current_life_start,
                 total_survival_sec, longest_life_sec, rage_pct, rage_name,
                 hollow_streak, time_in_hollow_sec)
            VALUES (:bid, :game, :uid, :sm, :bn, :ts,
                    :stype, :gmode{cycle_value}, :tmode, :hc, :pub, :ts, :ts,
                    0, 0, 0, 'Maiden''s Grace',
                    0, 0)
        """), {
            'bid': build_id,
            'game': game, 'uid': user_id,
            'sm': spoiler_mode, 'bn': build_name, 'ts': now,
            'stype': session_type, 'gmode': game_mode, 'tmode': timing_mode,
            'hc': is_hardcore, 'pub': is_public,
            'journey_cycle': journey_cycle,
        })
        session_id = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()

        capture_run_build_snapshot(
            db,
            session_id=session_id,
            user_id=user_id,
            game=game,
            game_mode=game_mode,
            build_id=build_id,
            captured_at=now,
        )

        db.execute(text(
            "UPDATE sl_collection_sessions SET session_token=:tok WHERE id=:sid"
        ), {'tok': token, 'sid': session_id})

        if initial_state_payload:
            try:
                save_owned_soulslike_state(
                    db,
                    user_id=user_id,
                    token=token,
                    payload=initial_state_payload,
                )
            except JourneyStateUnavailable:
                logger.warning('Initial Journey objective could not be stored', exc_info=True)
                return JsonResponse({
                    'ok': False,
                    'error': 'Journey planning is temporarily unavailable. Nothing was saved.',
                }, status=503)

        # Always seed boss list from registry for this game/mode
        boss_rows = _session_boss_rows(db, game, game_mode)
        for b in boss_rows:
            db.execute(text("""
                INSERT IGNORE INTO sl_session_bosses
                    (session_id, boss_key, boss_name, location, region, tier, game, game_mode)
                VALUES (:sid, :key, :name, :loc, :region, :tier, :g, :gm)
            """), {
                'sid': session_id, 'key': b[0], 'name': b[1],
                'loc': b[2], 'region': b[3], 'tier': b[4],
                'g': game, 'gm': game_mode,
            })

        # Always seed build items checklist (weapons, armor, spells, etc.)
        for item in items[:200]:
            itype = str(item.get('item_type', 'weapon'))[:16]
            iid   = safe_int(item.get('item_id'), 0) or 0  # 0 for items without DB ids
            iname = sanitize_text(str(item.get('item_name', ''))[:200])
            hint  = sanitize_text(str(item.get('location_hint', ''))[:300])
            if not iname:
                continue
            db.execute(text("""
                INSERT INTO sl_collection_item_status
                    (session_id, item_type, item_id, item_name, location_hint,
                     is_collected, collection_method)
                VALUES (:sid, :itype, :iid, :iname, :hint, 0, NULL)
            """), {'sid': session_id, 'itype': itype, 'iid': iid,
                   'iname': iname, 'hint': hint})

        logger.info("sl_session_create uid=%s game=%s/%s session_id=%s bosses=%d items=%d",
                    user_id, game, game_mode, session_id, len(boss_rows), len(items))
        db.commit()
    # Use request.build_absolute_uri so the host is always derived from the actual request,
    # never from a hardcoded string that could diverge from the real host.
    def _url(path):
        return request.build_absolute_uri(path)

    return JsonResponse({
        'ok': True,
        'session_id':   session_id,
        'session_type': session_type,
        'journey_cycle': journey_cycle,
        'token':        token,
        'overlay_combined':   _url(f'/soulslike/overlay/{token}/combined/'),
        'overlay_collection': _url(f'/soulslike/overlay/{token}/collection/'),
        'overlay_mortality':  _url(f'/soulslike/overlay/{token}/mortality/'),
        'overlay_deaths':     _url(f'/soulslike/overlay/{token}/deaths/'),
        'overlay_hollow':     _url(f'/soulslike/overlay/{token}/hollow/'),
        'manage_url':         _url(f'/soulslike/runs/{token}/'),
    })


# ── Item collect (OCR app or web click) ──────────────────────────────────────

@csrf_exempt
@ratelimit(key='ip', rate='120/m', block=True)
@require_http_methods(['POST'])
def api_sl_collect(request, token):
    """
    POST /api/soulslike/session/<token>/collect/
    Body: { "item_name": "Moonveil" }  OR  { "item_id": 42, "item_type": "weapon" }
    Requires owner: web session OR X-Listener-Key.
    """
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    item_name = sanitize_text(str(data.get('item_name', ''))[:200])
    item_id   = safe_int(data.get('item_id'), None)
    item_type = str(data.get('item_type', ''))[:16]
    method    = str(data.get('method', 'ocr'))[:16]  # ocr | web | hotkey
    now       = int(time.time())

    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        session = db.execute(text(
            "SELECT id FROM sl_collection_sessions WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL"
        ), {'tok': token, 'uid': uid}).fetchone()
        if not session:
            return JsonResponse({'error': 'Session not found or ended'}, status=404)
        sid = session[0]

        # Match by name (case-insensitive) or by id+type. A legacy/imported
        # build can contain duplicate names across item types, so a name scan
        # must satisfy every matching row rather than repeatedly selecting the
        # first already-collected row forever.
        if item_name:
            rows = db.execute(text(
                "SELECT id FROM sl_collection_item_status "
                "WHERE session_id=:sid AND LOWER(item_name)=LOWER(:name)"
            ), {'sid': sid, 'name': item_name}).fetchall()
        elif item_id and item_type:
            row = db.execute(text(
                "SELECT id FROM sl_collection_item_status "
                "WHERE session_id=:sid AND item_id=:iid AND item_type=:itype LIMIT 1"
            ), {'sid': sid, 'iid': item_id, 'itype': item_type}).fetchone()
            rows = [row] if row else []
        else:
            return JsonResponse({'error': 'item_name or item_id+item_type required'}, status=400)

        if not rows:
            return JsonResponse({'error': 'Item not in this session'}, status=404)

        db.execute(text("""
            UPDATE sl_collection_item_status
            SET collected_at=CASE WHEN is_collected=0 THEN :ts ELSE collected_at END,
                collection_method=CASE WHEN is_collected=0 THEN :method ELSE collection_method END,
                is_collected=1
            WHERE session_id=:sid AND id IN :item_ids
        """).bindparams(bindparam('item_ids', expanding=True)), {
            'ts': now,
            'method': method,
            'sid': sid,
            'item_ids': [row[0] for row in rows],
        })
        db.commit()

        # Return progress
        counts = db.execute(text(
            "SELECT COUNT(*), SUM(is_collected) FROM sl_collection_item_status WHERE session_id=:sid"
        ), {'sid': sid}).fetchone()
        total     = counts[0] or 0
        collected = int(counts[1] or 0)

    return JsonResponse({
        'ok': True,
        'item_name': item_name,
        'progress': f'{collected}/{total}',
        'collected': collected,
        'total': total,
    })


@csrf_exempt
@ratelimit(key='ip', rate='120/m', block=True)
@require_http_methods(['POST'])
def api_sl_uncollect(request, token):
    """
    POST /api/soulslike/session/<token>/uncollect/
    Body: { "item_name": "Moonveil" }
    Requires owner: web session OR X-Listener-Key.
    """
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    item_name = sanitize_text(str(data.get('item_name', ''))[:200])

    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        session = db.execute(text(
            "SELECT id FROM sl_collection_sessions WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL"
        ), {'tok': token, 'uid': uid}).fetchone()
        if not session:
            return JsonResponse({'error': 'Session not found'}, status=404)
        sid = session[0]

        db.execute(text("""
            UPDATE sl_collection_item_status
            SET is_collected=0, collected_at=NULL, collection_method=NULL
            WHERE session_id=:sid AND LOWER(item_name)=LOWER(:name)
        """), {'sid': sid, 'name': item_name})
        db.commit()

    return JsonResponse({'ok': True})


@csrf_exempt
@ratelimit(key='ip', rate='120/m', block=True)
@require_http_methods(['POST'])
def api_sl_remove_item(request, token):
    """
    Permanently remove a mistaken checklist item from an active run.

    This is intentionally separate from ``uncollect``: uncollecting keeps the
    item in the run, while removing deletes only that run's checklist row. The
    linked build itself is never modified.
    """
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    status_id = safe_int(data.get('status_id'), None)
    if not status_id:
        return JsonResponse({'error': 'status_id is required'}, status=400)

    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        session = db.execute(text(
            "SELECT id FROM sl_collection_sessions "
            "WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL"
        ), {'tok': token, 'uid': uid}).fetchone()
        if not session:
            return JsonResponse({'error': 'Session not found or ended'}, status=404)
        sid = session[0]

        result = db.execute(text(
            "DELETE FROM sl_collection_item_status "
            "WHERE id=:iid AND session_id=:sid"
        ), {'iid': status_id, 'sid': sid})
        if result.rowcount != 1:
            return JsonResponse({'error': 'Item not found in this run'}, status=404)

        counts = db.execute(text(
            "SELECT COUNT(*), COALESCE(SUM(is_collected), 0) "
            "FROM sl_collection_item_status WHERE session_id=:sid"
        ), {'sid': sid}).fetchone()
        db.commit()

    total = int(counts[0] or 0)
    collected = int(counts[1] or 0)
    return JsonResponse({
        'ok': True,
        'status_id': status_id,
        'progress': f'{collected}/{total}',
        'collected': collected,
        'total': total,
    })


# ── Death tracking ────────────────────────────────────────────────────────────

@csrf_exempt
@ratelimit(key='ip', rate='600/m', block=False)
@ratelimit(key=lambda g, r: r.resolver_match.kwargs.get('token', 'anon'), rate='600/m', block=False)
@require_http_methods(['POST'])
def api_sl_death(request, token):
    """
    POST /api/soulslike/session/<token>/death/
    Body: { "boss": "Malenia", "area": "Haligtree" }  ← both optional
    """
    if getattr(request, 'limited', False):
        response = JsonResponse({
            'ok': False,
            'error': 'Too many death requests; release F9 and try again.',
            'retry_after': 10,
        }, status=429)
        response['Retry-After'] = '10'
        return response

    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    boss     = _boss_identifier(data.get('boss', ''))
    boss_key = canonical_boss_key(_boss_identifier(data.get('boss_key', '')))
    area = sanitize_text(str(data.get('area', ''))[:200])
    now  = int(time.time())

    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        session = db.execute(text("""
            SELECT id, death_count, current_life_start, total_survival_sec,
                   longest_life_sec, rage_pct, hollow_streak,
                   time_in_hollow_sec, hollow_entered_at, session_start_ts,
                   last_attempted_boss, is_hardcore, hc_score, session_death_count,
                   last_attempted_boss_key, is_paused, timing_mode,
                   listener_game_running, listener_session_sec,
                   app_session_sec, app_streak_sec
            FROM sl_collection_sessions
            WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL
            FOR UPDATE
        """), {'tok': token, 'uid': uid}).fetchone()
        if not session:
            return JsonResponse({'error': 'Session not found'}, status=404)

        (sid, death_count, life_start, total_survival, longest_life,
         rage_pct, hollow_streak, time_in_hollow, hollow_entered, session_start,
         last_attempted_boss, is_hardcore, hc_score, session_death_count,
         last_attempted_boss_key, is_paused, timing_mode,
         listener_game_running, listener_session_sec,
         app_session_sec, app_streak_sec) = session

        if is_paused:
            return JsonResponse({
                'error': 'Session is paused. Resume before logging a death.',
                'code': 'session_paused',
                'is_paused': True,
            }, status=409)

        # Only use last_attempted_boss fallback for Listener deaths (source='listener')
        source = sanitize_text(str(data.get('source', 'listener'))[:20])
        if source == 'listener' and last_attempted_boss:
            if not boss:
                boss = last_attempted_boss
            # Older app builds send the focused boss name but omit its key. Fill
            # the key only when that name matches the server's current focus so
            # same-named encounters never bleed into one another.
            if not boss_key and boss == last_attempted_boss:
                boss_key = last_attempted_boss_key

        # Resolve the canonical encounter before writing the death. Never let a
        # shared display name merge bosses from different locations.
        if boss_key:
            canonical_boss = db.execute(text("""
                SELECT boss_name FROM sl_session_bosses
                WHERE session_id=:sid AND boss_key=:boss_key
            """), {'sid': sid, 'boss_key': boss_key}).fetchone()
            if not canonical_boss:
                return JsonResponse({'error': 'Boss encounter not found'}, status=404)
            boss = canonical_boss[0]
        elif boss:
            matching_bosses = db.execute(text("""
                SELECT boss_key FROM sl_session_bosses
                WHERE session_id=:sid AND boss_name=:boss_name
            """), {'sid': sid, 'boss_name': boss}).fetchall()
            if len(matching_bosses) > 1:
                return JsonResponse({
                    'error': 'Choose the boss location before logging this death.',
                    'code': 'ambiguous_boss_name',
                }, status=409)
            if len(matching_bosses) == 1:
                boss_key = matching_bosses[0][0]
            else:
                return JsonResponse({'error': 'Boss encounter not found'}, status=404)

        # Older EldenTracker builds can emit the same F9 press several times in
        # the cooldown window. The session row lock serializes those requests; this check
        # makes all repeats after the first one idempotent without requiring a
        # database migration or changing any existing records.
        recent_same_death = db.execute(text("""
            SELECT id FROM sl_death_events
            WHERE session_id=:sid AND died_at>=:cutoff
              AND COALESCE(area_name, '') <> '__session_adjustment__'
              AND COALESCE(boss_name, '')=:boss
              AND COALESCE(boss_key, '')=:bkey
            ORDER BY id DESC LIMIT 1
        """), {
            'sid': sid, 'cutoff': now - DEATH_DEDUPE_WINDOW_SEC,
            'boss': boss or '', 'bkey': boss_key or '',
        }).fetchone()
        if recent_same_death:
            current_rage = rage_pct or 0
            breakdown = _authoritative_death_breakdown(
                db, sid, death_count or 0, boss, boss_key
            )
            return JsonResponse({
                'ok': True,
                'duplicate': True,
                'deaths': death_count or 0,
                'total_deaths': death_count or 0,
                'session_deaths': session_death_count or 0,
                'boss': boss,
                'boss_key': boss_key or '',
                'rage_pct': current_rage,
                'rage_name': _rage_name(current_rage),
                'is_hollow': current_rage >= 100,
                'hollow_streak': hollow_streak or 0,
                'current_life_sec': max(0, now - life_start) if life_start else 0,
                **breakdown,
            })

        if (death_count or 0) >= 999999999999:
            return JsonResponse({'error': 'Death count limit reached'}, status=429)

        # ── Hardcore mode: first death ends the run ───────────────────────────
        if is_hardcore and (death_count or 0) == 0:
            # Calculate final HC score from bosses + items killed so far
            bosses_pts = db.execute(text("""
                SELECT COALESCE(SUM(CASE tier
                    WHEN 'enemy'       THEN 10
                    WHEN 'great_enemy' THEN 25
                    WHEN 'legend'      THEN 50
                    WHEN 'demigod'     THEN 100
                    WHEN 'god'         THEN 250
                    ELSE 10 END), 0)
                FROM sl_session_bosses WHERE session_id=:sid AND is_defeated=1
            """), {'sid': sid}).scalar() or 0
            items_pts = db.execute(text(
                "SELECT COUNT(*) * :pts FROM sl_collection_item_status "
                "WHERE session_id=:sid AND is_collected=1"
            ), {'sid': sid, 'pts': HC_ITEM_POINTS}).scalar() or 0
            final_hc_score = int(bosses_pts + items_pts)

            # Record the death then immediately end the session
            db.execute(text("""
                INSERT INTO sl_death_events
                    (session_id, boss_name, boss_key, area_name, died_at, life_duration_sec)
                VALUES (:sid, :boss, :bkey, :area, :ts, :life)
            """), {'sid': sid, 'boss': boss or None, 'bkey': boss_key or None, 'area': None,
                   'ts': now, 'life': 0})
            db.execute(text("""
                UPDATE sl_collection_sessions SET
                    death_count=1, last_death_boss=:boss,
                    ended_at=:now, hc_score=:score, hc_death_boss=:boss
                WHERE id=:sid
            """), {'boss': boss or None, 'now': now, 'score': final_hc_score, 'sid': sid})
            db.commit()

            sse_publish(token, {
                'event': 'hc_death',
                'boss': boss or '',
                'hc_score': final_hc_score,
                'message': 'Hardcore run ended - permadeath!',
            })
            return JsonResponse({
                'ok': True, 'hc_death': True,
                'hc_score': final_hc_score,
                'boss': boss or '',
                'message': 'Run ended - Hardcore Permadeath',
            })
        elif is_hardcore:
            # Already died once in HC - this shouldn't happen, run should be ended
            return JsonResponse({'error': 'Hardcore run already ended'}, status=400)

        # ── Survival time / longest life ──────────────────────────────────────
        # total_survival_sec is accumulated by heartbeat (game-running only).
        # On death we just snapshot the current life duration from the heartbeat
        # delta since last death, stored in listener_session_sec diff.
        # We use current_life_start only to compute longest life - NOT to add
        # to total_survival (heartbeat already did that second by second).
        life_duration = _credible_life_duration(
            now=now,
            life_start=life_start,
            source=source,
            timing_mode=timing_mode,
            session_start=session_start,
            listener_game_running=listener_game_running,
            listener_session_sec=listener_session_sec,
            app_session_sec=app_session_sec,
            app_streak_sec=app_streak_sec,
        )
        new_total_survival = total_survival or 0  # heartbeat owns this, don't touch
        new_longest = max(longest_life or 0, life_duration)

        # ── Fury/Hollow calculation ───────────────────────────────
        old_rage = rage_pct or 0
        was_hollow = old_rage >= 100
        new_rage, new_hollow_streak = _fury_after_death(
            old_rage, hollow_streak
        )
        now_hollow = new_rage >= 100

        # Hollow state tracking
        new_time_in_hollow = time_in_hollow or 0
        new_hollow_entered = hollow_entered

        if now_hollow and not was_hollow:
            # Just entered hollow
            new_hollow_entered = now
        if not now_hollow and was_hollow and hollow_entered:
            # Left hollow - accumulate time spent hollow
            new_time_in_hollow += max(0, now - hollow_entered)
            new_hollow_entered = None

        rage_name = _rage_name(new_rage)

        # ── Insert death event ────────────────────────────────────────────────
        # boss_key disambiguates same-named bosses at different locations (e.g. multiple
        # "Erdtree Avatar" fights) - boss_name alone is ambiguous for per-boss death counts.
        db.execute(text("""
            INSERT INTO sl_death_events
                (session_id, boss_name, boss_key, area_name, died_at, life_duration_sec)
            VALUES (:sid, :boss, :bkey, :area, :ts, :life)
        """), {'sid': sid, 'boss': boss or None, 'bkey': boss_key or None, 'area': area or None,
               'ts': now, 'life': life_duration})

        # ── Update session ────────────────────────────────────────────────────
        db.execute(text("""
            UPDATE sl_collection_sessions SET
                death_count         = death_count + 1,
                session_death_count = COALESCE(session_death_count, 0) + 1,
                last_death_boss    = :boss,
                current_life_start = :now,
                app_streak_sec     = 0,
                longest_life_sec   = :longest,
                rage_pct           = :rage,
                rage_name          = :rage_name,
                hollow_streak      = :hollow_streak,
                time_in_hollow_sec = :time_hollow,
                hollow_entered_at  = :hollow_entered
            WHERE id = :sid
        """), {
            'boss': boss or None, 'now': now,
            'longest': new_longest,
            'rage': new_rage, 'rage_name': rage_name,
            'hollow_streak': new_hollow_streak,
            'time_hollow': new_time_in_hollow,
            'hollow_entered': new_hollow_entered,
            'sid': sid,
        })
        new_death_count   = (death_count or 0) + 1
        new_session_deaths = (session_death_count or 0) + 1
        breakdown = _authoritative_death_breakdown(
            db, sid, new_death_count, boss, boss_key
        )
        db.commit()

    # Push to all browser clients instantly via SSE
    sse_publish(token, {
        'event':        'death',
        'deaths':       new_death_count,
        'session_deaths': new_session_deaths,
        'boss':         boss or '',
        'boss_key':     boss_key or '',
        'rage_pct':     new_rage,
        'rage_name':    rage_name,
        'is_hollow':    now_hollow,
        'hollow_streak': new_hollow_streak,
        **breakdown,
    })

    return JsonResponse({
        'ok':             True,
        'duplicate':      False,
        'deaths':         new_death_count,      # total for this run (leaderboard)
        'total_deaths':   new_death_count,      # alias
        'session_deaths': new_session_deaths,   # this sitting only (resets on relaunch)
        'boss':           boss,
        'boss_key':       boss_key or '',
        'rage_pct':       new_rage,
        'rage_name':      rage_name,
        'is_hollow':      now_hollow,
        'hollow_streak':  new_hollow_streak,
        'just_went_hollow': (now_hollow and not was_hollow),
        'life_duration':  life_duration,
        'total_survival': new_total_survival,
        'longest_life':   new_longest,
        'current_life_sec': 0,
        **breakdown,
    })


# ── Session status (overlay polls this) ──────────────────────────────────────

@csrf_exempt
@require_http_methods(['GET'])
def api_sl_session_status(request, token):
    """Return the authoritative run snapshot for pages, apps, and overlays."""
    now = int(time.time())
    compact = request.GET.get('compact') == '1'
    uid = _owner_uid_from_request(request)
    overlay_key = request.headers.get('X-QuestLog-Overlay-Key', '')
    with get_db_session() as db:
        access = resolve_journey_read(db, token, uid, overlay_key=overlay_key)
        if access is None:
            return JsonResponse({'error': 'Session not found'}, status=404)
        run, access_kind = access
        if access_kind == 'overlay':
            compact = True
        session = db.execute(text("""
            SELECT id, build_name, game, spoiler_mode, started_at,
                   death_count, last_death_boss, ended_at,
                   session_type, game_mode, timing_mode,
                   rage_pct, rage_name, hollow_streak,
                   time_in_hollow_sec, hollow_entered_at,
                   total_survival_sec, longest_life_sec,
                   current_life_start, session_start_ts,
                   listener_last_ping, listener_session_sec,
                   last_attempted_boss, last_attempted_boss_key,
                   listener_game_running, game_stopped_at,
                   app_session_sec, app_streak_sec, app_longest_sec,
                   is_hardcore, hc_score, hc_completed,
                   session_death_count, lifetime_playtime_sec,
                   is_paused, session_paused_at
            FROM sl_collection_sessions WHERE id=:sid
        """), {'sid': run['id']}).fetchone()
        if not session:
            return JsonResponse({'error': 'Session not found'}, status=404)

        (sid, build_name, game, spoiler, started_at, death_count, last_death,
         ended_at, session_type, game_mode, timing_mode,
         rage_pct, rage_name, hollow_streak,
         time_in_hollow, hollow_entered, total_survival, longest_life,
         life_start, session_start,
         listener_last_ping, listener_session_sec,
         last_attempted_boss, last_attempted_boss_key,
         listener_game_running, game_stopped_at,
         app_session_sec, app_streak_sec, app_longest_sec,
         is_hardcore, hc_score, hc_completed,
         session_death_count, lifetime_playtime_sec,
         is_paused, session_paused_at) = session

        journey_cycle = 0
        if _journey_cycle_column_available(db):
            journey_cycle = safe_int(db.execute(text(
                'SELECT journey_cycle FROM sl_collection_sessions WHERE id=:sid'
            ), {'sid': sid}).scalar(), 0, 0, 7)

        is_active   = ended_at is None
        rage_pct    = rage_pct or 0
        rage_name   = rage_name or _rage_name(rage_pct)
        is_hollow   = rage_pct >= 100
        death_count = death_count or 0

        # Listener connection: connected if pinged within last 10s
        listener_connected = bool(
            listener_last_ping
            and (now - listener_last_ping) <= LISTENER_CONNECTED_SEC
        )
        listener_boundary_expired = _listener_session_boundary_expired(
            now=now,
            was_game_running=bool(listener_game_running),
            last_ping=listener_last_ping,
            game_stopped_at=game_stopped_at,
        )
        effective_session_deaths = (
            0 if listener_boundary_expired else (session_death_count or 0)
        )
        # Game running: only true if connected AND game process detected
        is_paused = bool(is_paused)
        game_active = (
            listener_connected and bool(listener_game_running) and not is_paused
        )
        # Grace period
        grace_remaining = 0
        in_grace = False
        if listener_connected and not game_active and game_stopped_at:
            elapsed = now - game_stopped_at
            grace_remaining = max(0, LISTENER_SESSION_GRACE_SEC - elapsed)
            in_grace = grace_remaining > 0
        # A manual session has no heartbeat, so derive its authoritative clocks
        # from the timestamps written by manual-start/death. Returning zero here
        # makes the browser's three-second status reconciliation reset its local
        # timer on every poll.
        manual_active = bool(
            is_active and not is_paused and timing_mode == 'manual' and session_start and
            not listener_connected
        )
        manual_active_elapsed = (
            max(0, now - session_start) if manual_active else 0
        )
        manual_session_sec = (
            (listener_session_sec or 0) + manual_active_elapsed
            if manual_active else 0
        )

        # QuestLog owns listener clocks. The desktop heartbeat only provides
        # liveness; a tiny read-time delta keeps the browser smooth between
        # persisted heartbeats without accepting a second timer authority.
        listener_live_delta = (
            max(0, now - listener_last_ping)
            if game_active and listener_last_ping else 0
        )
        if is_paused:
            listener_sec = listener_session_sec or 0
        elif listener_connected and game_active:
            listener_sec = (listener_session_sec or 0) + listener_live_delta
        elif manual_active:
            listener_sec = manual_session_sec
        else:
            listener_sec = 0  # nothing active - don't show stale DB value

        # Legacy app_* columns now mirror QuestLog's canonical listener clocks.
        app_streak  = getattr(session, 'app_streak_sec',  None) or 0
        if game_active:
            current_life_sec = app_streak + listener_live_delta
        elif manual_active and life_start:
            current_life_sec = app_streak + max(0, now - life_start)
        elif is_paused:
            current_life_sec = app_streak or 0
        else:
            current_life_sec = 0

        # Manual playtime is persisted when Stop Session or End Run is used.
        # Until then, include the active interval in status without writing on
        # every poll so Run Duration and its death rate stay live and stable.
        effective_lifetime_playtime_sec = (
            (lifetime_playtime_sec or 0)
            + (listener_live_delta if game_active else manual_active_elapsed)
        )

        # Native enrollment has its own six-second server liveness lease. Never
        # extrapolate it using the legacy ten-second/manual clock rules.
        clock_owner = db.execute(text('SELECT user_id FROM sl_collection_sessions WHERE id=:sid'), {'sid': sid}).scalar()
        native_time = native_clocks(db, clock_owner, sid, now)
        if native_time is not None and is_active:
            listener_sec = native_time['session_sec']
            current_life_sec = native_time['streak_sec']
            longest_life = native_time['longest_life_sec']
            effective_lifetime_playtime_sec = native_time['lifetime_playtime_sec']
            effective_session_deaths = native_time['session_deaths']
            listener_connected = native_time['listener_connected']
            game_active = native_time['timer_command'] == 'run'
            manual_active = False
            is_paused = native_time['state'] == 'paused'
            listener_boundary_expired = native_time['sitting_boundary_expired']
            grace_remaining = native_time['grace_remaining_sec']
            in_grace = bool(grace_remaining and not game_active)
            session_start = native_time['sitting_epoch_ms'] // 1000
            life_start = native_time['life_epoch_ms'] // 1000

        # Deaths per Boss = total deaths / bosses defeated (calculated after boss_rows query below)
        # true_death_rate set after bosses_defeated is known

        # Hollow time accumulation (add current hollow session if active)
        total_hollow = time_in_hollow or 0
        if is_hollow and hollow_entered and is_active:
            total_hollow += max(0, now - hollow_entered)

        spoiler_mode_val = spoiler

        # Always fetch items (if any exist for this session)
        items = db.execute(text("""
            SELECT item_name, item_type, is_collected, collected_at,
                   collection_method, location_hint, id
            FROM sl_collection_item_status
            WHERE session_id=:sid ORDER BY is_collected ASC, item_type, item_name
        """), {'sid': sid}).fetchall()

        # Always fetch boss progress
        boss_rows = db.execute(text("""
            SELECT boss_name, location, region, tier, is_defeated, defeated_at, boss_key,
                   display_order
            FROM sl_session_bosses WHERE session_id=:sid
            ORDER BY region, location, boss_name
        """), {'sid': sid}).fetchall()
        # Keep the web tracker aligned when a desktop release learns about an
        # ERR boss before the database registry is refreshed.  This is a
        # read-time compatibility layer: it does not alter existing run data.
        existing_boss_keys = {canonical_boss_key(b[6]) for b in boss_rows}
        for extra in supplemental_bosses(game, game_mode):
            if extra['key'] not in existing_boss_keys:
                boss_rows.append((
                    extra['name'], extra['location'], extra['region'],
                    extra['tier'], 0, None, extra['key'], None,
                ))
        defeated_boss_keys = {
            b[6] for b in boss_rows if boss_was_defeated(b[4], b[5])
        }
        boss_rows = [
            b for b in boss_rows
            if not boss_is_superseded(b[6], defeated_boss_keys)
        ]
        bosses_defeated = sum(
            1 for b in boss_rows if boss_was_defeated(b[4], b[5])
        )
        bosses_total    = len(boss_rows)

        # Deaths per Boss: only deaths that happened while a boss was focused count -
        # exploring/fall damage/trash mobs don't inflate this. Uses death_events.boss_name,
        # not the run's total death_count.
        boss_deaths = db.execute(text(
            "SELECT COUNT(*) FROM sl_death_events WHERE session_id=:sid AND boss_name IS NOT NULL"
        ), {'sid': sid}).scalar() or 0
        if bosses_defeated >= 1:
            true_death_rate = round(boss_deaths / bosses_defeated, 1)
        else:
            true_death_rate = None  # "--" until first boss killed

        # Total Deaths is authoritative and may include imported/manual history
        # that predates event-level tracking. Boss Deaths comes from attributed
        # event rows; every remaining death belongs in Everything Else so these
        # two cards always reconcile exactly to the displayed Total Deaths.
        non_boss_deaths = max(0, death_count - boss_deaths)

        # Deaths per individual boss - only counts deaths logged while that boss was focused.
        # Grouped by boss_key (not boss_name) since multiple bosses share names across
        # locations (e.g. several "Erdtree Avatar" fights) - name alone can't disambiguate.
        deaths_by_boss_rows = []
        if not compact:
            deaths_by_boss_rows = db.execute(text("""
                SELECT boss_key, COUNT(*) FROM sl_death_events
                WHERE session_id=:sid AND boss_key IS NOT NULL
                GROUP BY boss_key
            """), {'sid': sid}).fetchall()
        deaths_by_boss_key = {r[0]: r[1] for r in deaths_by_boss_rows}

        bosses = [
            {'name': b[0], 'location': b[1], 'region': b[2], 'tier': b[3],
             'defeated': boss_was_defeated(b[4], b[5]),
             'defeated_at': b[5], 'key': b[6],
             'display_order': b[7],
             'deaths': deaths_by_boss_key.get(b[6], 0)}
            for b in boss_rows
        ]

        # Normalize legacy focus state to one exact, undefeated encounter. A
        # display name may occur at several locations and cannot select them all.
        if last_attempted_boss_key:
            focused_boss = next(
                (boss for boss in bosses if boss['key'] == last_attempted_boss_key),
                None,
            )
            if focused_boss and not focused_boss['defeated']:
                last_attempted_boss = focused_boss['name']
            else:
                last_attempted_boss = None
                last_attempted_boss_key = None
        elif last_attempted_boss:
            focus_matches = [
                boss for boss in bosses
                if boss['name'] == last_attempted_boss and not boss['defeated']
            ]
            if len(focus_matches) == 1:
                last_attempted_boss_key = focus_matches[0]['key']
                last_attempted_boss = focus_matches[0]['name']
            else:
                last_attempted_boss = None
                last_attempted_boss_key = None

        ms2_overlay = {}
        if game == 'mortal_shell_2':
            try:
                ms2_overlay = _cached_ms2_overlay_context(
                    _ms2_run_snapshot_json(db, sid),
                    last_attempted_boss_key or '',
                )
            except Exception:
                # Deaths, timers, and boss progress must keep updating even if
                # one optional build-matchup adapter cannot be presented.
                logger.exception('Could not build the MS2 overlay context')

        deaths_log = []
        if not compact:
            deaths_log = db.execute(text("""
                SELECT boss_name, area_name, died_at, life_duration_sec, boss_key
                FROM sl_death_events WHERE session_id=:sid
                ORDER BY died_at DESC LIMIT 10
            """), {'sid': sid}).fetchall()

    total_items = len(items)
    collected   = sum(1 for i in items if i[2])

    def item_hint(item):
        if spoiler_mode_val == 'blind': return None
        if spoiler_mode_val == 'region':
            h = item[5] or ''
            return h.split(',')[0].strip() if h else None
        return item[5] or None

    payload = {
        'build_name':       build_name,
        'journey_name':     build_name,
        'game':             game,
        'game_mode':        game_mode,
        'overlay_profile':  (
            'mortal_shell_2' if game == 'mortal_shell_2'
            else 'crimson_desert' if game == 'crimson_desert'
            else 'elden_ring'
        ),
        'ms2_overlay':      ms2_overlay,
        'journey_cycle':    journey_cycle,
        'timing_mode':      timing_mode or 'listener',
        'session_state':    (
            'ended' if not is_active else
            ('paused' if is_paused else ('running' if game_active or manual_active else 'idle'))
        ),
        'is_paused':        is_paused,
        'paused_at':        session_paused_at,
        'can_pause':        bool(is_active and not is_paused and (game_active or manual_active)),
        'can_resume':       bool(is_active and is_paused),
        'session_type':     session_type,
        'spoiler_mode':     spoiler_mode_val,
        'started_at':       started_at,
        'is_active':        is_active,
        'deaths':           death_count,
        'last_death':           last_death or '',
        'last_attempted_boss':  last_attempted_boss or '',
        'last_attempted_boss_key': last_attempted_boss_key or '',
        'server_time_ms':       int(time.time() * 1000),
        # Rage / Hollow
        'rage_pct':         rage_pct,
        'rage_name':        rage_name,
        'is_hollow':        is_hollow,
        'hollow_streak':    hollow_streak or 0,
        'time_in_hollow':   total_hollow,
        'time_in_hollow_fmt': _fmt_time(total_hollow),
        # Listener
        'listener_connected':    listener_connected,
        'listener_game_running': game_active,
        'listener_in_grace':     in_grace,
        'grace_remaining_sec':   grace_remaining,
        'listener_session_sec':  listener_sec,
        'session_time_fmt':      _fmt_time(listener_sec),
        'session_started':       bool(session_start or is_paused),
        # Stable identities let clients distinguish an intentional reset from
        # harmless second-boundary rounding in a newer timer snapshot.
        'session_timer_epoch':   session_start or 0,
        'life_timer_epoch':      life_start or 0,
        # Survival & timing
        # survival_time = current life streak (resets on death, like "days without accident")
        'survival_time_sec':    current_life_sec,
        'survival_time_fmt':    _fmt_time(current_life_sec),
        'current_life_sec':     current_life_sec,
        'current_life_fmt':     _fmt_time(current_life_sec),
        'longest_life_sec':     max(longest_life or 0, current_life_sec),
        'longest_life_fmt':     _fmt_time(max(longest_life or 0, current_life_sec)),
        'total_survival_fmt':   _fmt_time(total_survival or 0),
        # True /played time - never reset, only accumulates while actually playing.
        # This is what "Run Duration" displays, NOT wall-clock since run creation.
        'lifetime_playtime_sec': effective_lifetime_playtime_sec,
        'lifetime_playtime_fmt': _fmt_time(effective_lifetime_playtime_sec),
        'true_death_rate':      true_death_rate,  # None until the first boss defeat
        'death_rate_ready':     true_death_rate is not None,
        'boss_deaths_total':    boss_deaths,
        'non_boss_deaths_total': non_boss_deaths,
        # Deaths/Hour - two separate live rates, each divided by its own matching
        # actual-play clock (never wall-clock/calendar time). Return null only when
        # that clock is still zero; otherwise the site and app can display the rate
        # immediately and let it settle naturally as the session gets longer.
        'session_deaths_per_hour': _deaths_per_hour(
            effective_session_deaths, listener_sec,
        ),
        'run_deaths_per_hour': _deaths_per_hour(death_count, effective_lifetime_playtime_sec),
        # Boss progress (mortality)
        'bosses_defeated':  bosses_defeated,
        'bosses_total':     bosses_total,
        # Browser overlays only render the aggregate and three recent clears.
        # Avoid sending the complete registry (hundreds of records) on every
        # reconciliation poll when compact=1.
        'bosses':           [] if compact else bosses,
        'recent_bosses':    _recent_defeated_bosses(bosses),
        # Collection progress
        'progress':     f'{collected}/{total_items}',
        'collected':    collected,
        'total':        total_items,
        'items': [(
            {'name': i[0], 'type': i[1], 'collected': bool(i[2])}
            if compact else
            {'name': i[0], 'type': i[1], 'collected': bool(i[2]),
             'collected_at': i[3], 'method': i[4] or '', 'hint': item_hint(i),
             'status_id': i[6]}
        ) for i in items],
        'recent_deaths': [] if compact else [
            {'boss': d[0] or '', 'area': d[1] or '', 'at': d[2], 'life': d[3] or 0, 'boss_key': d[4] or ''}
            for d in deaths_log
        ],
        # Hardcore
        'is_hardcore':   bool(is_hardcore),
        'hc_score':      hc_score or 0,
        'hc_completed':  bool(hc_completed),
        # Session vs total deaths
        'deaths':        death_count or 0,          # total for this run
        'session_deaths': effective_session_deaths, # this sitting only
    }
    if access_kind == 'owner':
        payload['independent_tracker_controls'] = native_time is not None
    if access_kind == 'overlay':
        fields = (
            'build_name', 'game', 'overlay_profile', 'ms2_overlay', 'is_active',
            'deaths', 'last_death', 'last_attempted_boss', 'rage_pct', 'rage_name',
            'is_hollow', 'hollow_streak', 'session_time_fmt', 'survival_time_fmt',
            'longest_life_fmt', 'true_death_rate', 'bosses_defeated', 'bosses_total',
            'recent_bosses', 'progress', 'collected', 'total', 'items', 'session_deaths',
        )
        payload = {key: payload[key] for key in fields}
        payload['bosses'] = overlay_boss_list(bosses)
    response = JsonResponse(payload)
    response['Access-Control-Allow-Origin'] = '*'
    response['Access-Control-Allow-Methods'] = 'GET'
    # OBS/browser overlays poll this endpoint as their authoritative snapshot.
    # Never let Cloudflare, a browser, or an embedded webview reuse stale state.
    response['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response['Pragma'] = 'no-cache'
    response['Expires'] = '0'
    return response


# ── Reset deaths ─────────────────────────────────────────────────────────────

@csrf_exempt
@ratelimit(key='ip', rate='120/m', block=True)
@require_http_methods(['POST'])
def api_sl_heartbeat(request, token):
    """
    POST /api/soulslike/session/<token>/heartbeat/
    Body: { "game_running": true/false }
    Called by QuestLog Listener every 5s.
    - Always accumulates listener_session_sec (Listener is connected)
    - Only accumulates survival time when game_running=True (game process detected)
    """
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    now = int(time.time())
    try:
        body = json.loads(request.body) if request.body else {}
    except Exception:
        body = {}
    game_running = bool(body.get('game_running', False))
    # The desktop reports liveness only. Any timer fields sent by older clients
    # are deliberately ignored: QuestLog is the single clock authority.

    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        row = db.execute(text(
            "SELECT id, listener_last_ping, listener_game_running, game_stopped_at, "
            "       death_count, session_death_count, listener_session_sec, "
            "       app_streak_sec, app_longest_sec, longest_life_sec, "
            "       total_survival_sec, lifetime_playtime_sec, "
            "       rage_pct, rage_name, hollow_streak, is_paused, game_mode, "
            "       build_name, last_attempted_boss, last_attempted_boss_key, "
            "       session_start_ts, current_life_start "
            "FROM sl_collection_sessions "
            "WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL"
        ), {'tok': token, 'uid': uid}).fetchone()
        if not row:
            return JsonResponse({'error': 'Session not found'}, status=404)
        (
            sid, last_ping, was_game_running, game_stopped_at,
            total_deaths, session_deaths, canonical_session_sec,
            canonical_streak_sec, canonical_session_longest_sec,
            canonical_longest_sec, canonical_survival_sec,
            lifetime_playtime_sec,
            rage_pct, rage_name, hollow_streak, is_paused, game_mode,
            build_name, focused_boss, focused_boss_key,
            session_timer_epoch, life_timer_epoch,
        ) = row
        total_deaths   = total_deaths or 0
        session_deaths = session_deaths or 0
        canonical_session_sec = canonical_session_sec or 0
        canonical_streak_sec = canonical_streak_sec or 0
        canonical_session_longest_sec = canonical_session_longest_sec or 0
        canonical_longest_sec = canonical_longest_sec or 0
        canonical_survival_sec = canonical_survival_sec or 0
        canonical_lifetime_sec = int(lifetime_playtime_sec or 0)

        # Pausing is canonical server state. A connected desktop client may keep
        # polling, but its local clocks and game-process state cannot advance the
        # QuestLog session until Resume is called.
        if is_paused:
            db.execute(text(
                "UPDATE sl_collection_sessions SET listener_last_ping=:now, "
                "listener_game_running=0 WHERE id=:sid"
            ), {'now': now, 'sid': sid})
            db.commit()
            response = JsonResponse({
                'ok': True,
                'session_state': 'paused',
                'is_paused': True,
                'timer_command': 'hold',
                'build_name': build_name,
                'journey_name': build_name,
                'server_time_ms': int(time.time() * 1000),
                'session_sec': canonical_session_sec,
                'streak_sec': canonical_streak_sec,
                'longest_sec': canonical_longest_sec,
                'survival_sec': canonical_survival_sec,
                'run_duration_sec': canonical_lifetime_sec,
                'lifetime_playtime_sec': canonical_lifetime_sec,
                'timer_rebase': {
                    'session_sec': canonical_session_sec,
                    'streak_sec': canonical_streak_sec,
                    'longest_sec': canonical_longest_sec,
                    'run_duration_sec': canonical_lifetime_sec,
                    'lifetime_playtime_sec': canonical_lifetime_sec,
                },
                'session_deaths': session_deaths,
                'total_deaths': total_deaths,
                'rage_pct': rage_pct or 0,
                'rage_name': rage_name or _rage_name(rage_pct or 0),
                'is_hollow': (rage_pct or 0) >= 100,
                'hollow_streak': hollow_streak or 0,
                'focused_boss': focused_boss or '',
                'focused_boss_key': focused_boss_key or '',
                'session_timer_epoch': session_timer_epoch or 0,
                'life_timer_epoch': life_timer_epoch or 0,
            })
            response['Access-Control-Allow-Origin'] = '*'
            return response

        # Count only time bracketed by two recent running heartbeats. Network
        # gaps are idle time, not playtime, even when they remain in one sitting.
        delta = 0
        if (
            game_running and was_game_running and last_ping
            and (now - last_ping) <= LISTENER_CONNECTED_SEC
        ):
            delta = now - last_ping

        # A clean stop records game_stopped_at. An app/game crash cannot, so a
        # stale last heartbeat must also split the next connection into a new
        # sitting. Without this, session deaths remain stuck after a crash.
        session_boundary_expired = _listener_session_boundary_expired(
            now=now,
            was_game_running=was_game_running,
            last_ping=last_ping,
            game_stopped_at=game_stopped_at,
        )
        game_relaunched = _listener_reconnect_starts_new_session(
            now=now,
            game_running=game_running,
            was_game_running=was_game_running,
            last_ping=last_ping,
            game_stopped_at=game_stopped_at,
        )
        # Also reset if this is the very first time game_running goes true (no prior stop)
        game_first_start = game_running and not was_game_running and not game_stopped_at and last_ping is None

        play_session_id = None
        if game_running:
            # A sitting is durable evidence inside the longer run. If the app
            # returns after the stop grace period, freeze the prior sitting
            # before any resettable counters are cleared.
            if game_relaunched:
                close_play_session(
                    db,
                    run_id=sid,
                    user_id=uid,
                    ended_at=game_stopped_at or last_ping or now,
                    status='recovered',
                    tracking_health='recovered',
                )
            play_session_id, _ = open_play_session(
                db,
                run_id=sid,
                user_id=uid,
                game_mode=game_mode or 'vanilla',
                source='listener',
                started_at=now,
            )
            fresh_session = bool(game_relaunched or game_first_start)
            if fresh_session:
                session_deaths = 0
                canonical_session_sec = 0
                canonical_streak_sec = 0
                canonical_session_longest_sec = 0
                canonical_survival_sec = 0
            canonical_session_sec += delta
            canonical_streak_sec += delta
            canonical_survival_sec += delta
            canonical_lifetime_sec += delta
            canonical_session_longest_sec = max(
                canonical_session_longest_sec, canonical_streak_sec,
            )
            canonical_longest_sec = max(
                canonical_longest_sec, canonical_streak_sec,
            )
            starting_sitting = bool(
                fresh_session
                or (
                    not was_game_running and not game_stopped_at
                    and canonical_session_sec == 0
                )
            )
            if starting_sitting:
                session_timer_epoch = now
                life_timer_epoch = now
            db.execute(text(
                "UPDATE sl_collection_sessions "
                "SET timing_mode='listener', listener_last_ping=:now, listener_game_running=1, "
                "    game_stopped_at=NULL, "
                "    session_start_ts=CASE WHEN :starting=1 THEN :now ELSE session_start_ts END, "
                "    current_life_start=CASE WHEN :starting=1 THEN :now ELSE current_life_start END, "
                "    session_death_count=CASE WHEN :fresh=1 THEN 0 ELSE session_death_count END, "
                "    session_death_baseline=CASE WHEN :fresh=1 THEN :tdeath ELSE session_death_baseline END, "
                "    listener_session_sec=:session_sec, app_session_sec=:session_sec, "
                "    app_streak_sec=:streak_sec, app_longest_sec=:session_longest, "
                "    longest_life_sec=:longest_sec, total_survival_sec=:survival_sec, "
                "    lifetime_playtime_sec=COALESCE(lifetime_playtime_sec,0)+:delta "
                "WHERE id=:sid"
            ), {
                'now': now, 'sid': sid, 'starting': int(starting_sitting),
                'fresh': int(fresh_session), 'tdeath': total_deaths,
                'session_sec': canonical_session_sec,
                'streak_sec': canonical_streak_sec,
                'session_longest': canonical_session_longest_sec,
                'longest_sec': canonical_longest_sec,
                'survival_sec': canonical_survival_sec,
                'delta': delta,
            })
        else:
            # Game not running
            if session_boundary_expired:
                # The app can reconnect after a crash before the game itself is
                # relaunched. Finalize the stale sitting now instead of starting
                # a second five-minute grace period from this idle heartbeat.
                play_session_id, _ = close_play_session(
                    db,
                    run_id=sid,
                    user_id=uid,
                    ended_at=game_stopped_at or last_ping or now,
                    status='recovered' if not game_stopped_at else 'completed',
                    tracking_health=(
                        'recovered' if not game_stopped_at else 'complete'
                    ),
                )
                db.execute(text(
                    "UPDATE sl_collection_sessions "
                    "SET timing_mode='listener', listener_last_ping=:now, listener_game_running=0, "
                    "    game_stopped_at=NULL, "
                    "    session_start_ts=NULL, current_life_start=NULL, "
                    "    listener_session_sec=0, total_survival_sec=0, "
                    "    session_death_count=0, session_death_baseline=:tdeath, "
                    "    app_session_sec=0, app_streak_sec=0, app_longest_sec=0 "
                    "WHERE id=:sid"
                ), {'now': now, 'sid': sid, 'tdeath': total_deaths})
                session_deaths = 0
                canonical_session_sec = 0
                canonical_streak_sec = 0
                canonical_session_longest_sec = 0
                canonical_survival_sec = 0
                session_timer_epoch = 0
                life_timer_epoch = 0
            elif was_game_running:
                # Game just stopped - stamp the stop time, start grace period
                db.execute(text(
                    "UPDATE sl_collection_sessions "
                    "SET timing_mode='listener', listener_last_ping=:now, listener_game_running=0, "
                    "    game_stopped_at=:stopped "
                    "WHERE id=:sid"
                ), {'now': now, 'stopped': now, 'sid': sid})
            else:
                # Still in grace period or game never ran - just update ping
                db.execute(text(
                    "UPDATE sl_collection_sessions "
                    "SET timing_mode='listener', listener_last_ping=:now, listener_game_running=0 WHERE id=:sid"
                ), {'now': now, 'sid': sid})
        db.commit()

    # Push the same canonical snapshot returned to the desktop.
    if game_running:
        sse_publish(token, {
            'event':        'timers',
            'session_sec':  canonical_session_sec,
            'streak_sec':   canonical_streak_sec,
            'longest_sec':  canonical_longest_sec,
            'survival_sec': canonical_survival_sec,
            'run_duration_sec': canonical_lifetime_sec,
            'lifetime_playtime_sec': canonical_lifetime_sec,
            'game_running': True,
            'listener_connected': True,
        })

    response = JsonResponse({
        'ok': True,
        'session_state': 'running' if game_running else 'idle',
        'is_paused': False,
        'timer_command': 'run' if game_running else 'hold',
        'new_session': bool(session_boundary_expired or game_first_start),
        'build_name': build_name,
        'journey_name': build_name,
        'server_time_ms': int(time.time() * 1000),
        'session_sec': canonical_session_sec,
        'streak_sec': canonical_streak_sec,
        'longest_sec': canonical_longest_sec,
        'survival_sec': canonical_survival_sec,
        'run_duration_sec': canonical_lifetime_sec,
        'lifetime_playtime_sec': canonical_lifetime_sec,
        'timer_rebase': {
            'session_sec': canonical_session_sec,
            'streak_sec': canonical_streak_sec,
            'longest_sec': canonical_longest_sec,
            'run_duration_sec': canonical_lifetime_sec,
            'lifetime_playtime_sec': canonical_lifetime_sec,
        },
        'session_deaths': session_deaths,
        'total_deaths':   total_deaths,
        'rage_pct':       rage_pct or 0,
        'rage_name':      rage_name or _rage_name(rage_pct or 0),
        'is_hollow':      (rage_pct or 0) >= 100,
        'hollow_streak':  hollow_streak or 0,
        'play_session_id': play_session_id,
        'focused_boss': focused_boss or '',
        'focused_boss_key': focused_boss_key or '',
        'session_timer_epoch': session_timer_epoch or 0,
        'life_timer_epoch': life_timer_epoch or 0,
    })
    response['Access-Control-Allow-Origin'] = '*'
    return response


@api_login_required
@require_http_methods(['POST'])
def api_sl_rename_run(request, token):
    """Rename one owned journey without renaming its saved build."""
    try:
        body = json.loads(request.body or b'{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'ok': False, 'error': 'Invalid JSON'}, status=400)
    name = sanitize_text(str(body.get('name') or '').strip()[:200])
    if not name:
        return JsonResponse({
            'ok': False, 'error': 'Journey name is required.',
        }, status=400)
    now = int(time.time())
    with get_db_session() as db:
        row = db.execute(text("""
            SELECT id, build_name FROM sl_collection_sessions
            WHERE session_token=:token AND user_id=:user_id
              AND COALESCE(is_archived,0) != 2
            LIMIT 1 FOR UPDATE
        """), {
            'token': token, 'user_id': request.web_user.id,
        }).mappings().first()
        if not row:
            return JsonResponse({
                'ok': False, 'error': 'Journey not found.',
            }, status=404)
        old_name = row.get('build_name') or ''
        db.execute(text("""
            UPDATE sl_collection_sessions SET build_name=:name
            WHERE id=:session_id AND user_id=:user_id
        """), {
            'name': name,
            'session_id': row['id'],
            'user_id': request.web_user.id,
        })
        db.commit()

    sync = {
        'resource': 'journey',
        'token': token,
        'build_name': name,
        'journey_name': name,
        'updated_at': now,
    }
    sse_publish(token, {'event': 'journey_renamed', **sync})
    return JsonResponse({
        'ok': True,
        'old_name': old_name,
        'name': name,
        'build_name': name,
        'journey_name': name,
        'app_sync': sync,
    })


@api_login_required
@ratelimit(key='user_or_ip', rate='30/m', method='POST', block=True)
@require_http_methods(['POST'])
def api_sl_journey_state(request, token):
    """Replace player-authored state for one owned Soulslike Journey."""
    if not token or len(token) > 100 or len(request.body) > 16_384:
        return JsonResponse({
            'ok': False, 'error': 'Invalid Journey state request.',
        }, status=400)
    try:
        body = json.loads(request.body or b'{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'ok': False, 'error': 'Invalid JSON.'}, status=400)

    with get_db_session() as db:
        try:
            state = save_owned_soulslike_state(
                db,
                user_id=request.web_user.id,
                token=token,
                payload=body,
            )
        except ValueError as exc:
            db.rollback()
            return JsonResponse({'ok': False, 'error': public_validation_message(exc, 'Invalid Journey request.')}, status=400)
        except JourneyStateUnavailable:
            db.rollback()
            logger.exception('Journey-state write unavailable')
            return JsonResponse({
                'ok': False,
                'error': 'Journey notes are temporarily unavailable.',
            }, status=503)
        if state is None:
            db.rollback()
            return JsonResponse({
                'ok': False, 'error': 'Journey not found.',
            }, status=404)
        db.commit()
    return JsonResponse({'ok': True, 'state': state})


@api_login_required
@ratelimit(key='user_or_ip', rate='30/m', method='POST', block=True)
@require_http_methods(['POST'])
def api_sl_journey_plan(request, token):
    """Apply one owner-authored objective transition to a Journey."""
    if not token or len(token) > 100 or len(request.body) > 16_384:
        return JsonResponse({
            'ok': False, 'error': 'Invalid Journey objective request.',
        }, status=400)
    try:
        body = json.loads(request.body or b'{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'ok': False, 'error': 'Invalid JSON.'}, status=400)

    with get_db_session() as db:
        try:
            state = mutate_owned_soulslike_plan(
                db,
                user_id=request.web_user.id,
                token=token,
                payload=body,
            )
        except ValueError as exc:
            db.rollback()
            return JsonResponse({'ok': False, 'error': public_validation_message(exc, 'Invalid Journey request.')}, status=400)
        except JourneyStateUnavailable:
            db.rollback()
            logger.exception('Journey objective write unavailable')
            return JsonResponse({
                'ok': False,
                'error': 'Journey objectives are temporarily unavailable.',
            }, status=503)
        if state is None:
            db.rollback()
            return JsonResponse({
                'ok': False, 'error': 'Journey not found.',
            }, status=404)
        db.commit()
    return JsonResponse({'ok': True, 'state': state})


@csrf_exempt
@ratelimit(key='ip', rate='30/m', block=True)
@ratelimit(key=lambda g, r: r.resolver_match.kwargs.get('token', 'anon'), rate='10/m', block=True)
@require_http_methods(['POST'])
def api_sl_reset_deaths(request, token):
    """
    POST /api/soulslike/session/<token>/reset-deaths/
    Auth: owner web session or desktop app listener key.
    Resets all death + timing stats to zero.
    """
    now = int(time.time())
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)
    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        where = "session_token=:tok AND user_id=:uid AND ended_at IS NULL"
        params = {'tok': token, 'uid': uid, 'now': now}

        result = db.execute(text(
            f"UPDATE sl_collection_sessions SET "
            "death_count=0, last_death_boss=NULL, last_attempted_boss=NULL, "
            "session_death_count=0, session_death_baseline=0, "
            "rage_pct=0, rage_name='Maiden''s Grace', "
            "hollow_streak=0, time_in_hollow_sec=0, hollow_entered_at=NULL, "
            "total_survival_sec=0, longest_life_sec=0, current_life_start=:now, "
            "session_start_ts=:now, listener_session_sec=0, hollow_boss_kills=0, "
            "listener_game_running=0, game_stopped_at=NULL, "
            "reset_count=reset_count+1, "
            "app_session_sec=0, app_streak_sec=0, app_longest_sec=0 "
            f"WHERE {where}"
        ), params)
        if result.rowcount:
            db.execute(text(
                "DELETE FROM sl_death_events WHERE session_id=("
                "SELECT id FROM sl_collection_sessions WHERE session_token=:tok AND user_id=:uid)"
            ), {'tok': token, 'uid': uid})
        db.commit()
    if result.rowcount:
        # Push reset to all browser clients instantly
        sse_publish(token, {
            'event':        'reset',
            'deaths':       0,
            'rage_pct':     0,
            'rage_name':    "Maiden's Grace",
            'session_sec':  0,
            'streak_sec':   0,
            'longest_sec':  0,
        })
        return JsonResponse({'ok': True})
    return JsonResponse({'error': 'Session not found or already ended'}, status=404)


# ── Set the exact run death total (manual correction) ────────────────────────

@csrf_exempt
@ratelimit(key='user_or_ip', rate='10/m', block=False)
@require_http_methods(['POST'])
def api_sl_set_deaths(request, token):
    """
    POST /api/soulslike/session/<token>/set-total-deaths/
    Body: { "total_deaths": 901 }

    Owner-only absolute correction of the run's displayed Total Deaths. It does
    not manufacture death events, change boss attribution, change the current
    session count, or reset Current Streak. The first call also removes event
    rows created by the retired additive-adjustment implementation and rebuilds
    the Fury fields from the remaining real event history.
    """
    if getattr(request, 'limited', False):
        return JsonResponse({
            'ok': False,
            'error': 'Too many death adjustments. Please wait and try again.',
        }, status=429)

    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    requested = data.get(
        'total_deaths', data.get(
            'deaths', data.get('session_deaths', data.get('count'))
        )
    )
    target = safe_int(requested, None, 0, 99999)
    if target is None:
        return JsonResponse({'error': 'total_deaths required (0-99999)'}, status=400)

    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)
    now = int(time.time())
    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        row = db.execute(text(
            "SELECT id, user_id, death_count, session_death_count, is_hardcore, "
            "rage_pct, rage_name, hollow_streak, hollow_entered_at, "
            "time_in_hollow_sec, hollow_boss_kills "
            "FROM sl_collection_sessions "
            "WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL FOR UPDATE"
        ), {'tok': token, 'uid': uid}).fetchone()
        if not row:
            return JsonResponse({'error': 'Session not found or already ended'}, status=404)

        (sid, _, death_count, session_death_count, is_hardcore,
         rage_pct, rage_name, hollow_streak, hollow_entered,
         time_in_hollow, hollow_boss_kills) = row
        if is_hardcore:
            return JsonResponse({'error': 'Death adjustment is unavailable for Hardcore runs'}, status=400)

        # Remove only the synthetic rows created by the incorrect additive
        # editor. Real F9/button deaths and their boss attribution remain.
        cleaned_adjustments = max(0, db.execute(text(
            "DELETE FROM sl_death_events "
            "WHERE session_id=:sid AND area_name='__session_adjustment__'"
        ), {'sid': sid}).rowcount or 0)

        new_session_deaths = session_death_count or 0
        rebuilt = None
        if cleaned_adjustments:
            new_session_deaths = max(
                0, new_session_deaths - cleaned_adjustments
            )
            death_times = [r[0] for r in db.execute(text(
                "SELECT died_at FROM sl_death_events WHERE session_id=:sid"
            ), {'sid': sid}).fetchall()]
            boss_events = db.execute(text(
                "SELECT defeated_at, tier FROM sl_session_bosses "
                "WHERE session_id=:sid AND is_defeated=1 "
                "AND defeated_at IS NOT NULL"
            ), {'sid': sid}).fetchall()
            rebuilt = _rage_from_event_history(death_times, boss_events)

        values = {
            'deaths': target,
            'session_deaths': new_session_deaths,
            'rage': rebuilt['rage_pct'] if rebuilt else (rage_pct or 0),
            'rage_name': rebuilt['rage_name'] if rebuilt else (
                rage_name or _rage_name(rage_pct or 0)
            ),
            'hollow_streak': rebuilt['hollow_streak'] if rebuilt else (
                hollow_streak or 0
            ),
            'hollow_entered': rebuilt['hollow_entered_at'] if rebuilt else hollow_entered,
            'time_hollow': rebuilt['time_in_hollow_sec'] if rebuilt else (
                time_in_hollow or 0
            ),
            'hollow_boss_kills': rebuilt['hollow_boss_kills'] if rebuilt else (
                hollow_boss_kills or 0
            ),
            'sid': sid,
        }
        db.execute(text("""
            UPDATE sl_collection_sessions SET
                death_count=:deaths,
                session_death_count=:session_deaths,
                rage_pct=:rage,
                rage_name=:rage_name,
                hollow_streak=:hollow_streak,
                hollow_entered_at=:hollow_entered,
                time_in_hollow_sec=:time_hollow,
                hollow_boss_kills=:hollow_boss_kills
            WHERE id=:sid
        """), values)
        db.commit()
        logger.info(
            "sl_set_total_deaths uid=%s sid=%s from=%s to=%s cleaned=%s",
            uid, sid, death_count or 0, target, cleaned_adjustments,
        )

    sse_publish(token, {
        'event': 'total_death_adjustment',
        'deaths': target,
        'session_deaths': new_session_deaths,
        'rage_pct': values['rage'],
        'rage_name': values['rage_name'],
        'is_hollow': values['rage'] >= 100,
        'hollow_streak': values['hollow_streak'],
    })
    return JsonResponse({
        'ok': True,
        'deaths': target,
        'total_deaths': target,
        'session_deaths': new_session_deaths,
        'cleaned_adjustments': cleaned_adjustments,
        'rage_pct': values['rage'],
        'rage_name': values['rage_name'],
        'is_hollow': values['rage'] >= 100,
        'hollow_streak': values['hollow_streak'],
        'current_life_unchanged': True,
    })


# ── Subtract death (F10 undo) ────────────────────────────────────────────────

@csrf_exempt
@ratelimit(key='user_or_ip', rate='10/m', block=False)
@require_http_methods(['POST'])
def api_sl_set_session_deaths(request, token):
    """Correct only This Session; all other run state remains unchanged."""
    if getattr(request, 'limited', False):
        return JsonResponse({
            'ok': False,
            'error': 'Too many death adjustments. Please wait and try again.',
        }, status=429)

    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    target = safe_int(
        data.get('session_deaths', data.get('count')),
        None, 0, 99999,
    )
    if target is None:
        return JsonResponse({
            'error': 'session_deaths required (0-99999)'
        }, status=400)

    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    now = int(time.time())
    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        row = db.execute(text("""
            SELECT id, user_id, death_count, session_death_count, is_hardcore,
                   listener_session_sec, app_session_sec,
                   lifetime_playtime_sec, timing_mode, session_start_ts
            FROM sl_collection_sessions
            WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL
            FOR UPDATE
        """), {'tok': token, 'uid': uid}).fetchone()
        if not row:
            return JsonResponse({
                'error': 'Session not found or already ended'
            }, status=404)
        (sid, owner_id, death_count, old_session_deaths, is_hardcore,
         listener_session_sec, app_session_sec, lifetime_playtime_sec,
         timing_mode, session_start_ts) = row
        if is_hardcore:
            return JsonResponse({
                'error': 'Death adjustment is unavailable for Hardcore runs'
            }, status=400)

        total_deaths = int(death_count or 0)
        if target > total_deaths:
            return JsonResponse({
                'error': (
                    'This Session cannot exceed Total Deaths; '
                    'correct Total Deaths first.'
                )
            }, status=400)

        db.execute(text("""
            UPDATE sl_collection_sessions
            SET session_death_count=:session_deaths,
                session_death_baseline=GREATEST(0, death_count-:session_deaths)
            WHERE id=:sid
        """), {'session_deaths': target, 'sid': sid})

        manual_elapsed = (
            max(0, now - (session_start_ts or now))
            if timing_mode == 'manual' and session_start_ts else 0
        )
        effective_session_sec = max(
            int(listener_session_sec or 0),
            int(app_session_sec or 0),
        ) + manual_elapsed
        effective_run_sec = int(lifetime_playtime_sec or 0) + manual_elapsed
        result = {
            'ok': True,
            'deaths': total_deaths,
            'total_deaths': total_deaths,
            'session_deaths': target,
            'session_deaths_per_hour': _deaths_per_hour(
                target, effective_session_sec
            ),
            'run_deaths_per_hour': _deaths_per_hour(
                total_deaths, effective_run_sec
            ),
            'current_life_unchanged': True,
        }
        db.commit()
        logger.info(
            'sl_set_session_deaths uid=%s sid=%s from=%s to=%s',
            uid, sid, old_session_deaths or 0, target,
        )

    sse_publish(token, {'event': 'session_death_adjustment', **result})
    return JsonResponse(result)


@csrf_exempt
@ratelimit(key='ip', rate='60/m', block=True)
@ratelimit(key=lambda g, r: r.resolver_match.kwargs.get('token', 'anon'), rate='20/m', block=True)
@require_http_methods(['POST'])
def api_sl_subtract_death(request, token):
    """
    POST /api/soulslike/session/<token>/subtract-death/
    Removes the last death, decrements the counter, adjusts rage, and removes
    the last death event.
    Used by EldenTracker F10 undo and web tracker undo.
    Requires the owner web session or the desktop app listener key.
    """
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    now = int(time.time())
    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        session = db.execute(text(
            "SELECT id, death_count, rage_pct, hollow_streak, session_death_count, "
            "last_attempted_boss, last_attempted_boss_key, listener_session_sec, "
            "app_session_sec, lifetime_playtime_sec, timing_mode, session_start_ts "
            "FROM sl_collection_sessions "
            "WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL FOR UPDATE"
        ), {'tok': token, 'uid': uid}).fetchone()
        if not session:
            return JsonResponse({'error': 'Session not found'}, status=404)
        (sid, death_count, rage_pct, hollow_streak, session_death_count,
         focused_boss, focused_boss_key, listener_session_sec,
         app_session_sec, lifetime_playtime_sec, timing_mode,
         session_start_ts) = session
        # Track undo usage for leaderboard transparency (same pattern as reset_count) -
        # doesn't block anything, just surfaces "this run used undo" so viewers/mods can judge.
        db.execute(text("UPDATE sl_collection_sessions SET undo_count=undo_count+1 WHERE id=:sid"), {'sid': sid})
        if (death_count or 0) <= 0:
            current_rage = rage_pct or 0
            return JsonResponse({
                'ok': True,
                'deaths': 0,
                'total_deaths': 0,
                'session_deaths': 0,
                'undone_event_id': None,
                'undone_boss': '',
                'undone_boss_key': '',
                'undone_boss_deaths': None,
                'current_boss': focused_boss or '',
                'current_boss_key': focused_boss_key or '',
                'current_boss_deaths': 0,
                'boss_deaths_total': 0,
                'non_boss_deaths_total': 0,
                'true_death_rate': None,
                'death_rate_ready': False,
                'session_deaths_per_hour': None,
                'run_deaths_per_hour': None,
                'rage_pct': current_rage,
                'rage_name': _rage_name(current_rage),
                'is_hollow': current_rage >= 100,
                'hollow_streak': hollow_streak or 0,
            })

        # Reverse one death. Hollow stacks are debt above 100% Fury, so an
        # undo consumes a stack before it can lower the visible Fury bar.
        new_rage, new_hollow_streak = _fury_after_recovery(
            rage_pct, hollow_streak, recovery_units=1
        )
        new_deaths = max(0, (death_count or 0) - 1)
        new_session_deaths = max(0, (session_death_count or 0) - 1)
        new_rage_name = _rage_name(new_rage)

        # Select first, then delete that exact row. Besides avoiding client-side
        # guessing, this preserves the removed boss identity for the response.
        undone_event = db.execute(text("""
            SELECT id, boss_name, boss_key
            FROM sl_death_events
            WHERE session_id=:sid
              AND COALESCE(area_name, '') <> '__session_adjustment__'
            ORDER BY died_at DESC, id DESC
            LIMIT 1 FOR UPDATE
        """), {'sid': sid}).fetchone()
        undone_event_id = undone_event[0] if undone_event else None
        undone_boss = undone_event[1] if undone_event else None
        undone_boss_key = undone_event[2] if undone_event else None
        if undone_event_id is not None:
            db.execute(text(
                "DELETE FROM sl_death_events WHERE id=:event_id AND session_id=:sid"
            ), {'event_id': undone_event_id, 'sid': sid})

        previous_death = db.execute(text("""
            SELECT boss_name, boss_key
            FROM sl_death_events
            WHERE session_id=:sid
              AND COALESCE(area_name, '') <> '__session_adjustment__'
            ORDER BY died_at DESC, id DESC
            LIMIT 1
        """), {'sid': sid}).fetchone()
        previous_death_boss = previous_death[0] if previous_death else None

        leaving_hollow = (rage_pct or 0) >= 100 and new_rage < 100
        db.execute(text(
            "UPDATE sl_collection_sessions SET "
            "death_count=:deaths, session_death_count=:sdeath, "
            "last_death_boss=:last_death_boss, "
            "rage_pct=:rage, rage_name=:rname, "
            "hollow_streak=:hollow_streak, "
            "time_in_hollow_sec=COALESCE(time_in_hollow_sec, 0) + CASE "
            "  WHEN :leaving_hollow=1 AND hollow_entered_at IS NOT NULL "
            "  THEN GREATEST(0, :now - hollow_entered_at) ELSE 0 END, "
            "hollow_entered_at=CASE WHEN :leaving_hollow=1 THEN NULL ELSE hollow_entered_at END "
            "WHERE id=:sid"
        ), {'deaths': new_deaths, 'sdeath': new_session_deaths,
            'last_death_boss': previous_death_boss,
            'rage': new_rage, 'rname': new_rage_name,
            'hollow_streak': new_hollow_streak,
            'leaving_hollow': 1 if leaving_hollow else 0,
            'now': now, 'sid': sid})
        # Recalculate all values derived from a death row while the same session
        # lock is held. The app and site receive one internally-consistent state.
        boss_deaths_total = db.execute(text("""
            SELECT COUNT(*) FROM sl_death_events
            WHERE session_id=:sid AND boss_name IS NOT NULL
        """), {'sid': sid}).scalar() or 0
        non_boss_deaths_total = max(0, new_deaths - boss_deaths_total)
        bosses_defeated = db.execute(text("""
            SELECT COUNT(*) FROM sl_session_bosses
            WHERE session_id=:sid AND is_defeated=1
        """), {'sid': sid}).scalar() or 0
        true_death_rate = (
            round(boss_deaths_total / bosses_defeated, 1)
            if bosses_defeated else None
        )

        if focused_boss_key:
            current_boss_deaths = db.execute(text("""
                SELECT COUNT(*) FROM sl_death_events
                WHERE session_id=:sid AND boss_key=:boss_key
            """), {'sid': sid, 'boss_key': focused_boss_key}).scalar() or 0
        elif focused_boss:
            current_boss_deaths = db.execute(text("""
                SELECT COUNT(*) FROM sl_death_events
                WHERE session_id=:sid AND boss_name=:boss_name
            """), {'sid': sid, 'boss_name': focused_boss}).scalar() or 0
        else:
            current_boss_deaths = 0

        remaining_undone_boss_deaths = None
        if undone_boss_key:
            remaining_undone_boss_deaths = db.execute(text("""
                SELECT COUNT(*) FROM sl_death_events
                WHERE session_id=:sid AND boss_key=:boss_key
            """), {'sid': sid, 'boss_key': undone_boss_key}).scalar() or 0
        elif undone_boss:
            remaining_undone_boss_deaths = db.execute(text("""
                SELECT COUNT(*) FROM sl_death_events
                WHERE session_id=:sid AND boss_name=:boss_name
            """), {'sid': sid, 'boss_name': undone_boss}).scalar() or 0

        manual_elapsed = (
            max(0, now - (session_start_ts or now))
            if timing_mode == 'manual' and session_start_ts else 0
        )
        effective_session_sec = max(
            int(listener_session_sec or 0),
            int(app_session_sec or 0),
        ) + manual_elapsed
        effective_run_sec = int(lifetime_playtime_sec or 0) + manual_elapsed

        result = {
            'ok': True,
            'deaths': new_deaths,
            'total_deaths': new_deaths,
            'session_deaths': new_session_deaths,
            'undone_event_id': undone_event_id,
            'undone_boss': undone_boss or '',
            'undone_boss_key': undone_boss_key or '',
            'undone_boss_deaths': remaining_undone_boss_deaths,
            'current_boss': focused_boss or '',
            'current_boss_key': focused_boss_key or '',
            'current_boss_deaths': current_boss_deaths,
            'boss_deaths_total': boss_deaths_total,
            'non_boss_deaths_total': non_boss_deaths_total,
            'true_death_rate': true_death_rate,
            'death_rate_ready': true_death_rate is not None,
            'session_deaths_per_hour': _deaths_per_hour(
                new_session_deaths, effective_session_sec
            ),
            'run_deaths_per_hour': _deaths_per_hour(
                new_deaths, effective_run_sec
            ),
            'last_death': previous_death_boss or '',
            'rage_pct': new_rage,
            'rage_name': new_rage_name,
            'is_hollow': new_rage >= 100,
            'hollow_streak': new_hollow_streak,
        }
        db.commit()

    sse_publish(token, {'event': 'undo', **result})
    response = JsonResponse(result)
    response['Access-Control-Allow-Origin'] = '*'
    return response


# ── Active runs for EldenTracker on launch ───────────────────────────────────

@ratelimit(key='ip', rate='30/m', block=True)
@require_http_methods(['GET'])
def api_sl_active_runs(request):
    """
    GET /api/soulslike/runs/active/
@csrf_exempt
    Header: X-Listener-Key: ql_xxxxx
    Returns active runs - same as /api/listener/runs/ but also includes
    full status snapshot so EldenTracker can sync state on launch.
    """
    key = request.headers.get('X-Listener-Key', '').strip()
    if not key or not key.startswith('ql_'):
        return JsonResponse({'error': 'Missing or invalid API key'}, status=401)

    with get_db_session() as db:
        user = db.execute(text(
            "SELECT id, username FROM web_users WHERE listener_api_key=:key "
            "AND is_banned=0 AND is_disabled=0"
        ), {'key': hash_listener_secret(key)}).fetchone()
        if not user:
            return JsonResponse({'error': 'Invalid API key'}, status=401)

        uid, username = user
        runs = db.execute(text("""
            SELECT session_token, build_name, game, game_mode, started_at,
                   death_count, rage_pct, rage_name, hollow_streak,
                   total_survival_sec, longest_life_sec, listener_session_sec,
                   last_attempted_boss, is_paused, session_paused_at,
                   timing_mode, app_session_sec, app_streak_sec
            FROM sl_collection_sessions
            WHERE user_id=:uid AND ended_at IS NULL
              AND COALESCE(is_archived, 0) != 2
            ORDER BY started_at DESC LIMIT 10
        """), {'uid': uid}).fetchall()

        deleted_rows = db.execute(text("""
            SELECT session_token, COALESCE(game_stopped_at, ended_at, 0)
            FROM sl_collection_sessions
            WHERE user_id=:uid AND COALESCE(is_archived, 0)=2
            ORDER BY COALESCE(game_stopped_at, ended_at, started_at) DESC
        """), {'uid': uid}).fetchall()

        run_list = []
        for r in runs:
            tok = r[0]
            # Boss state
            boss_rows = db.execute(text(
                "SELECT boss_key, is_defeated FROM sl_session_bosses WHERE session_id=("
                "SELECT id FROM sl_collection_sessions WHERE session_token=:tok)"
            ), {'tok': tok}).fetchall()
            defeated_keys = [b[0] for b in boss_rows if b[1]]

            BASE = 'https://questlog.casual-heroes.com'
            run_list.append({
                'token':          tok,
                'build_name':     r[1],
                'journey_name':   r[1],
                'game':           r[2],
                'game_mode':      r[3] or 'vanilla',
                'started_at':     r[4],
                'deaths':         r[5] or 0,
                'rage_pct':       r[6] or 0,
                'rage_name':      r[7] or "Maiden's Grace",
                'hollow_streak':  r[8] or 0,
                'survival_sec':   r[9] or 0,
                'longest_life':   r[10] or 0,
                'session_sec':    max(r[11] or 0, r[16] or 0),
                'last_boss':      r[12] or '',
                'is_paused':      bool(r[13]),
                'paused_at':      r[14],
                'session_state':  'paused' if r[13] else 'active',
                'timing_mode':    r[15] or 'listener',
                'app_session_sec': r[16] or 0,
                'app_streak_sec': r[17] or 0,
                'defeated_bosses': defeated_keys,
                # Web tracker + all overlay URLs ready to paste into OBS/Meld
                'web_tracker':        f'{BASE}/soulslike/runs/{tok}/',
                'overlay_combined':   f'{BASE}/soulslike/overlay/{tok}/combined/',
                'overlay_mortality':  f'{BASE}/soulslike/overlay/{tok}/mortality/',
                'overlay_deaths':     f'{BASE}/soulslike/overlay/{tok}/deaths/',
                'overlay_hollow':     f'{BASE}/soulslike/overlay/{tok}/hollow/',
                'overlay_collection': f'{BASE}/soulslike/overlay/{tok}/collection/',
            })

    return JsonResponse({
        'ok': True,
        'username': username,
        'runs': run_list,
        'deleted_runs': [
            {'token': row[0], 'deleted_at': int(row[1] or 0)}
            for row in deleted_rows
        ],
    })


@csrf_exempt
@ratelimit(key='ip', rate='30/m', block=True)
@require_http_methods(['POST'])
def api_sl_stop_session(request, token):
    """
    POST /api/soulslike/session/<token>/stop-session/
    Stops the current gaming session - resets session timers and session death count
    WITHOUT resetting total deaths, bosses, or items. Use when you close the game
    mid-run and want a clean slate for the next gaming session.
    """
    now = int(time.time())
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        row = db.execute(text(
            "SELECT id, death_count, timing_mode, session_start_ts "
            "FROM sl_collection_sessions "
            "WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL"
        ), {'tok': token, 'uid': uid}).fetchone()
        if not row:
            return JsonResponse({'error': 'Session not found'}, status=404)
        sid, total_deaths, timing_mode, session_start = row
        manual_elapsed = (
            max(0, now - session_start)
            if timing_mode == 'manual' and session_start else 0
        )

        play_session_id, _ = close_play_session(
            db,
            run_id=sid,
            user_id=uid,
            ended_at=now,
            status='completed',
            extra_tracked_seconds=manual_elapsed,
            tracking_health='complete',
        )

        db.execute(text("""
            UPDATE sl_collection_sessions SET
                session_death_count    = 0,
                session_death_baseline = :tdeath,
                session_start_ts       = NULL,
                current_life_start     = NULL,
                total_survival_sec     = 0,
                listener_session_sec   = 0,
                lifetime_playtime_sec  = COALESCE(lifetime_playtime_sec, 0) + :manual_elapsed,
                listener_game_running  = 0,
                game_stopped_at        = NULL,
                app_session_sec        = 0,
                app_streak_sec         = 0,
                app_longest_sec        = 0,
                last_attempted_boss    = NULL,
                last_attempted_boss_key = NULL,
                timing_mode            = 'listener',
                is_paused              = 0,
                session_paused_at      = NULL
            WHERE id=:sid
        """), {
            'now': now, 'tdeath': total_deaths or 0, 'sid': sid,
            'manual_elapsed': manual_elapsed,
        })
        db.commit()

    sse_publish(token, {
        'event': 'session_stopped',
        'session_deaths': 0,
        'play_session_id': play_session_id,
        'total_survival': 0,
        'session_sec': 0,
        'message': 'Session stopped - timers reset. Total deaths and boss progress kept.',
    })
    return JsonResponse({
        'ok': True,
        'message': 'Session stopped',
        'timing_mode': 'listener',
        'session_started': False,
        'session_deaths': 0,
        'play_session_id': play_session_id,
    })


# ── Set boss focus (for Listener death attribution) ──────────────────────────

@web_login_required
@require_http_methods(['POST'])
def api_sl_manual_start(request, token):
    """
    POST /api/soulslike/session/<token>/manual-start/
    Starts a web-only session. The server timestamps are authoritative and the
    browser renders smoothly between status polls.
    """
    uid = request.web_user.id
    now = int(time.time())
    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        # Get current death_count to set as baseline for this session
        row = db.execute(text(
            "SELECT id, death_count, timing_mode, session_start_ts, session_death_count, "
            "       is_paused, game_mode "
            "FROM sl_collection_sessions "
            "WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL"
        ), {'tok': token, 'uid': uid}).fetchone()
        if not row:
            return JsonResponse({'error': 'Session not found'}, status=404)
        (sid, baseline, current_mode, current_start, current_session_deaths,
         is_paused, game_mode) = row
        if is_paused:
            return JsonResponse({
                'error': 'Session is paused. Resume it instead of starting a new session.',
                'code': 'session_paused',
                'is_paused': True,
            }, status=409)
        play_session_id, _ = open_play_session(
            db,
            run_id=sid,
            user_id=uid,
            game_mode=game_mode or 'vanilla',
            source='manual',
            started_at=current_start or now,
        )
        # A reload or double-click must not restart an already-running manual
        # clock or silently reset its session death count.
        if current_mode == 'manual' and current_start:
            return JsonResponse({
                'ok': True,
                'already_started': True,
                'session_start_ts': current_start,
                'session_deaths': current_session_deaths or 0,
                'timing_mode': 'manual',
                'session_started': True,
                'play_session_id': play_session_id,
            })
        db.execute(text(
            "UPDATE sl_collection_sessions SET timing_mode='manual', "
            "session_start_ts=:now, "
            "current_life_start=:now, "
            "session_death_count=0, session_death_baseline=:baseline, "
            "listener_last_ping=NULL, listener_session_sec=0, "
            "listener_game_running=0, game_stopped_at=NULL, "
            "app_session_sec=0, app_streak_sec=0, app_longest_sec=0, "
            "is_paused=0, session_paused_at=NULL "
            "WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL"
        ), {'tok': token, 'uid': uid, 'now': now, 'baseline': baseline})
        db.commit()
    return JsonResponse({
        'ok': True,
        'already_started': False,
        'session_start_ts': now,
        'session_deaths': 0,
        'timing_mode': 'manual',
        'session_started': True,
        'play_session_id': play_session_id,
    })


@csrf_exempt
@ratelimit(key='ip', rate='60/m', block=True)
@require_http_methods(['POST'])
def api_sl_pause_session(request, token):
    """Pause one sitting without resetting its deaths, clocks, or run progress."""
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)
    now = int(time.time())
    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        row = db.execute(text("""
            SELECT id, timing_mode, session_start_ts, current_life_start,
                   listener_game_running, listener_session_sec,
                   app_session_sec, app_streak_sec, longest_life_sec, is_paused,
                   lifetime_playtime_sec
            FROM sl_collection_sessions
            WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL
            FOR UPDATE
        """), {'tok': token, 'uid': uid}).fetchone()
        if not row:
            return JsonResponse({'error': 'Session not found'}, status=404)
        (sid, timing_mode, session_start, life_start, game_running,
         listener_sec, app_session_sec, app_streak_sec, longest_life,
         is_paused, lifetime_playtime_sec) = row
        if is_paused:
            preserved_session_sec = max(
                listener_sec or 0, app_session_sec or 0,
            )
            preserved_streak_sec = app_streak_sec or 0
            preserved_run_sec = int(lifetime_playtime_sec or 0)
            return JsonResponse({
                'ok': True, 'already_paused': True,
                'session_state': 'paused', 'is_paused': True,
                'timer_command': 'hold',
                'session_sec': preserved_session_sec,
                'streak_sec': preserved_streak_sec,
                'run_duration_sec': preserved_run_sec,
                'lifetime_playtime_sec': preserved_run_sec,
                'timer_rebase': {
                    'session_sec': preserved_session_sec,
                    'streak_sec': preserved_streak_sec,
                    'run_duration_sec': preserved_run_sec,
                    'lifetime_playtime_sec': preserved_run_sec,
                },
            })

        manual_running = timing_mode == 'manual' and bool(session_start)
        listener_running = bool(game_running)
        if not manual_running and not listener_running:
            return JsonResponse({
                'error': 'Session is not currently running',
                'code': 'session_not_running',
            }, status=409)

        manual_elapsed = max(0, now - session_start) if manual_running else 0
        life_elapsed = max(0, now - life_start) if manual_running and life_start else 0
        session_sec = max(listener_sec or 0, app_session_sec or 0) + manual_elapsed
        streak_sec = (app_streak_sec or 0) + life_elapsed
        run_duration_sec = int(lifetime_playtime_sec or 0) + manual_elapsed
        db.execute(text("""
            UPDATE sl_collection_sessions SET
                is_paused=1, session_paused_at=:now,
                listener_game_running=0, game_stopped_at=NULL,
                listener_session_sec=:session_sec,
                app_session_sec=:session_sec,
                app_streak_sec=:streak_sec,
                longest_life_sec=GREATEST(COALESCE(longest_life_sec,0), :streak_sec),
                lifetime_playtime_sec=COALESCE(lifetime_playtime_sec,0)+:manual_elapsed,
                total_survival_sec=COALESCE(total_survival_sec,0)+:life_elapsed,
                session_start_ts=NULL, current_life_start=NULL
            WHERE id=:sid
        """), {
            'now': now, 'session_sec': session_sec, 'streak_sec': streak_sec,
            'manual_elapsed': manual_elapsed, 'life_elapsed': life_elapsed,
            'sid': sid,
        })
        db.commit()

    result = {
        'ok': True, 'already_paused': False,
        'session_state': 'paused', 'is_paused': True,
        'timing_mode': timing_mode or 'listener',
        'paused_at': now, 'session_sec': session_sec,
        'streak_sec': streak_sec, 'timer_command': 'hold',
        'run_duration_sec': run_duration_sec,
        'lifetime_playtime_sec': run_duration_sec,
        'timer_rebase': {
            'session_sec': session_sec,
            'streak_sec': streak_sec,
            'run_duration_sec': run_duration_sec,
            'lifetime_playtime_sec': run_duration_sec,
        },
    }
    sse_publish(token, {'event': 'session_paused', **result})
    return JsonResponse(result)


@csrf_exempt
@ratelimit(key='ip', rate='60/m', block=True)
@require_http_methods(['POST'])
def api_sl_resume_session(request, token):
    """Resume a paused sitting from its preserved canonical timer values."""
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)
    now = int(time.time())
    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        row = db.execute(text("""
            SELECT id, timing_mode, is_paused, listener_session_sec,
                   app_session_sec, app_streak_sec, lifetime_playtime_sec
            FROM sl_collection_sessions
            WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL
            FOR UPDATE
        """), {'tok': token, 'uid': uid}).fetchone()
        if not row:
            return JsonResponse({'error': 'Session not found'}, status=404)
        (sid, timing_mode, is_paused, listener_sec, app_session_sec,
         app_streak_sec, lifetime_playtime_sec) = row
        if not is_paused:
            running_session_sec = max(
                listener_sec or 0, app_session_sec or 0,
            )
            running_streak_sec = app_streak_sec or 0
            running_run_sec = int(lifetime_playtime_sec or 0)
            return JsonResponse({
                'ok': True, 'already_running': True,
                'session_state': 'running', 'is_paused': False,
                'timing_mode': timing_mode or 'listener',
                'timer_command': 'resume',
                'session_sec': running_session_sec,
                'streak_sec': running_streak_sec,
                'run_duration_sec': running_run_sec,
                'lifetime_playtime_sec': running_run_sec,
                'timer_rebase': {
                    'session_sec': running_session_sec,
                    'streak_sec': running_streak_sec,
                    'run_duration_sec': running_run_sec,
                    'lifetime_playtime_sec': running_run_sec,
                },
            })

        manual = timing_mode == 'manual'
        db.execute(text("""
            UPDATE sl_collection_sessions SET
                is_paused=0, session_paused_at=NULL,
                session_start_ts=:start_ts, current_life_start=:life_ts,
                listener_game_running=0, game_stopped_at=NULL,
                listener_last_ping=:listener_ping
            WHERE id=:sid
        """), {
            'start_ts': now if manual else None,
            'life_ts': now if manual else None,
            'listener_ping': None if manual else now,
            'sid': sid,
        })
        db.commit()

    session_sec = max(listener_sec or 0, app_session_sec or 0)
    result = {
        'ok': True, 'already_running': False,
        'session_state': 'running' if manual else 'waiting_for_app',
        'is_paused': False, 'timing_mode': timing_mode or 'listener',
        'session_start_ts': now if manual else None,
        'session_sec': session_sec,
        'streak_sec': app_streak_sec or 0,
        'run_duration_sec': int(lifetime_playtime_sec or 0),
        'lifetime_playtime_sec': int(lifetime_playtime_sec or 0),
        # Desktop must rebase its local absolute timers to these values before
        # sending its next heartbeat so paused wall-clock time is never counted.
        'timer_command': 'resume',
        'timer_rebase': {
            'session_sec': session_sec,
            'streak_sec': app_streak_sec or 0,
            'run_duration_sec': int(lifetime_playtime_sec or 0),
            'lifetime_playtime_sec': int(lifetime_playtime_sec or 0),
        },
    }
    sse_publish(token, {'event': 'session_resumed', **result})
    return JsonResponse(result)


@csrf_exempt
@ratelimit(key='user_or_ip', rate='20/m', block=True)
@ratelimit(key=lambda g, r: r.resolver_match.kwargs.get('token', 'anon'), rate='10/m', block=True)
@require_http_methods(['POST'])
def api_sl_test_hollow(request, token):
    """
    POST /api/soulslike/session/<token>/test-hollow/
    Owner only. Temporarily sets rage to 100 (HOLLOW) in DB so the polling
    overlay picks it up. Auto-reverts after 5 seconds.
    """
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        session = db.execute(text(
            "SELECT id, rage_pct, rage_name, hollow_streak FROM sl_collection_sessions "
            "WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL"
        ), {'tok': token, 'uid': uid}).fetchone()
        if not session:
            return JsonResponse({'error': 'Session not found'}, status=404)
        sid              = session[0]
        orig_rage_pct    = session[1] or 0
        orig_rage_name   = session[2] or "Maiden's Grace"
        hollow_streak    = session[3] or 0

        # Set to HOLLOW so next poll picks it up
        db.execute(text(
            "UPDATE sl_collection_sessions SET rage_pct=100, rage_name='HOLLOW', "
            "hollow_entered_at=COALESCE(hollow_entered_at, :now) WHERE id=:sid"
        ), {'sid': sid, 'now': int(time.time())})
        db.commit()

    # Revert after 5 seconds in background thread
    import threading
    def revert():
        import time as _t
        _t.sleep(5)
        try:
            with get_db_session() as _db:
                _db.execute(text(
                    "UPDATE sl_collection_sessions SET rage_pct=:pct, rage_name=:name, "
                    "hollow_entered_at=NULL WHERE id=:sid"
                ), {'pct': orig_rage_pct, 'name': orig_rage_name, 'sid': sid})
                _db.commit()
        except Exception as e:
            logger.error("test_hollow revert failed sid=%s: %s", sid, e)
    threading.Thread(target=revert, daemon=True).start()

    return JsonResponse({'ok': True, 'message': 'Test hollow active for 5 seconds - check your overlay'})


@csrf_exempt
@ratelimit(key='ip', rate='60/m', block=True)
@require_http_methods(['POST'])
def api_sl_set_focus(request, token):
    """
    POST /api/soulslike/session/<token>/set-focus/
    Body: { "boss_name": "Malenia", "boss_key": "Malenia (Haligtree)" }  (empty to clear)
    Sets last_attempted_boss[_key] so Listener deaths get the right label AND the right
    per-location attribution (boss_key disambiguates same-named bosses at different locations).
    A name-only request is accepted only when it identifies one encounter.
    """
    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    boss_name = _boss_identifier(data.get('boss_name', '')) or None
    boss_key  = _boss_identifier(data.get('boss_key', '')) or None
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        session = db.execute(text(
            "SELECT id, game, game_mode FROM sl_collection_sessions "
            "WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL"
        ), {'tok': token, 'uid': uid}).fetchone()
        if not session:
            return JsonResponse({'error': 'Session not found'}, status=404)
        sid, session_game, session_mode = session

        if boss_key:
            canonical_boss = db.execute(text(
                "SELECT boss_name FROM sl_session_bosses "
                "WHERE session_id=:sid AND boss_key=:key"
            ), {'sid': sid, 'key': boss_key}).fetchone()
            if not canonical_boss:
                # The live registry can gain or correct encounters after a run
                # begins. The run page renders that current registry, so seed
                # a valid missing encounter on demand instead of returning a
                # misleading 404 for an older active run.
                game, game_mode = _normalize_session_game(
                    session_game, session_mode,
                )
                registry_boss = next((
                    row for row in _session_boss_rows(db, game, game_mode)
                    if row[0] == boss_key
                ), None)
                if registry_boss:
                    db.execute(text("""
                        INSERT IGNORE INTO sl_session_bosses
                            (session_id, boss_key, boss_name, location, region,
                             tier, game, game_mode)
                        VALUES (:sid, :key, :name, :loc, :region, :tier,
                                :game, :game_mode)
                    """), {
                        'sid': sid,
                        'key': registry_boss[0],
                        'name': registry_boss[1],
                        'loc': registry_boss[2],
                        'region': registry_boss[3],
                        'tier': registry_boss[4],
                        'game': game,
                        'game_mode': game_mode,
                    })
                    canonical_boss = (registry_boss[1],)
            if not canonical_boss:
                return JsonResponse({'error': 'Boss encounter not found'}, status=404)
            boss_name = canonical_boss[0]
        elif boss_name:
            matches = db.execute(text(
                "SELECT boss_key FROM sl_session_bosses "
                "WHERE session_id=:sid AND boss_name=:name"
            ), {'sid': sid, 'name': boss_name}).fetchall()
            if len(matches) > 1:
                return JsonResponse({
                    'error': 'Choose the boss location before tracking this encounter.',
                    'code': 'ambiguous_boss_name',
                }, status=409)
            if not matches:
                return JsonResponse({'error': 'Boss encounter not found'}, status=404)
            boss_key = matches[0][0]

        result = db.execute(text(
            "UPDATE sl_collection_sessions SET last_attempted_boss=:name, "
            "last_attempted_boss_key=:key "
            "WHERE id=:sid"
        ), {'name': boss_name, 'key': boss_key, 'sid': sid})
        db.commit()
    # Push to web tracker immediately so Fighting banner appears instantly
    sse_publish(token, {
        'event':      'focus',
        'boss_name':  boss_name or '',
        'boss_key':   boss_key or '',
        'fighting':   bool(boss_name),
    })
    response = JsonResponse({
        'ok': True,
        'focused_boss': boss_name or '',
        'focused_boss_key': boss_key or '',
        'fighting': bool(boss_name and boss_key),
        'server_time_ms': int(time.time() * 1000),
    })
    response['Access-Control-Allow-Origin'] = '*'
    return response


# ── Boss seed (backfill old sessions that predate unified run type) ───────────

@csrf_exempt
@ratelimit(key='ip', rate='30/m', block=True)
@require_http_methods(['POST'])
def api_sl_seed_bosses(request, token):
    """
    POST /api/soulslike/session/<token>/seed-bosses/
    Add any registry encounters missing from this active run.

    INSERT IGNORE preserves every existing clear and death relationship while
    allowing older runs to learn about bosses added to the registry later.
    """
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    now = int(time.time())
    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        session = db.execute(text(
            "SELECT id, game, game_mode FROM sl_collection_sessions "
            "WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL"
        ), {'tok': token, 'uid': uid}).fetchone()
        if not session:
            return JsonResponse({'error': 'Session not found'}, status=404)
        sid, game, game_mode = session
        existing_before = db.execute(text(
            "SELECT COUNT(*) FROM sl_session_bosses WHERE session_id=:sid"
        ), {'sid': sid}).scalar() or 0
        # Normalize game/mode for old sessions while preserving NRFTW runs.
        g, gm = _normalize_session_game(game, game_mode)
        boss_rows = _session_boss_rows(db, g, gm)
        for b in boss_rows:
            db.execute(text("""
                INSERT IGNORE INTO sl_session_bosses
                    (session_id, boss_key, boss_name, location, region, tier, game, game_mode)
                VALUES (:sid, :key, :name, :loc, :region, :tier, :g, :gm)
            """), {'sid': sid, 'key': b[0], 'name': b[1], 'loc': b[2],
                   'region': b[3], 'tier': b[4], 'g': g, 'gm': gm})
        existing_after = db.execute(text(
            "SELECT COUNT(*) FROM sl_session_bosses WHERE session_id=:sid"
        ), {'sid': sid}).scalar() or 0
        db.commit()
    response = JsonResponse({
        'ok': True,
        'seeded': max(0, existing_after - existing_before),
        'already': existing_before,
        'total': existing_after,
    })
    response['Access-Control-Allow-Origin'] = '*'
    return response


# ── Boss mark / unmark ────────────────────────────────────────────────────────

@csrf_exempt
@ratelimit(key='ip', rate='120/m', block=True)
@require_http_methods(['POST'])
def api_sl_boss_mark(request, token):
    """POST /api/soulslike/session/<token>/boss/mark/ - mark boss defeated + decay rage. Owner only."""
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    boss_key = canonical_boss_key(_boss_identifier(data.get('boss_key', '')))
    if not boss_key:
        return JsonResponse({'error': 'boss_key required'}, status=400)

    now = int(time.time())
    is_listener_request = bool(
        request.headers.get('X-Listener-Key', '').strip()
    )

    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        session = db.execute(text("""
            SELECT id, rage_pct, hollow_streak, time_in_hollow_sec,
                   hollow_entered_at
            FROM sl_collection_sessions
            WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL
            FOR UPDATE
        """), {'tok': token, 'uid': uid}).fetchone()
        if not session:
            return JsonResponse({'error': 'Session not found'}, status=404)

        (sid, rage_pct, hollow_streak, time_in_hollow, hollow_entered) = session

        # Get boss tier from session bosses, or seed on-demand from registry
        boss = db.execute(text(
            "SELECT tier, is_defeated, boss_name FROM sl_session_bosses "
            "WHERE session_id=:sid AND boss_key=:key"
        ), {'sid': sid, 'key': boss_key}).fetchone()
        if not boss:
            # Boss not in session yet - look up in registry and seed it
            session_meta = db.execute(text(
                "SELECT game, game_mode FROM sl_collection_sessions WHERE id=:sid"
            ), {'sid': sid}).fetchone()
            if session_meta:
                g = session_meta[0] or 'elden_ring'
                gm = session_meta[1] or 'vanilla'
                reg_boss = db.execute(text(
                    "SELECT boss_name, location, region, tier FROM sl_boss_registry "
                    "WHERE game=:g AND game_mode=:gm AND boss_key=:key LIMIT 1"
                ), {'g': g, 'gm': gm, 'key': boss_key}).fetchone()
                seed_game, seed_mode = g, gm
                if not reg_boss:
                    # Try with normalized game (old sessions stored game='err')
                    gm2 = 'err' if g == 'err' else gm
                    g2  = 'elden_ring'
                    reg_boss = db.execute(text(
                        "SELECT boss_name, location, region, tier FROM sl_boss_registry "
                        "WHERE game=:g AND game_mode=:gm AND boss_key=:key LIMIT 1"
                    ), {'g': g2, 'gm': gm2, 'key': boss_key}).fetchone()
                    seed_game, seed_mode = g2, gm2
                if not reg_boss:
                    extra = find_supplemental_boss(g, gm, boss_key)
                    if extra:
                        reg_boss = (
                            extra['name'], extra['location'], extra['region'],
                            extra['tier'],
                        )
                        seed_game, seed_mode = 'elden_ring', 'err'
                if reg_boss:
                    db.execute(text("""
                        INSERT IGNORE INTO sl_session_bosses
                            (session_id, boss_key, boss_name, location, region, tier, game, game_mode)
                        VALUES (:sid, :key, :name, :loc, :region, :tier, :g, :gm)
                    """), {'sid': sid, 'key': boss_key, 'name': reg_boss[0],
                           'loc': reg_boss[1], 'region': reg_boss[2], 'tier': reg_boss[3],
                           'g': seed_game, 'gm': seed_mode})
                    boss = (reg_boss[3], False, reg_boss[0])
            if not boss:
                return JsonResponse({'error': 'Boss not found in registry'}, status=404)
        if boss[1]:
            current_rage = rage_pct or 0
            normalized_tier = _normalize_rage_tier(boss[0])
            logger.info(
                "sl_boss_mark replay uid=%s sid=%s boss=%r tier=%s "
                "rage=%s hollow=%s",
                uid, sid, boss_key, normalized_tier,
                current_rage, hollow_streak or 0,
            )
            return JsonResponse({
                'ok': True,
                'already_defeated': True,
                'boss_newly_defeated': False,
                'boss_key': boss_key,
                'tier': normalized_tier,
                'recovery_units': 0,
                'rage_pct': current_rage,
                'rage_name': _rage_name(current_rage),
                'is_hollow': current_rage >= 100,
                'hollow_streak': hollow_streak or 0,
            })

        tier      = _normalize_rage_tier(boss[0])
        boss_name = boss[2] if len(boss) > 2 else boss_key

        # Track last attempted boss so Listener deaths get labelled correctly
        db.execute(text(
            "UPDATE sl_collection_sessions "
            "SET last_attempted_boss=:name, last_attempted_boss_key=:key "
            "WHERE id=:sid"
        ), {'name': boss_name, 'key': boss_key, 'sid': sid})

        # The session row is locked above, so this sequence is safe from two
        # simultaneous marks. Keep it separate from defeated_at: imported or
        # late-detected save flags may have an observation time that does not
        # reflect the player's actual boss order.
        next_display_order = db.execute(text(
            "SELECT COALESCE(MAX(display_order), 0) + 1 "
            "FROM sl_session_bosses WHERE session_id=:sid"
        ), {'sid': sid}).scalar() or 1

        # Mark defeated - only if not already defeated (prevents race-condition double-count)
        mark_result = db.execute(text(
            "UPDATE sl_session_bosses SET is_defeated=1, "
            "defeated_at=CASE WHEN :preserve_order=1 "
            "THEN COALESCE(defeated_at, :ts) ELSE :ts END, "
            "display_order=CASE WHEN :preserve_order=1 "
            "THEN COALESCE(display_order, :display_order) ELSE :display_order END "
            "WHERE session_id=:sid AND boss_key=:key AND is_defeated=0"
        ), {
            'ts': now, 'display_order': next_display_order,
            'preserve_order': 1 if is_listener_request else 0,
            'sid': sid, 'key': boss_key,
        })
        boss_newly_defeated = mark_result.rowcount > 0
        if not boss_newly_defeated:
            current_rage = rage_pct or 0
            logger.info(
                "sl_boss_mark concurrent_replay uid=%s sid=%s boss=%r tier=%s "
                "rage=%s hollow=%s",
                uid, sid, boss_key, tier, current_rage, hollow_streak or 0,
            )
            return JsonResponse({
                'ok': True,
                'already_defeated': True,
                'boss_newly_defeated': False,
                'boss_key': boss_key,
                'tier': tier,
                'recovery_units': 0,
                'rage_pct': current_rage,
                'rage_name': _rage_name(current_rage),
                'is_hollow': current_rage >= 100,
                'hollow_streak': hollow_streak or 0,
            })

        # ── Hardcore: add points only if boss was just now defeated (not already) ──
        if boss_newly_defeated:
            hc_pts = HC_POINTS.get(tier, 10)
            is_hc = db.execute(text(
                "SELECT is_hardcore FROM sl_collection_sessions WHERE id=:sid"
            ), {'sid': sid}).scalar() or 0
            if is_hc:
                db.execute(text(
                    "UPDATE sl_collection_sessions SET hc_score=hc_score+:pts WHERE id=:sid"
                ), {'pts': hc_pts, 'sid': sid})

        # Defeats recover Fury debt by tier. Excess Hollow stacks are consumed
        # first; once they are gone, subsequent kills lower the visible bar.
        old_rage = rage_pct or 0
        was_hollow = old_rage >= 100

        # Track boss kills while hollow (for "From Hollow, Rising" leaderboard)
        if was_hollow:
            db.execute(text(
                "UPDATE sl_collection_sessions "
                "SET hollow_boss_kills=COALESCE(hollow_boss_kills, 0)+1 "
                "WHERE id=:sid"
            ), {'sid': sid})

        recovered = _boss_fury_recovery(old_rage, hollow_streak, tier)
        recovery_units = recovered['recovery_units']
        new_rage = recovered['rage_pct']
        new_hollow_streak = recovered['hollow_streak']

        now_hollow = new_rage >= 100
        new_time_in_hollow = time_in_hollow or 0

        # If leaving hollow state, accumulate hollow time
        if was_hollow and not now_hollow and hollow_entered:
            new_time_in_hollow += max(0, now - hollow_entered)

        rage_name = _rage_name(new_rage)

        db.execute(text("""
            UPDATE sl_collection_sessions SET
                rage_pct             = :rage,
                rage_name            = :rage_name,
                hollow_streak        = :hollow_streak,
                time_in_hollow_sec   = :time_hollow,
                hollow_entered_at    = :hollow_entered,
                last_attempted_boss  = NULL,
                last_attempted_boss_key = NULL
            WHERE id = :sid
        """), {
            'rage': new_rage, 'rage_name': rage_name,
            'hollow_streak': new_hollow_streak,
            'time_hollow': new_time_in_hollow,
            'hollow_entered': None if not now_hollow else hollow_entered,
            'sid': sid,
        })
        db.commit()
        logger.info(
            "sl_boss_mark recovered uid=%s sid=%s boss=%r tier=%s units=%s "
            "rage=%s->%s hollow=%s->%s",
            uid, sid, boss_key, tier, recovery_units,
            old_rage, new_rage, hollow_streak or 0, new_hollow_streak,
        )

    # Push boss defeat + rage change to web instantly
    sse_publish(token, {
        'event':       'boss',
        'boss_key':    boss_key,
        'defeated':    True,
        'boss_newly_defeated': True,
        'tier':         tier,
        'recovery_units': recovery_units,
        'rage_pct':    new_rage,
        'rage_name':   rage_name,
        'is_hollow':   now_hollow,
        'hollow_streak': new_hollow_streak,
        'left_hollow': (was_hollow and not now_hollow),
        'focus':       '',  # clear fighting banner on defeat
    })

    return JsonResponse({
        'ok': True,
        'already_defeated': False,
        'boss_newly_defeated': True,
        'boss_key':  boss_key,
        'tier':      tier,
        'recovery_units': recovery_units,
        'rage_pct':  new_rage,
        'rage_name': rage_name,
        'is_hollow': now_hollow,
        'hollow_streak': new_hollow_streak,
        'left_hollow': (was_hollow and not now_hollow),
    })


@csrf_exempt
@ratelimit(key='ip', rate='120/m', block=True)
@require_http_methods(['POST'])
def api_sl_boss_unmark(request, token):
    """POST /api/soulslike/session/<token>/boss/unmark/ - unmark boss (undo). Owner only."""
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    boss_key = canonical_boss_key(_boss_identifier(data.get('boss_key', '')))
    if not boss_key:
        return JsonResponse({'error': 'boss_key required'}, status=400)

    is_listener_request = bool(
        request.headers.get('X-Listener-Key', '').strip()
    )

    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        session = db.execute(text(
            "SELECT id FROM sl_collection_sessions WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL"
        ), {'tok': token, 'uid': uid}).fetchone()
        if not session:
            return JsonResponse({'error': 'Session not found'}, status=404)

        sid = session[0]
        # Get boss name to update last_attempted
        brow = db.execute(text(
            "SELECT boss_name FROM sl_session_bosses WHERE session_id=:sid AND boss_key=:key"
        ), {'sid': sid, 'key': boss_key}).fetchone()
        if brow:
            db.execute(text(
                "UPDATE sl_collection_sessions "
                "SET last_attempted_boss=:name, last_attempted_boss_key=:key "
                "WHERE id=:sid"
            ), {'name': brow[0], 'key': boss_key, 'sid': sid})
        if is_listener_request:
            # The save scanner may briefly unmark then re-mark a previously
            # defeated flag while reconciling aliases. Preserve its original
            # chronology so a rescan cannot make an old boss look newly killed.
            db.execute(text(
                "UPDATE sl_session_bosses SET is_defeated=0 "
                "WHERE session_id=:sid AND boss_key=:key"
            ), {'sid': sid, 'key': boss_key})
        else:
            # A browser undo is an intentional correction. A later manual mark
            # should therefore become a new event at the end of the sequence.
            db.execute(text(
                "UPDATE sl_session_bosses SET is_defeated=0, defeated_at=NULL, "
                "display_order=NULL "
                "WHERE session_id=:sid AND boss_key=:key"
            ), {'sid': sid, 'key': boss_key})
        db.commit()

    return JsonResponse({'ok': True, 'boss_key': boss_key})


@csrf_exempt
@ratelimit(key='ip', rate='30/m', block=True)
@require_http_methods(['POST'])
def api_sl_boss_clear_deaths(request, token):
    """
    POST /api/soulslike/session/<token>/boss/clear-deaths/
    Body: { "boss_key": "..." }
    Clears the boss attribution (mis-click correction) on death events logged against
    this specific boss - does NOT reduce Total Deaths / session deaths, those still
    happened. Only removes the "this death was against boss X" tag from those events.
    Owner only.
    """
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    boss_key = canonical_boss_key(_boss_identifier(data.get('boss_key', '')))
    if not boss_key:
        return JsonResponse({'error': 'boss_key required'}, status=400)

    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        session = db.execute(text(
            "SELECT id FROM sl_collection_sessions WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL"
        ), {'tok': token, 'uid': uid}).fetchone()
        if not session:
            return JsonResponse({'error': 'Session not found'}, status=404)
        sid = session[0]

        result = db.execute(text(
            "UPDATE sl_death_events SET boss_name=NULL, boss_key=NULL "
            "WHERE session_id=:sid AND boss_key=:key"
        ), {'sid': sid, 'key': boss_key})
        db.commit()

    return JsonResponse({'ok': True, 'boss_key': boss_key, 'cleared': result.rowcount})


# ── Checklist auto-mark (app-driven, from live save file parsing) ────────────

@csrf_exempt
@ratelimit(key='ip', rate='30/m', block=True)
@require_http_methods(['POST'])
def api_sl_checklist_auto_mark(request, token):
    """
    POST /api/soulslike/session/<token>/checklist/auto-mark/
    Body: { "save_item_ids": [1000000, 1030000, ...] }
    App-driven only - marks checklist items as collected based on numeric item IDs
    read from a live save file scan. Resolves against sl_checklist_items.save_item_id.
    IDs with no match are silently skipped (logged, not erred) since the item ID
    reconciliation table is filled in incrementally. Idempotent - safe to call
    repeatedly with overlapping ID lists.
    """
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    save_item_ids = data.get('save_item_ids', [])
    if not isinstance(save_item_ids, list) or not save_item_ids:
        return JsonResponse({'error': 'save_item_ids required'}, status=400)
    save_item_ids = [safe_int(i, None) for i in save_item_ids[:2000]]
    save_item_ids = [i for i in save_item_ids if i is not None]
    if not save_item_ids:
        return JsonResponse({'error': 'No valid save_item_ids'}, status=400)

    now = int(time.time())

    with get_db_session() as db:
        conflict = _native_tracker_conflict(db, token, uid)
        if conflict is not None:
            return conflict
        session = db.execute(text(
            "SELECT id FROM sl_collection_sessions WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL"
        ), {'tok': token, 'uid': uid}).fetchone()
        if not session:
            return JsonResponse({'error': 'Session not found'}, status=404)
        sid = session[0]

        placeholders = ','.join(f':id{i}' for i in range(len(save_item_ids)))
        params = {f'id{i}': v for i, v in enumerate(save_item_ids)}
        matched = db.execute(text(
            f"SELECT id FROM sl_checklist_items WHERE save_item_id IN ({placeholders})"
        ), params).fetchall()
        matched_ids = [m[0] for m in matched]

        newly_marked = 0
        for item_id in matched_ids:
            result = db.execute(text("""
                INSERT INTO sl_run_checklist_status
                    (session_id, checklist_item_id, is_collected, collected_at, collection_method)
                VALUES (:sid, :iid, 1, :now, 'app_auto')
                ON DUPLICATE KEY UPDATE
                    is_collected = 1,
                    collected_at = IF(is_collected = 0, VALUES(collected_at), collected_at),
                    collection_method = IF(is_collected = 0, 'app_auto', collection_method)
            """), {'sid': sid, 'iid': item_id, 'now': now})
            if result.rowcount == 1:  # 1 = fresh insert, 2 = updated existing row
                newly_marked += 1
        db.commit()

    return JsonResponse({
        'ok': True,
        'received': len(save_item_ids),
        'matched': len(matched_ids),
        'newly_marked': newly_marked,
    })


# ── End session ───────────────────────────────────────────────────────────────

@web_login_required
@require_http_methods(['POST'])
def api_sl_session_end(request, token):
    """End the owned Journey using the shared completion transaction."""
    with get_db_session() as db:
        result = end_owned_session(
            db, uid=request.web_user.id, token=token, now=int(time.time()),
            username=getattr(request.web_user, 'username', '') or '',
        )
        if result is None:
            return JsonResponse({'error': 'Session not found or already ended'}, status=404)
        db.commit()
    logger.info('sl_session_end uid=%s play_session_recorded=%s', request.web_user.id,
                bool(result.get('play_session_id')))
    return JsonResponse(result)


def end_owned_session(db, *, uid, token, now, username):
    """Trusted caller supplies owner; never commit before caller authorization.

    Browser and independent Desktop share completion, sitting, build evidence,
    Legacy and tournament behavior. The caller owns transaction/credential checks.
    """
    dialect = getattr(getattr(db, 'bind', None), 'dialect', None)
    lock = ' FOR UPDATE' if dialect and dialect.name != 'sqlite' else ''
    session = db.execute(text("""
        SELECT id, game, game_mode, death_count, session_death_count,
               total_survival_sec, longest_life_sec,
               hollow_streak, time_in_hollow_sec, hollow_entered_at,
               session_start_ts, session_type, rage_pct,
               hollow_boss_kills, reset_count, listener_session_sec, undo_count,
               timing_mode, lifetime_playtime_sec
        FROM sl_collection_sessions
        WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL
    """ + lock), {'tok': token, 'uid': uid}).fetchone()
    if not session:
        return None

    (sid, game, game_mode, deaths, session_deaths, total_surv, longest_life,
     hollow_streak, time_in_hollow, hollow_entered, session_start,
     session_type, rage_pct, hollow_boss_kills, reset_count, session_sec, undo_count,
     timing_mode, lifetime_playtime_sec) = session

    if game == 'ffxiv':
        from questlog_ffxiv_journeys.workspace import control_owned
        return control_owned(db, uid, token, 'end', now=now)

    # Finalize hollow time if still hollow at end
    final_hollow = time_in_hollow or 0
    if (rage_pct or 0) >= 100 and hollow_entered:
        final_hollow += max(0, now - hollow_entered)

    # Session wall clock duration
    session_dur = max(0, now - (session_start or now))
    manual_elapsed = session_dur if timing_mode == 'manual' and session_start else 0
    final_session_sec = (
        (session_sec or 0) + manual_elapsed
        if timing_mode == 'manual' else (session_sec or session_dur)
    )
    final_lifetime_playtime = (lifetime_playtime_sec or 0) + manual_elapsed

    # Final survival = accumulated + current life if never tracked
    final_surv = total_surv or 0

    # Boss count
    bosses_def = db.execute(text(
        "SELECT COUNT(*) FROM sl_session_bosses WHERE session_id=:sid AND is_defeated=1"
    ), {'sid': sid}).scalar() or 0

    # Deaths per Boss (stored in true_death_rate column) - only boss-focused deaths count
    boss_deaths = db.execute(text(
        "SELECT COUNT(*) FROM sl_death_events WHERE session_id=:sid AND boss_name IS NOT NULL"
    ), {'sid': sid}).scalar() or 0
    death_rate = round(boss_deaths / bosses_def, 1) if bosses_def >= 1 else 0.0

    hardest_boss = db.execute(text("""
        SELECT
            sb.boss_name,
            sb.boss_key,
            COUNT(*) AS death_count
        FROM sl_death_events de
        JOIN sl_session_bosses sb
          ON sb.session_id=de.session_id
         AND sb.is_defeated=1
         AND (
              (
                  NULLIF(de.boss_key, '') IS NOT NULL
                  AND BINARY de.boss_key=BINARY sb.boss_key
              )
              OR (
                  NULLIF(de.boss_key, '') IS NULL
                  AND BINARY de.boss_name=BINARY sb.boss_name
                  AND (
                      SELECT COUNT(*)
                      FROM sl_session_bosses unique_boss
                      WHERE unique_boss.session_id=sb.session_id
                        AND unique_boss.is_defeated=1
                        AND BINARY unique_boss.boss_name=BINARY sb.boss_name
                  )=1
              )
         )
        WHERE de.session_id=:sid
        GROUP BY sb.boss_key, sb.boss_name
        ORDER BY death_count DESC, MAX(sb.defeated_at) DESC
        LIMIT 1
    """), {'sid': sid}).mappings().first()

    # HC: check if completed (all bosses, 0 deaths) and calculate final score
    is_hc = db.execute(text(
        "SELECT is_hardcore, hc_score, hc_completed FROM sl_collection_sessions WHERE id=:sid"
    ), {'sid': sid}).fetchone()
    is_hardcore_run = bool(is_hc and is_hc[0])
    hc_score_val = (is_hc[1] or 0) if is_hc else 0
    hc_completed_val = bool(is_hc and is_hc[2]) if is_hc else False

    if is_hardcore_run:
        # Add item points
        items_pts = (db.execute(text(
            "SELECT COUNT(*) FROM sl_collection_item_status "
            "WHERE session_id=:sid AND is_collected=1"
        ), {'sid': sid}).scalar() or 0) * HC_ITEM_POINTS
        hc_score_val += items_pts
        # Check for deathless completion bonus
        bosses_total = db.execute(text(
            "SELECT COUNT(*) FROM sl_session_bosses WHERE session_id=:sid"
        ), {'sid': sid}).scalar() or 0
        if (deaths or 0) == 0 and bosses_def == bosses_total and bosses_total > 0:
            hc_completed_val = True
            hc_score_val = int(hc_score_val * HC_COMPLETION_MULT)
            db.execute(text(
                "UPDATE sl_collection_sessions SET hc_completed=1, hc_score=:s WHERE id=:sid"
            ), {'s': hc_score_val, 'sid': sid})

    play_session_id, _ = close_play_session(
        db,
        run_id=sid,
        user_id=uid,
        ended_at=now,
        status='run_ended',
        extra_tracked_seconds=manual_elapsed,
        survival_seconds=final_surv,
        longest_life_seconds=longest_life or 0,
        tracking_health='complete',
    )

    db.execute(text(
        "UPDATE sl_collection_sessions SET ended_at=:ts, time_in_hollow_sec=:tih, "
        "listener_session_sec=:session_sec, lifetime_playtime_sec=:lifetime_sec, "
        "is_paused=0, session_paused_at=NULL "
        "WHERE id=:sid"
    ), {
        'ts': now, 'tih': final_hollow, 'sid': sid,
        'session_sec': final_session_sec,
        'lifetime_sec': final_lifetime_playtime,
    })

    close_active_run_build_segment(
        db,
        session_id=sid,
        ended_at=now,
        death_count=deaths,
        listener_seconds=final_lifetime_playtime,
        bosses_defeated=bosses_def,
    )

    completed_run = db.execute(text("""
        SELECT session_token, user_id, build_name, game, game_mode,
               death_count, is_public, ended_at
        FROM sl_collection_sessions WHERE id=:sid
    """), {'sid': sid}).mappings().first()
    if completed_run:
        from .legacy_history import record_legacy_history
        run_game_name = (
            'Elden Ring Reforged'
            if completed_run['game_mode'] == 'err'
            else (completed_run['game'] or 'SoulsLike')
        )
        record_legacy_history(
            db,
            user_id=completed_run['user_id'],
            record_type='run',
            source_type='soulslike_run',
            source_id=str(completed_run['session_token']),
            title=completed_run['build_name'] or 'Completed run',
            summary=(
                f"Finished with {int(completed_run['death_count'] or 0):,} deaths."
            ),
            game_name=run_game_name,
            record_url=f"/soulslike/runs/{completed_run['session_token']}/",
            occurred_at=completed_run['ended_at'],
            is_public=bool(completed_run['is_public']),
            metadata={'deaths': int(completed_run['death_count'] or 0)},
        )

    # Auto-enter into tournaments user registered for
    session_snapshot = {
        'deaths':            deaths or 0,
        'longest_life_sec':  longest_life or 0,
        'true_death_rate':   death_rate,
        'time_in_hollow_sec': final_hollow,
        'hollow_streak':     hollow_streak or 0,
        'bosses_defeated':   bosses_def,
        'hollow_boss_kills': hollow_boss_kills or 0,
        'reset_count':       reset_count or 0,
        'undo_count':        undo_count or 0,
        'session_sec':       final_session_sec,
        'is_hardcore':       is_hardcore_run,
        'hc_score':          hc_score_val,
        'hc_completed':      hc_completed_val,
        'hardest_boss_deaths': int(
            hardest_boss['death_count'] if hardest_boss else 0
        ),
        'hardest_boss_name': (
            hardest_boss['boss_name'] if hardest_boss else ''
        ),
    }
    _auto_enter_tournaments(
        db, sid, uid, username,
        game or 'elden_ring', game_mode or 'vanilla',
        session_snapshot, session_start or now, now
    )
    return {'ok': True, 'play_session_id': play_session_id}


@never_cache
@api_login_required
@require_http_methods(['POST'])
@csrf_protect
def api_sl_session_reopen(request, token):
    """Browser owner action; listener/Core/Tracker keys grant no access."""
    from .soulslike_reopen import ReopenRejected, reopen_owned_journey

    with get_db_session() as db:
        try:
            result, sid = reopen_owned_journey(
                db, user_id=request.web_user.id, token=token, now=int(time.time()),
            )
        except ReopenRejected as exc:
            return JsonResponse({'ok': False, 'error': exc.public_message}, status=exc.status)
        db.commit()
    if not result['already_open']:
        logger.info('sl_session_reopen uid=%s sid=%s', request.web_user.id, sid)
    return JsonResponse(result)


@csrf_exempt
@ratelimit(key='ip', rate='20/m', block=True)
@require_http_methods(['POST'])
def api_sl_submit_to_leaderboard(request, token):
    """POST /api/soulslike/session/<token>/submit-to-leaderboard/
    Explicit, one-time opt-in to publish an already-ended run to the public
    leaderboard. Nothing is auto-published at session-end anymore - a run only
    ever appears on the leaderboard if the owner intentionally clicks Submit
    (site) or triggers the equivalent desktop-app action. Locked once
    submitted: no re-submit, no withdrawal, matching a single deliberate action
    per run rather than a togglable state.
    """
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    now = int(time.time())
    with get_db_session() as db:
        session = db.execute(text("""
            SELECT id, game, game_mode, death_count, total_survival_sec, longest_life_sec,
                   hollow_streak, time_in_hollow_sec, is_public, is_hardcore, hc_score,
                   hc_completed, hollow_boss_kills, username, leaderboard_submitted_at,
                   ended_at
            FROM sl_collection_sessions s
            JOIN web_users u ON u.id = s.user_id
            WHERE s.session_token=:tok AND s.user_id=:uid
              AND COALESCE(s.is_archived, 0) != 2
        """), {'tok': token, 'uid': uid}).fetchone()
        if not session:
            return JsonResponse({'error': 'Run not found'}, status=404)

        (sid, game, game_mode, deaths, total_surv, longest_life,
         hollow_streak, time_in_hollow, is_public, is_hardcore, hc_score,
         hc_completed, hollow_boss_kills, username, already_submitted, ended_at) = session

        if not ended_at:
            return JsonResponse({'error': 'Run must be ended before it can be submitted'}, status=400)
        if already_submitted:
            return JsonResponse({'error': 'This run has already been submitted'}, status=400)
        if not is_public:
            return JsonResponse({'error': 'Only public runs can be submitted to the leaderboard'}, status=400)

        # Re-derive from source event tables at submit time - never trust the
        # request body or any client-cached value for what actually happened.
        bosses_def = db.execute(text(
            "SELECT COUNT(*) FROM sl_session_bosses WHERE session_id=:sid AND is_defeated=1"
        ), {'sid': sid}).scalar() or 0
        boss_deaths = db.execute(text(
            "SELECT COUNT(*) FROM sl_death_events WHERE session_id=:sid AND boss_name IS NOT NULL"
        ), {'sid': sid}).scalar() or 0
        death_rate = round(boss_deaths / bosses_def, 1) if bosses_def >= 1 else 0.0
        session_dur = max(0, (ended_at or now) - (db.execute(text(
            "SELECT session_start_ts FROM sl_collection_sessions WHERE id=:sid"
        ), {'sid': sid}).scalar() or ended_at or now))

        db.execute(text("""
            INSERT INTO sl_leaderboard_entries
                (user_id, username, session_id, game, game_mode,
                 session_deaths, total_survival_sec, longest_life_sec,
                 true_death_rate, hollow_streak, time_in_hollow_sec,
                 bosses_defeated, session_duration_sec,
                 hollow_boss_kills, is_hardcore, hc_score, hc_completed,
                 created_at)
            VALUES
                (:uid, :uname, :sid, :game, :gmode,
                 :deaths, :surv, :longest,
                 :rate, :hstreak, :tih,
                 :bdef, :dur,
                 :hbk, :hc, :hcs, :hcc,
                 :now)
        """), {
            'uid': uid, 'uname': username or '', 'sid': sid,
            'game': game or 'elden_ring', 'gmode': game_mode or 'vanilla',
            'deaths': deaths or 0, 'surv': total_surv or 0, 'longest': longest_life or 0,
            'rate': death_rate, 'hstreak': hollow_streak or 0, 'tih': time_in_hollow or 0,
            'hbk': hollow_boss_kills or 0,
            'hc': 1 if is_hardcore else 0,
            'hcs': hc_score or 0,
            'hcc': 1 if hc_completed else 0,
            'bdef': bosses_def, 'dur': session_dur, 'now': now,
        })
        db.execute(text(
            "UPDATE sl_collection_sessions SET leaderboard_submitted_at=:now WHERE id=:sid"
        ), {'now': now, 'sid': sid})
        db.commit()
        logger.info("sl_submit_to_leaderboard uid=%s sid=%s", uid, sid)

    return JsonResponse({'ok': True, 'submitted': True})


@csrf_exempt
@ratelimit(key='ip', rate='20/m', block=True)
@require_http_methods(['POST'])
def api_sl_publish_run(request, token):
    """Make an owned run public so the live leaderboard can rank it."""
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    with get_db_session() as db:
        session = db.execute(text("""
            SELECT id, is_public
            FROM sl_collection_sessions
            WHERE session_token=:token
              AND user_id=:uid
              AND COALESCE(is_archived, 0) != 2
              AND (game IS NULL OR game <> 'ffxiv')
            LIMIT 1
        """), {'token': token, 'uid': uid}).fetchone()
        if not session:
            return JsonResponse({'error': 'Run not found'}, status=404)

        run_id, was_public = session
        if not was_public:
            db.execute(text("""
                UPDATE sl_collection_sessions
                SET is_public=1
                WHERE id=:run_id AND user_id=:uid
            """), {'run_id': run_id, 'uid': uid})
            db.commit()

    if not was_public:
        from app.pageview_middleware import record_product_interaction
        record_product_interaction(
            'tracker_run_published',
            user_id=uid,
            context='live_leaderboard',
            source='eldentracker_activation',
        )

    return JsonResponse({
        'ok': True,
        'is_public': True,
        'already_public': bool(was_public),
        'live_leaderboard': True,
    })


@csrf_exempt
@ratelimit(key='ip', rate='20/m', block=True)
@require_http_methods(['POST'])
@add_web_user_context
def api_sl_hc_complete(request, token):
    """POST /api/soulslike/session/<token>/hc-complete/ - manual HC completion signal.
    Called by desktop app when player has defeated the final boss deathless.
    Applies the 2x multiplier and marks the run as completed.
    """
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    now = int(time.time())
    with get_db_session() as db:
        session = db.execute(text("""
            SELECT id, is_hardcore, hc_score, hc_completed, death_count, user_id
            FROM sl_collection_sessions
            WHERE session_token=:tok AND user_id=:uid AND ended_at IS NULL
        """), {'tok': token, 'uid': uid}).fetchone()

        if not session:
            return JsonResponse({'error': 'Session not found or already ended'}, status=404)

        sid, is_hc, hc_score, hc_completed, deaths, owner_id = session

        if not is_hc:
            return JsonResponse({'error': 'Not a hardcore session'}, status=400)

        if hc_completed:
            return JsonResponse({'ok': True, 'already_completed': True, 'hc_score': hc_score})

        if (deaths or 0) > 0:
            return JsonResponse({'error': 'Hardcore run has deaths - cannot complete'}, status=400)

        # Add item points then apply 2x multiplier
        items_collected = db.execute(text(
            "SELECT COUNT(*) FROM sl_collection_item_status "
            "WHERE session_id=:sid AND is_collected=1"
        ), {'sid': sid}).scalar() or 0
        item_pts = items_collected * HC_ITEM_POINTS
        final_score = int((hc_score + item_pts) * HC_COMPLETION_MULT)

        db.execute(text(
            "UPDATE sl_collection_sessions SET hc_completed=1, hc_score=:s WHERE id=:sid"
        ), {'s': final_score, 'sid': sid})
        db.commit()
        logger.info("sl_hc_complete uid=%s sid=%s score=%s", uid, sid, final_score)

    return JsonResponse({'ok': True, 'hc_score': final_score, 'hc_completed': True})


def _owner_uid_from_request(request):
    """
    Resolve the authenticated user ID from web session or X-Listener-Key header.
    Used to enforce owner-only access on write endpoints without @web_login_required
    (which blocks desktop app requests that use API key auth instead of cookies).
    Returns uid int or None if unauthenticated.
    """
    uid = request.session.get('web_user_id') if hasattr(request, 'session') else None
    if uid:
        with get_db_session() as db:
            active_user = db.execute(text(
                "SELECT id FROM web_users "
                "WHERE id=:uid AND is_banned=0 AND is_disabled=0 LIMIT 1"
            ), {'uid': uid}).fetchone()
        if not active_user:
            request.session.flush()
            return None
        # These views are csrf_exempt only because the desktop app authenticates
        # with X-Listener-Key. Cookie-authenticated browser writes must still
        # pass Django's normal CSRF token validation.
        if request.method not in {'GET', 'HEAD', 'OPTIONS', 'TRACE'}:
            csrf_middleware = CsrfViewMiddleware(lambda _request: None)
            rejection = csrf_middleware.process_view(
                request, _soulslike_csrf_check_target, (), {}
            )
            if rejection is not None:
                logger.warning(
                    'sl_write_csrf_rejected uid=%s path=%s',
                    uid,
                    request.path,
                )
                return None
        return uid
    api_key = request.headers.get('X-Listener-Key', '').strip()
    if api_key:
        return _resolve_listener_key(request, api_key)
    return None


def _soulslike_csrf_check_target(_request):
    """Non-exempt target used for manual CSRF validation of dual-auth writes."""
    return None


def _resolve_listener_key(request, api_key):
    """Resolve X-Listener-Key to user_id. Returns None if invalid or banned."""
    if not api_key or not api_key.startswith('ql_'):
        return None
    with get_db_session() as db:
        row = db.execute(text(
            "SELECT id FROM web_users WHERE listener_api_key=:k "
            "AND is_banned=0 AND is_disabled=0 LIMIT 1"
        ), {'k': hash_listener_secret(api_key)}).fetchone()
        return row[0] if row else None


@lru_cache(maxsize=1)
def _encounter_overlay_css_metadata():
    """Return immutable metadata for the EldenTracker overlay stylesheet."""
    payload = ENCOUNTER_OVERLAY_CSS_PATH.read_bytes()
    return {
        'sha256': hashlib.sha256(payload).hexdigest(),
        'bytes': len(payload),
    }


@csrf_exempt
@ratelimit(key='ip', rate='60/m', block=True)
@require_http_methods(['GET'])
def api_sl_encounter_overlay_theme(request, token):
    """Return the owned Journey's local EldenTracker overlay package."""
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    with get_db_session() as db:
        journey = db.execute(text("""
            SELECT game, COALESCE(game_mode, 'vanilla') AS game_mode,
                   build_name
            FROM sl_collection_sessions
            WHERE session_token=:token AND user_id=:uid
              AND COALESCE(is_archived, 0) != 2
            LIMIT 1
        """), {'token': token, 'uid': uid}).mappings().first()
    if not journey:
        return JsonResponse({'error': 'Journey not found'}, status=404)

    game, game_mode = _normalize_session_game(
        journey.get('game'), journey.get('game_mode') or 'vanilla',
    )
    metadata = _encounter_overlay_css_metadata()
    response = JsonResponse({
        'schema': 'questlog.encounter-overlay-theme.v1',
        'version': ENCOUNTER_OVERLAY_THEME_VERSION,
        'surface': 'encounter',
        'journey': {
            'token': token,
            'name': journey.get('build_name') or 'Untitled Journey',
            'game': game,
            'game_mode': game_mode,
        },
        'stylesheet': {
            'url': request.build_absolute_uri(
                ENCOUNTER_OVERLAY_CSS_RELATIVE_URL
            ),
            'sha256': metadata['sha256'],
            'bytes': metadata['bytes'],
            'media_type': 'text/css; charset=utf-8',
        },
        'config': {
            'preset': 'questlog',
            'accent': '#d8b84e',
            'background_opacity': 0.92,
            'scale': 1.0,
            'maximum_targets': 8,
            'primary_target_layout': 'expanded',
            'additional_target_layout': 'compact',
            'show_player_hp': True,
            'show_poise': True,
            'show_damage_modifiers': True,
            'show_status_buildup': True,
            'hide_outside_combat': True,
            'idle_timeout_ms': 5000,
            'target_retire_ms': 1500,
            'motion': 'full',
            'css_variables': {
                '--ql-accent': '#d8b84e',
                '--ql-panel': 'rgba(8, 10, 16, .92)',
                '--ql-panel-strong': 'rgba(10, 12, 19, .97)',
                '--ql-player': '#20c878',
                '--ql-health': '#c51f32',
                '--ql-weakness': '#56e39f',
                '--ql-resistance': '#ff6878',
                '--ql-scale': '1',
            },
        },
        'semantics': {
            'positive_damage_taken': 'weakness',
            'negative_damage_taken': 'resistance',
            'unknown_numeric_value': None,
            'targets_are_ordered': True,
            'primary_target_first': True,
        },
        'cache': {
            'strategy': 'last-known-good',
            'revalidate_after_sec': 3600,
            'allow_bundled_fallback': True,
        },
    })
    response['Cache-Control'] = 'private, max-age=300'
    response['Access-Control-Allow-Origin'] = '*'
    return response


def _sl_user_preferences_available(db):
    """Return whether the optional, schema-only run preference table exists."""
    return bool(db.execute(text("""
        SELECT 1
        FROM information_schema.tables
        WHERE table_schema = DATABASE()
          AND table_name = :table_name
        LIMIT 1
    """), {'table_name': SL_USER_PREFERENCES_TABLE}).scalar())


# ── User's run list ───────────────────────────────────────────────────────────

def _featured_journey_first(runs):
    """Put the homepage journey first without disturbing recency order."""
    return sorted(
        runs,
        key=lambda run: 0 if run.get('is_featured') else 1,
    )


@add_web_user_context
def sl_runs(request):
    """List user's collection runs. Auto-archives completed runs older than 30 days."""
    from questlog_ffxiv_journeys.workspace import allowed as ffxiv_journeys_allowed
    show_ffxiv = ffxiv_journeys_allowed(request.web_user)
    journey_games = (
        ('elden_ring', 'Elden Ring'),
        ('err', 'Elden Ring Reforged'),
        ('mortal_shell_2', 'Mortal Shell II'),
        ('remnant_2', 'Remnant II'),
        ('nrftw', 'No Rest for the Wicked'),
        ('crimson_desert', 'Crimson Desert'),
        ('dragons_dogma_2', "Dragon's Dogma 2"),
        ('enshrouded', 'Enshrouded'),
        ('ffxiv', 'Final Fantasy XIV'),
    )
    allowed_games = {key for key, _label in journey_games}
    if not show_ffxiv:
        journey_games = tuple(item for item in journey_games if item[0] != 'ffxiv')
    selected_game = str(request.GET.get('game') or 'elden_ring')[:32]
    if selected_game == 'vanilla':
        selected_game = 'elden_ring'
    if selected_game not in allowed_games:
        selected_game = 'elden_ring'
    if selected_game == 'ffxiv':
        return redirect('/ffxiv/tools/journeys/')
    if not request.web_user:
        return render(request, 'questlog_web/sl_runs_guest.html', {
            'web_user': None,
            'active_page': 'questlog_web_sl_runs',
            'guest_journey_games': journey_games,
            'selected_game': selected_game,
        })

    uid = request.web_user.id
    archive_cutoff = int(time.time()) - (30 * 24 * 3600)  # 30 days ago

    with get_db_session() as db:
        run_tracking_available = bool(db.execute(text("""
            SELECT 1
            FROM information_schema.tables
            WHERE table_schema = DATABASE()
              AND table_name = 'sl_collection_sessions'
            LIMIT 1
        """)).scalar())
        if not run_tracking_available:
            logger.warning(
                "sl_runs unavailable because sl_collection_sessions is missing "
                "from the current database"
            )
            return render(request, 'questlog_web/sl_runs.html', {
                'web_user': request.web_user,
                'active_page': 'questlog_web_sl_runs',
                'runs': [],
                'active_runs': [],
                'completed_runs': [],
                'idle_builds': [],
                'run_tracking_available': False,
                'journey_games': journey_games,
                'selected_game': selected_game,
            })
        run_preferences_available = _sl_user_preferences_available(db)

        # Archive completed runs older than 30 days.
        # ONLY runs where ended_at IS NOT NULL (completed) AND ended_at < cutoff.
        # Active runs (ended_at IS NULL) are NEVER archived regardless of age.
        db.execute(text("""
            UPDATE sl_collection_sessions
            SET is_archived = 1
            WHERE user_id = :uid
              AND ended_at IS NOT NULL
              AND ended_at < :cutoff
              AND (is_archived = 0 OR is_archived IS NULL)
        """), {'uid': uid, 'cutoff': archive_cutoff})
        db.commit()

        featured_expression = """
            EXISTS(
                SELECT 1
                FROM sl_user_preferences pref
                WHERE pref.user_id=:uid
                  AND pref.featured_run_token COLLATE utf8mb4_general_ci
                      = s.session_token
            )
        """ if run_preferences_available else "0"
        rows = db.execute(text(f"""
            SELECT s.session_token,
                   s.build_name,
                   s.game, s.started_at, s.ended_at,
                   s.death_count, s.last_death_boss,
                   (SELECT COUNT(*) FROM sl_collection_item_status WHERE session_id=s.id) as total,
                   (SELECT SUM(is_collected) FROM sl_collection_item_status WHERE session_id=s.id) as done,
                   longest_life_sec, listener_session_sec,
                   (SELECT COUNT(*) FROM sl_session_bosses WHERE session_id=s.id AND is_defeated=1) as bosses_killed,
                   (SELECT COUNT(*) FROM sl_session_bosses WHERE session_id=s.id) as bosses_total,
                   s.game_mode, s.is_public,
                   {featured_expression} AS is_featured,
                   s.build_id
            FROM sl_collection_sessions s
            WHERE s.user_id=:uid AND COALESCE(s.is_archived, 0) != 2
            ORDER BY s.started_at DESC
        """), {'uid': uid}).fetchall()

        # Builds with no active run - ER
        # Exclude if matched by build_id OR by build_name (handles runs started before build_id was tracked)
        er_builds = db.execute(text("""
            SELECT b.id, b.name, b.playstyle_tag, b.total_level, b.is_public,
                   b.share_token, 'elden_ring' as game, 'vanilla' as game_mode
            FROM sl_er_builds b
            WHERE b.user_id=:uid
              AND NOT EXISTS (
                SELECT 1 FROM sl_collection_sessions s
                WHERE s.user_id=:uid AND s.ended_at IS NULL
                  AND (s.build_id=b.id OR s.build_name=b.name)
              )
            ORDER BY b.updated_at DESC LIMIT 20
        """), {'uid': uid}).fetchall()

        # Builds with no active run - ERR
        err_builds = db.execute(text("""
            SELECT b.id, b.name, b.playstyle_tag, b.total_level, b.is_public,
                   b.share_token, 'elden_ring' as game, 'err' as game_mode
            FROM sl_err_builds b
            WHERE b.user_id=:uid
              AND NOT EXISTS (
                SELECT 1 FROM sl_collection_sessions s
                WHERE s.user_id=:uid AND s.ended_at IS NULL
                  AND (s.build_id=b.id OR s.build_name=b.name)
              )
            ORDER BY b.updated_at DESC LIMIT 20
        """), {'uid': uid}).fetchall()

        cd_builds = db.execute(text("""
            SELECT b.id, b.name, '' AS playstyle_tag, 1 AS total_level,
                   b.is_public, b.share_token,
                   'crimson_desert' AS game, 'retail' AS game_mode
            FROM cd_builds b
            WHERE b.user_id=:uid
              AND NOT EXISTS (
                SELECT 1 FROM sl_collection_sessions s
                WHERE s.user_id=:uid AND s.ended_at IS NULL
                  AND s.game='crimson_desert'
                  AND (
                    s.build_id=b.id
                    OR s.build_name COLLATE utf8mb4_unicode_ci
                       = b.name COLLATE utf8mb4_unicode_ci
                  )
              )
            ORDER BY b.updated_at DESC LIMIT 20
        """), {'uid': uid}).fetchall()

        dd2_builds = db.execute(text("""
            SELECT b.id, b.name, '' AS playstyle_tag, 1 AS total_level,
                   b.is_public, b.share_token,
                   'dragons_dogma_2' AS game, 'vanilla' AS game_mode
            FROM sl_wiki_builds b
            WHERE b.user_id=:uid AND b.game_id='dragons_dogma_2'
              AND NOT EXISTS (
                SELECT 1 FROM sl_collection_sessions s
                WHERE s.user_id=:uid AND s.ended_at IS NULL
                  AND s.game='dragons_dogma_2'
                  AND (
                    s.build_id=b.id
                    OR s.build_name COLLATE utf8mb4_unicode_ci
                       = b.name COLLATE utf8mb4_unicode_ci
                  )
              )
            ORDER BY b.updated_at DESC LIMIT 20
        """), {'uid': uid}).fetchall()

        enshrouded_builds = db.execute(text("""
            SELECT b.id, b.name, '' AS playstyle_tag, NULL AS total_level,
                   b.is_public, b.share_token,
                   'enshrouded' AS game, 'retail' AS game_mode
            FROM sl_wiki_builds b
            WHERE b.user_id=:uid AND b.game_id='enshrouded'
              AND NOT EXISTS (
                SELECT 1 FROM sl_collection_sessions s
                WHERE s.user_id=:uid AND s.ended_at IS NULL
                  AND s.game='enshrouded'
                  AND (
                    s.build_id=b.id
                    OR s.build_name COLLATE utf8mb4_unicode_ci
                       = b.name COLLATE utf8mb4_unicode_ci
                  )
              )
            ORDER BY b.updated_at DESC LIMIT 20
        """), {'uid': uid}).fetchall()

        build_scopes = {
            'elden_ring': ('elden_ring', 'vanilla'),
            'err': ('elden_ring', 'err'),
            'mortal_shell_2': ('mortal_shell_2', 'retail'),
            'remnant_2': ('remnant_2', 'retail'),
            'nrftw': ('nrftw', 'early_access'),
            'crimson_desert': ('crimson_desert', 'retail'),
            'dragons_dogma_2': ('dragons_dogma_2', 'vanilla'),
            'enshrouded': ('enshrouded', 'retail'),
        }
        journey_build_choices = {
            game_key: _owned_journey_build_choices(
                db,
                user_id=uid,
                game=scope[0],
                game_mode=scope[1],
            )
            for game_key, scope in build_scopes.items()
        }

    runs = [
        {
            'token':        r[0],
            'build_name':   r[1],
            'game':         r[2],
            'started_at':   r[3],
            'ended_at':     r[4],
            'is_active':    r[4] is None,
            'deaths':       r[5] or 0,
            'last_death':   r[6] or '',
            'total':        r[7] or 0,
            'collected':    int(r[8] or 0),
            'longest_life': _fmt_time(r[9] or 0),
            'session_time': _fmt_time(r[10] or 0),
            'bosses_killed': r[11] or 0,
            'bosses_total':  r[12] or 0,
            'game_mode':    r[13] or 'vanilla',
            'game_label':   (
                'Elden Ring Reforged' if (r[13] or 'vanilla') == 'err'
                else {
                    'elden_ring': 'Elden Ring',
                    'nrftw': 'No Rest for the Wicked',
                    'mortal_shell_2': 'Mortal Shell II',
                    'crimson_desert': 'Crimson Desert',
                    'remnant_2': 'Remnant 2',
                    'dragons_dogma_2': "Dragon's Dogma 2",
                    'enshrouded': 'Enshrouded',
                    'ffxiv': 'Final Fantasy XIV',
                }.get(
                    str(r[2] or ''),
                    str(r[2] or 'SoulsLike').replace('_', ' ').title(),
                )
            ),
            'is_public':    bool(r[14]),
            'is_featured':  bool(r[15]),
            'build_id':     r[16],
        }
        for r in rows if r[2] != 'ffxiv' or show_ffxiv
    ]

    idle_builds = [
        {
            'id':          r[0],
            'name':        r[1],
            'playstyle':   r[2] or '',
            'level':       r[3],
            'is_public':   bool(r[4]),
            'share_token': r[5] or '',
            'game':        r[6],
            'game_mode':   r[7],
            'game_label':  {
                'elden_ring': (
                    'Elden Ring Reforged' if r[7] == 'err'
                    else 'Elden Ring'
                ),
                'crimson_desert': 'Crimson Desert',
                'dragons_dogma_2': "Dragon's Dogma 2",
                'enshrouded': 'Enshrouded',
            }.get(r[6], str(r[6] or '').replace('_', ' ').title()),
            'edit_url': (
                f'/survival/enshrouded/builder/?build={r[0]}'
                if r[6] == 'enshrouded'
                else f'/soulslike/builder/?game={r[6]}&build={r[0]}'
                if r[6] in {'crimson_desert', 'dragons_dogma_2'}
                else f'/soulslike/builder/?load={r[5]}&game='
                     f'{"err" if r[7] == "err" else "elden_ring"}'
            ),
        }
        for r in (
            list(er_builds) + list(err_builds) + list(cd_builds)
            + list(dd2_builds) + list(enshrouded_builds)
        )
    ]

    active_runs = _featured_journey_first([
        run for run in runs if run['is_active']
    ])
    completed_runs = [run for run in runs if not run['is_active']]

    # Keep the list page on the fast return path. Boss-wall analysis and full
    # play-session presentation are report-grade queries and belong on the
    # Journey detail and Intelligence routes, not ahead of this page's first
    # paint. Resolve the lightweight linked-build actions in one session so a
    # member with many completed Journeys does not open one connection per row.
    with get_db_session() as db:
        for run in runs:
            run['build_action'] = None
            try:
                run['build_action'] = _linked_run_build_action(
                    db,
                    build_id=run.get('build_id'),
                    build_name=run.get('build_name'),
                    owner_user_id=uid,
                    game=run.get('game'),
                    game_mode=run.get('game_mode') or 'vanilla',
                    is_owner=True,
                )
            except SQLAlchemyError as exc:
                # A missing optional build table must not block the Journey
                # list. The detail route can still resolve the link later.
                logger.warning(
                    'Journey build link unavailable for %s: %s',
                    run.get('token'), exc,
                )

    return render(request, 'questlog_web/sl_runs.html', {
        'web_user':    request.web_user,
        'active_page': 'questlog_web_sl_runs',
        'runs':        runs,
        'active_runs':  active_runs,
        'completed_runs': completed_runs,
        'idle_builds': idle_builds,
        'run_tracking_available': True,
        'run_preferences_available': run_preferences_available,
        'journey_games': journey_games,
        'selected_game': selected_game,
        'journey_build_choices': journey_build_choices,
    })


@api_login_required
@require_http_methods(['POST'])
def api_sl_feature_run(request):
    """Choose one active run for the signed-in homepage, or clear the choice."""
    uid = request.web_user.id
    try:
        data = json.loads(request.body or '{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    token = (data.get('token') or '').strip()
    if len(token) > 64:
        return JsonResponse({'error': 'Invalid run token'}, status=400)

    with get_db_session() as db:
        if not _sl_user_preferences_available(db):
            return JsonResponse(
                {'error': 'Run preferences are not installed yet.'},
                status=503,
            )
        if token:
            owned_active_run = db.execute(text("""
                SELECT 1
                FROM sl_collection_sessions
                WHERE session_token=:token
                  AND user_id=:uid
                  AND ended_at IS NULL
                  AND COALESCE(is_archived, 0) != 2
                LIMIT 1
            """), {'token': token, 'uid': uid}).scalar()
            if not owned_active_run:
                return JsonResponse({'error': 'Active run not found'}, status=404)

        db.execute(text("""
            INSERT INTO sl_user_preferences
                (user_id, featured_run_token, updated_at)
            VALUES
                (:uid, :token, :updated_at)
            ON DUPLICATE KEY UPDATE
                featured_run_token=VALUES(featured_run_token),
                updated_at=VALUES(updated_at)
        """), {
            'uid': uid,
            'token': token or None,
            'updated_at': int(time.time()),
        })
        db.commit()

    return JsonResponse({
        'ok': True,
        'featured_run_token': token or None,
    })


@csrf_exempt
@ratelimit(key='ip', rate='20/m', block=True)
@require_http_methods(['DELETE', 'POST'])
def api_sl_delete_run(request, token):
    """Delete an owned run and publish a tombstone for desktop sync.

    A deleted public run may be retained as a frozen leaderboard record. The
    session row remains as a tombstone so another signed-in client cannot
    silently recreate it during a later synchronization.
    """
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)
    try:
        data = json.loads(request.body or '{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    remove_from_leaderboard = data.get('remove_from_leaderboard', True)
    if not isinstance(remove_from_leaderboard, bool):
        return JsonResponse(
            {'error': 'remove_from_leaderboard must be true or false'},
            status=400,
        )

    now = int(time.time())
    with get_db_session() as db:
        run = db.execute(text("""
            SELECT id, is_public, COALESCE(is_archived, 0),
                   leaderboard_submitted_at, session_token
            FROM sl_collection_sessions
            WHERE session_token=:token AND user_id=:uid
            LIMIT 1
        """), {'token': token, 'uid': uid}).fetchone()
        if not run:
            return JsonResponse({'error': 'Run not found'}, status=404)

        run_id, is_public, archived_state, submitted_at, canonical_token = run
        retained = bool(not remove_from_leaderboard and is_public)
        leaderboard_timestamp = (submitted_at or now) if retained else None
        db.execute(text("""
            UPDATE sl_collection_sessions
            SET is_archived=2,
                ended_at=COALESCE(ended_at, :now),
                listener_game_running=0,
                session_start_ts=NULL,
                game_stopped_at=:now,
                leaderboard_submitted_at=:leaderboard_timestamp
            WHERE id=:run_id AND user_id=:uid
        """), {
            'run_id': run_id,
            'uid': uid,
            'now': now,
            'leaderboard_timestamp': leaderboard_timestamp,
        })

        if remove_from_leaderboard:
            db.execute(text("""
                DELETE FROM sl_leaderboard_entries
                WHERE session_id=:run_id AND user_id=:uid
            """), {'run_id': run_id, 'uid': uid})

        if _sl_user_preferences_available(db):
            db.execute(text("""
                UPDATE sl_user_preferences
                SET featured_run_token=NULL, updated_at=:now
                WHERE user_id=:uid
                  AND featured_run_token COLLATE utf8mb4_general_ci=:token
            """), {'uid': uid, 'token': token, 'now': now})
        delete_owned_journey_state(
            db,
            user_id=uid,
            source_type=SOURCE_SOULSLIKE,
            source_id=canonical_token,
        )
        from app.dragons_dogma_2.player import delete_owned_journey_records

        delete_owned_journey_records(
            db, user_id=uid, journey_token=canonical_token,
        )
        db.commit()

    logger.info(
        'sl_run_deleted uid=%s token=%s leaderboard_retained=%s prior_state=%s',
        uid,
        token,
        retained,
        archived_state,
    )
    return JsonResponse({
        'ok': True,
        'token': token,
        'deleted': True,
        'leaderboard_retained': retained,
        'deleted_at': now,
    })


def _community_journey_activity_state(
    *, ended_at, timing_mode, session_start_ts, listener_game_running,
    listener_last_ping, now,
):
    """Classify public presentation from authoritative current-play evidence."""
    if ended_at is not None:
        return 'completed'
    if timing_mode == 'manual' and session_start_ts:
        return 'playing'
    if (
        listener_game_running
        and listener_last_ping
        and int(listener_last_ping) >= int(now) - 90
    ):
        return 'playing'
    return 'paused'


@add_web_user_context
@never_cache
def sl_community_runs(request):
    """Public journeys backed by active or completed play records."""
    from questlog_ffxiv_journeys.sharing import public_directory_rows

    community_games = (
        *get_soulslike_community_games(),
        {'key': 'ffxiv', 'name': 'Final Fantasy XIV', 'short_name': 'FFXIV',
         'accent': 'cyan', 'available': True},
    )
    game = request.GET.get('game', 'all')[:32] or 'all'
    valid_games = {item['key'] for item in community_games}
    if game == 'remnant2':
        game = 'remnant_2'
    if game not in {'all', *valid_games}:
        game = 'all'
    now = int(time.time())
    cutoff = now - (30 * 24 * 3600)

    rows = []
    remnant_rows = []
    ffxiv_rows = []
    if game in {'all', 'ffxiv'}:
        try:
            with get_db_session() as db:
                ffxiv_rows = public_directory_rows(db, completed_after=cutoff)
        except SQLAlchemyError:
            logger.exception("FFXIV community journey directory data is unavailable")

    if game != 'ffxiv':
        try:
            with get_db_session() as db:
                filters = (
                    "WHERE s.is_public=1 AND u.is_banned=0 "
                    "AND (s.is_archived=0 OR s.is_archived IS NULL) AND (s.game IS NULL OR s.game <> 'ffxiv')"
                )
                params = {}
                if game == 'err':
                    filters += " AND s.game_mode='err'"
                elif game == 'elden_ring':
                    filters += (
                        " AND s.game='elden_ring' "
                        "AND (s.game_mode IS NULL OR s.game_mode!='err')"
                    )
                elif game in {'nrftw', 'mortal_shell_2', 'crimson_desert', 'dragons_dogma_2'}:
                    filters += " AND s.game=:game"
                    params['game'] = game
                elif game == 'remnant_2':
                    filters += " AND 1=0"

                rows = db.execute(text(f"""
                SELECT s.session_token, s.build_name, s.game, s.game_mode,
                       s.death_count, s.ended_at, s.started_at,
                       s.is_hardcore, s.hc_score,
                       s.listener_session_sec, s.total_survival_sec,
                       (SELECT COUNT(*) FROM sl_session_bosses b WHERE b.session_id=s.id AND b.is_defeated=1) as bosses_killed,
                       (SELECT COUNT(*) FROM sl_session_bosses b WHERE b.session_id=s.id) as bosses_total,
                       (SELECT SUM(is_collected) FROM sl_collection_item_status WHERE session_id=s.id) as items_collected,
                       (SELECT COUNT(*) FROM sl_collection_item_status WHERE session_id=s.id) as items_total,
                       u.username, u.avatar_url, u.is_live, u.live_platform,
                       u.twitch_username, u.live_url,
                       s.listener_last_ping, s.listener_game_running,
                       s.session_start_ts, s.timing_mode
                FROM sl_collection_sessions s
                JOIN web_users u ON u.id = s.user_id
                {filters}
                  AND (s.ended_at IS NULL OR s.ended_at > :cutoff)
                ORDER BY
                    (s.ended_at IS NULL) DESC,
                    s.started_at DESC
                LIMIT 50
                """), {**params, 'cutoff': cutoff}).fetchall()

                table_names = {
                    result[0] for result in db.execute(text("""
                        SELECT TABLE_NAME FROM information_schema.TABLES
                        WHERE TABLE_SCHEMA=DATABASE()
                          AND TABLE_NAME IN ('r2_runs', 'r2_builds')
                    """)).fetchall()
                }
                if game in {'all', 'remnant_2'} and 'r2_runs' in table_names:
                    build_join = (
                        'LEFT JOIN r2_builds b ON b.id=r.build_id'
                        if 'r2_builds' in table_names else ''
                    )
                    build_column = "COALESCE(b.name, r.name)" if build_join else 'r.name'
                    remnant_rows = db.execute(text(f"""
                        SELECT r.token, {build_column}, r.death_count,
                               r.is_active, r.created_at, r.is_hardcore,
                               r.bosses_killed, r.items_found,
                               u.username, u.avatar_url
                        FROM r2_runs r
                        JOIN web_users u ON u.id=r.user_id
                        {build_join}
                        WHERE r.is_public=1 AND u.is_banned=0
                          AND (r.is_active=1 OR COALESCE(r.completed_at, r.created_at)>:cutoff)
                        ORDER BY r.is_active DESC, r.created_at DESC
                        LIMIT 30
                    """), {'cutoff': cutoff}).fetchall()
        except Exception:
            logger.exception("Community journey directory data is unavailable")

    def stream_url(row):
        if not row[17]:
            return None
        if row[18] == 'twitch' and row[19]:
            username = str(row[19]).strip()
            if re.fullmatch(r'[A-Za-z0-9_]{1,25}', username):
                return f'https://twitch.tv/{username}'
        if row[20]:
            candidate = str(row[20]).strip()
            parsed = urlparse(candidate)
            allowed_hosts = {
                'twitch.tv', 'www.twitch.tv',
                'youtube.com', 'www.youtube.com', 'youtu.be',
                'kick.com', 'www.kick.com',
            }
            if parsed.scheme == 'https' and parsed.hostname in allowed_hosts:
                return candidate
        return None

    game_labels = {
        'elden_ring': 'Elden Ring',
        'err': 'Elden Ring Reforged',
        'nrftw': 'No Rest for the Wicked',
        'mortal_shell_2': 'Mortal Shell II',
        'crimson_desert': 'Crimson Desert',
        'dragons_dogma_2': "Dragon's Dogma 2",
        'remnant_2': 'Remnant 2',
    }

    runs = []
    for r in rows:
        game_key = r[2]
        if game_key not in {'nrftw', 'mortal_shell_2', 'crimson_desert', 'dragons_dogma_2'}:
            game_key = 'err' if r[3] == 'err' else 'elden_ring'
        activity_state = _community_journey_activity_state(
            ended_at=r[5],
            listener_last_ping=r[21],
            listener_game_running=bool(r[22]),
            session_start_ts=r[23],
            timing_mode=r[24] or 'listener',
            now=now,
        )
        runs.append({
            'token':       r[0],
            'build_name':  r[1],
            'game':        r[2],
            'game_mode':   r[3] or 'vanilla',
            'game_key':    game_key,
            'game_label':  game_labels[game_key],
            'deaths':      r[4] or 0,
            'is_active':   r[5] is None,
            'activity_state': activity_state,
            'is_playing': activity_state == 'playing',
            'is_paused': activity_state == 'paused',
            'started_at':  r[6],
            'is_hardcore': bool(r[7]),
            'hc_score':    r[8] or 0,
            'session_sec': r[9] or 0,
            'session_fmt': _fmt_time(r[9] or 0),
            'bosses_killed':    r[11] or 0,
            'bosses_total':     r[12] or 0,
            'boss_pct':         round((r[11] or 0) / r[12] * 100) if r[12] else 0,
            'items_collected':  int(r[13] or 0),
            'items_total':      r[14] or 0,
            'username':    r[15],
            'avatar':      r[16] or '',
            'is_live':     bool(r[17]),
            'stream_url':  stream_url(r),
            'detail_url':  f'/soulslike/runs/{r[0]}/',
            'evidence_label': {
                'playing': 'Playing now',
                'paused': 'Journey Paused',
                'completed': 'Journey Completed',
            }[activity_state],
        })

    for r in remnant_rows:
        activity_state = 'paused' if r[3] else 'completed'
        runs.append({
            'token': r[0], 'build_name': r[1], 'game': 'remnant_2',
            'game_mode': 'remnant_2', 'game_key': 'remnant_2',
            'game_label': game_labels['remnant_2'], 'deaths': r[2] or 0,
            'is_active': bool(r[3]), 'started_at': r[4],
            'activity_state': activity_state,
            'is_playing': False,
            'is_paused': activity_state == 'paused',
            'is_hardcore': bool(r[5]), 'hc_score': 0,
            'session_sec': 0, 'session_fmt': '',
            'bosses_killed': r[6] or 0, 'bosses_total': 0, 'boss_pct': 0,
            'items_collected': r[7] or 0, 'items_total': 0,
            'username': r[8], 'avatar': r[9] or '',
            'is_live': False, 'stream_url': None,
            'detail_url': '/soulslike/r2/',
            'evidence_label': 'Journey Paused' if r[3] else 'Journey Completed',
            'is_returning': True,
        })

    playing_runs = [run for run in runs if run['activity_state'] == 'playing']
    paused_runs = [run for run in runs if run['activity_state'] == 'paused']
    completed_runs = [run for run in runs if run['activity_state'] == 'completed']
    playing_count = len(playing_runs)
    ffxiv_journeys = []
    for row in ffxiv_rows:
        hours, minutes = divmod(max(0, int(row['lifetime_playtime_sec'] or 0)) // 60, 60)
        ffxiv_journeys.append({
            'game_key': 'ffxiv',
            'game_label': 'Final Fantasy XIV',
            'build_name': row['build_name'],
            'username': row['username'],
            'avatar': row['avatar_url'],
            'deaths': row['death_count'] or 0,
            'playtime': f'{hours}h {minutes}m',
            'evidence_label': 'Completed Journey' if row['ended_at'] is not None else 'Public Journey',
            'detail_url': reverse('ffxiv_journey', args=[row['session_token']]),
        })

    return render(request, 'questlog_web/sl_community_runs.html', {
        'web_user':     request.web_user,
        'active_page':  'sl_community_runs',
        'runs':         runs,
        'playing_runs':  playing_runs,
        'paused_runs':   paused_runs,
        'completed_runs': completed_runs,
        'ffxiv_journeys': ffxiv_journeys,
        'playing_count': playing_count,
        'game_filter':  game,
        'selected_game': game,
        'community_games': community_games,
        'community_filter_url': '/soulslike/community-runs/',
    })


@add_web_user_context
def sl_leaderboards(request):
    """Public community SoulsLike leaderboards with account-only records."""
    return render(request, 'questlog_web/sl_leaderboards.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_leaderboards',
    })


def _sl_leaderboard_game_filter(game):
    """Return the session filter for All, Elden Ring, or ERR records."""
    if game == 'err':
        return "(s.game='err' OR s.game_mode='err')"
    if game == 'elden_ring':
        return "s.game='elden_ring' AND (s.game_mode IS NULL OR s.game_mode!='err')"
    return '1=1'


def _sl_leaderboard_session_rows(
    db, game, scope, uid, now=None, include_boss_records=False
):
    """Return authoritative run rows used by the live leaderboards.

    Personal leaderboards include every run owned by the signed-in user.
    Community leaderboards include public runs only. Active runs are read
    directly from the tracking tables so deaths, bosses, timers, Fury, and
    Hardcore scores can move while the run is still in progress.
    """
    now = int(now or time.time())
    is_personal = scope == 'personal' and uid
    visibility = "s.user_id=:uid" if is_personal else "s.is_public=1"
    build_visibility = "1=1" if is_personal else "b.is_public=1"
    game_filter = _sl_leaderboard_game_filter(game)

    rows = db.execute(text(f"""
        SELECT
            s.id AS session_id,
            s.user_id,
            u.username,
            s.session_token,
            s.build_name,
            CASE
                WHEN s.game='err' OR s.game_mode='err' THEN (
                    SELECT b.share_token
                    FROM sl_err_builds b
                    WHERE b.user_id=s.user_id
                      AND {build_visibility}
                      AND (b.id=s.build_id OR BINARY b.name=BINARY s.build_name)
                    ORDER BY (b.id=s.build_id) DESC, b.updated_at DESC
                    LIMIT 1
                )
                ELSE (
                    SELECT b.share_token
                    FROM sl_er_builds b
                    WHERE b.user_id=s.user_id
                      AND {build_visibility}
                      AND (b.id=s.build_id OR BINARY b.name=BINARY s.build_name)
                    ORDER BY (b.id=s.build_id) DESC, b.updated_at DESC
                    LIMIT 1
                )
            END AS build_share_token,
            COALESCE(s.death_count, 0) AS session_deaths,
            COALESCE(s.total_survival_sec, 0) AS total_survival_sec,
            GREATEST(
                COALESCE(s.longest_life_sec, 0),
                COALESCE(s.app_longest_sec, 0),
                COALESCE(s.app_streak_sec, 0),
                CASE
                    WHEN s.ended_at IS NULL
                     AND s.current_life_start IS NOT NULL
                     AND (
                         (s.timing_mode='manual' AND s.session_start_ts IS NOT NULL)
                         OR (
                             s.listener_game_running=1
                             AND s.listener_last_ping >= :recent_ping
                         )
                     )
                    THEN GREATEST(0, :now - s.current_life_start)
                    ELSE 0
                END
            ) AS longest_life_sec,
            COALESCE(s.hollow_streak, 0) AS hollow_streak,
            COALESCE(s.time_in_hollow_sec, 0) +
                CASE
                    WHEN s.ended_at IS NULL
                     AND COALESCE(s.rage_pct, 0) >= 100
                     AND s.hollow_entered_at IS NOT NULL
                    THEN GREATEST(0, :now - s.hollow_entered_at)
                    ELSE 0
                END AS time_in_hollow_sec,
            (
                SELECT COUNT(*)
                FROM sl_session_bosses sb
                WHERE sb.session_id=s.id AND sb.is_defeated=1
            ) AS bosses_defeated,
            (
                SELECT COUNT(*)
                FROM sl_death_events de
                WHERE de.session_id=s.id AND de.boss_name IS NOT NULL
            ) AS boss_deaths,
            COALESCE(s.lifetime_playtime_sec, 0) +
                CASE
                    WHEN s.ended_at IS NULL
                     AND s.timing_mode='manual'
                     AND s.session_start_ts IS NOT NULL
                    THEN GREATEST(0, :now - s.session_start_ts)
                    ELSE 0
                END AS session_duration_sec,
            s.game,
            COALESCE(s.game_mode, '') AS game_mode,
            s.started_at AS created_at,
            COALESCE(s.hc_score, 0) AS hc_score,
            COALESCE(s.is_hardcore, 0) AS is_hardcore,
            COALESCE(s.hc_completed, 0) AS hc_completed,
            COALESCE(s.hollow_boss_kills, 0) AS hollow_boss_kills,
            COALESCE(s.reset_count, 0) AS reset_count,
            CASE
                WHEN s.ended_at IS NULL AND COALESCE(s.is_archived, 0) != 2
                THEN 1 ELSE 0
            END AS is_live
        FROM sl_collection_sessions s
        JOIN web_users u ON u.id=s.user_id
        WHERE {visibility}
          AND {game_filter}
          AND u.is_banned=0
          AND (
              COALESCE(s.is_archived, 0) != 2
              OR s.leaderboard_submitted_at IS NOT NULL
          )
    """), {
        'uid': uid,
        'game': game,
        'now': now,
        'recent_ping': now - 10,
    }).mappings().all()

    # Sisyphus measures the hardest-earned victory in a run: deaths recorded
    # while a boss was focused, provided that exact boss was later defeated.
    # Older death events without a boss key are only matched by name when that
    # name identifies one defeated boss in the run, avoiding duplicate-name
    # encounters being credited to the wrong location.
    hardest_bosses = {}
    cleanest_bosses = {}
    if include_boss_records:
        boss_rows = db.execute(text(f"""
        SELECT
            sb.session_id,
            sb.boss_key,
            sb.boss_name,
            COUNT(de.session_id) AS death_count,
            MAX(sb.defeated_at) AS defeated_at
        FROM sl_session_bosses sb
        LEFT JOIN sl_death_events de
          ON de.session_id=sb.session_id
         AND (
              (
                  NULLIF(de.boss_key, '') IS NOT NULL
                  AND BINARY de.boss_key=BINARY sb.boss_key
              )
              OR (
                  NULLIF(de.boss_key, '') IS NULL
                  AND BINARY de.boss_name=BINARY sb.boss_name
                  AND (
                      SELECT COUNT(*)
                      FROM sl_session_bosses unique_boss
                      WHERE unique_boss.session_id=sb.session_id
                        AND unique_boss.is_defeated=1
                        AND BINARY unique_boss.boss_name=BINARY sb.boss_name
                  )=1
              )
         )
        JOIN sl_collection_sessions s ON s.id=sb.session_id
        JOIN web_users u ON u.id=s.user_id
        WHERE sb.is_defeated=1
          AND {visibility}
          AND {game_filter}
          AND u.is_banned=0
          AND (
              COALESCE(s.is_archived, 0) != 2
              OR s.leaderboard_submitted_at IS NOT NULL
          )
        GROUP BY sb.session_id, sb.boss_key, sb.boss_name
        """), {
            'uid': uid,
            'game': game,
        }).mappings().all()
        for boss_row in boss_rows:
            candidate = dict(boss_row)
            session_id = candidate['session_id']
            current = hardest_bosses.get(session_id)
            if current is None or int(candidate['death_count'] or 0) > int(
                current['death_count'] or 0
            ):
                hardest_bosses[session_id] = candidate
            cleanest = cleanest_bosses.get(session_id)
            if cleanest is None or int(candidate['death_count'] or 0) < int(
                cleanest['death_count'] or 0
            ):
                cleanest_bosses[session_id] = candidate

    entries = []
    for raw in rows:
        row = dict(raw)
        row['game_mode'] = (
            'err'
            if row.get('game') == 'err' or row.get('game_mode') == 'err'
            else (row.get('game_mode') or 'vanilla')
        )
        bosses = int(row.get('bosses_defeated') or 0)
        boss_deaths = int(row.get('boss_deaths') or 0)
        deaths_for_rate = boss_deaths
        if deaths_for_rate <= 0:
            deaths_for_rate = int(row.get('session_deaths') or 0)
        row['true_death_rate'] = (
            round(deaths_for_rate / bosses, 1) if bosses > 0 else None
        )
        row['is_live'] = bool(row.get('is_live'))
        row['is_hardcore'] = bool(row.get('is_hardcore'))
        row['hc_completed'] = bool(row.get('hc_completed'))
        hardest = hardest_bosses.get(row['session_id']) or {}
        row['hardest_boss_deaths'] = int(hardest.get('death_count') or 0)
        row['hardest_boss_name'] = hardest.get('boss_name') or ''
        row['hardest_boss_key'] = hardest.get('boss_key') or ''
        cleanest = cleanest_bosses.get(row['session_id']) or {}
        row['cleanest_boss_deaths'] = int(cleanest.get('death_count') or 0)
        row['cleanest_boss_name'] = cleanest.get('boss_name') or ''
        row['cleanest_boss_key'] = cleanest.get('boss_key') or ''
        entries.append(row)
    return entries


def _sl_rank_session_rows(rows, category, scope):
    """Filter, rank, and de-duplicate run-level leaderboard rows."""
    specs = {
        'longest_life': ('longest_life_sec', True),
        'true_grit': ('true_death_rate', False),
        'death_machine': ('session_deaths', True),
        'hollow_lord': ('time_in_hollow_sec', True),
        'hollow_depth': ('hollow_streak', True),
        'boss_slayer': ('bosses_defeated', True),
        'glass_cannon': ('true_death_rate', True),
        'from_hollow_rising': ('hollow_boss_kills', True),
        'sisyphus': ('hardest_boss_deaths', True),
        'clean_victory': ('cleanest_boss_deaths', False),
        'hc_score': ('hc_score', True),
    }
    key, descending = specs.get(category, specs['longest_life'])

    def qualifies(row):
        if category == 'true_grit':
            return (
                row['session_deaths'] >= 5
                and row['bosses_defeated'] > 0
                and row['true_death_rate'] is not None
            )
        if category == 'death_machine':
            return row['session_deaths'] >= 1
        if category in {'hollow_lord', 'hollow_depth'}:
            return row['session_deaths'] >= 1 and row[key] > 0
        if category == 'boss_slayer':
            return row['bosses_defeated'] >= 1
        if category == 'glass_cannon':
            return (
                row['session_deaths'] >= 5
                and row['bosses_defeated'] >= 5
                and row['true_death_rate'] is not None
            )
        if category == 'from_hollow_rising':
            return row['hollow_boss_kills'] > 0
        if category == 'sisyphus':
            return (
                row['hardest_boss_deaths'] > 0
                and bool(row['hardest_boss_name'])
            )
        if category == 'clean_victory':
            return bool(row['cleanest_boss_name'])
        if category == 'hc_score':
            return row['is_hardcore']
        return True

    ranked = [row for row in rows if qualifies(row)]
    if category == 'clean_victory':
        ranked.sort(key=lambda row: (
            int(row['cleanest_boss_deaths'] or 0),
            -int(row['bosses_defeated'] or 0),
            -(row['created_at'] or 0),
        ))
    else:
        ranked.sort(
            key=lambda row: (
                row[key] is not None,
                row[key] if row[key] is not None else 0,
                row['bosses_defeated'],
                row['created_at'] or 0,
            ),
            reverse=descending,
        )

    # Community rankings show each player's best current or completed run.
    if scope != 'personal':
        seen = set()
        best = []
        for row in ranked:
            if row['user_id'] in seen:
                continue
            seen.add(row['user_id'])
            best.append(row)
        ranked = best
    return ranked[:50 if scope == 'personal' else 100]


@require_http_methods(['GET'])
def _api_sl_leaderboards_snapshot(request):
    """
    GET /api/soulslike/leaderboards/
    ?category=longest_life&game=elden_ring&scope=community|personal
    Desktop authentication uses the X-Listener-Key header. Credentials in URL
    query strings are intentionally rejected because URLs are commonly logged.

    Per-session categories (from sl_leaderboard_entries):
      longest_life, true_grit, death_machine, hollow_lord, hollow_depth, boss_slayer

    Lifetime aggregate categories (computed across all sessions):
      tarnished_legend - most total bosses ever killed
      undying          - most deathless completed runs
      veteran          - most completed runs total
    """
    category = request.GET.get('category', 'longest_life')[:30]
    game     = request.GET.get('game', 'elden_ring')[:32]
    scope    = request.GET.get('scope', 'community')[:20]

    # Resolve the current, unrestricted owner from web session or desktop key.
    uid = _owner_uid_from_request(request)

    def fmt(sec):
        sec = int(sec or 0)
        h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
        return f'{h:02d}:{m:02d}:{s:02d}'

    # ── Per-session categories ─────────────────────────────────────────────────
    SESSION_CATEGORIES = {
        'longest_life':  ('longest_life_sec',  'DESC', 'min_deaths', 0),
        'true_grit':     ('true_death_rate',    'ASC',  'min_deaths', 5),
        'death_machine': ('session_deaths',     'DESC', 'min_deaths', 1),
        'hollow_lord':   ('time_in_hollow_sec', 'DESC', 'min_deaths', 1),
        'hollow_depth':  ('hollow_streak',      'DESC', 'min_deaths', 1),
        'boss_slayer':   ('bosses_defeated',    'DESC', 'min_deaths', 1),
        # Hardcore per-session category
        'hc_score':      ('hc_score',           'DESC', 'min_deaths', 0),
    }

    # Full category metadata for API consumers (desktop app, web UI)
    ALL_CATEGORIES = [
        # Per-session
        {'id': 'longest_life',      'name': 'Iron Tarnished',      'desc': 'Longest single life before dying',              'type': 'session',  'min_deaths': 0},
        {'id': 'true_grit',         'name': 'True Grit',           'desc': 'Lowest Deaths/Boss (min 5 deaths)',             'type': 'session',  'min_deaths': 5},
        {'id': 'death_machine',     'name': 'Death Machine',       'desc': 'Most deaths in a single session',              'type': 'session',  'min_deaths': 1},
        {'id': 'hollow_lord',       'name': 'Hollow Lord',         'desc': 'Most time spent in HOLLOW state',              'type': 'session',  'min_deaths': 1},
        {'id': 'hollow_depth',      'name': 'Hollow Depth',        'desc': 'Most times gone hollow in a single session',   'type': 'session',  'min_deaths': 1},
        {'id': 'boss_slayer',       'name': 'Boss Slayer',         'desc': 'Most bosses defeated in a single session',     'type': 'session',  'min_deaths': 1},
        {'id': 'glass_cannon',      'name': 'Glass Cannon',        'desc': 'Highest Deaths/Boss with 5+ bosses killed',    'type': 'session',  'min_deaths': 5},
        {'id': 'from_hollow_rising','name': 'From Hollow, Rising', 'desc': 'Most boss kills while in HOLLOW state',        'type': 'session',  'min_deaths': 1},
        # Lifetime
        {'id': 'tarnished_legend',  'name': 'Tarnished Legend',   'desc': 'Most bosses killed across all runs ever',       'type': 'lifetime', 'min_deaths': 0},
        {'id': 'undying',           'name': 'Undying',            'desc': 'Most completed runs with 0 deaths',             'type': 'lifetime', 'min_deaths': 0},
        {'id': 'veteran',           'name': 'Veteran',            'desc': 'Most completed runs total',                     'type': 'lifetime', 'min_deaths': 0},
        {'id': 'the_grind',         'name': 'The Grind',          'desc': 'Most total hours played across all runs',       'type': 'lifetime', 'min_deaths': 0},
        {'id': 'sisyphus',          'name': 'Sisyphus',           'desc': 'Most resets in a single session',              'type': 'lifetime', 'min_deaths': 0},
        # Hardcore
        {'id': 'hc_score',          'name': 'HC Score',           'desc': 'Highest point score in Hardcore mode (bosses + items = points, death ends run)', 'type': 'hardcore', 'min_deaths': 0},
        {'id': 'hc_completions',    'name': 'HC Completions',     'desc': 'Fastest full clear with 0 deaths in Hardcore mode', 'type': 'hardcore', 'min_deaths': 0},
        {'id': 'hc_perma',          'name': 'Perma Deaths',       'desc': 'Most Hardcore permadeaths - how many times did you die for good?', 'type': 'hardcore', 'min_deaths': 1},
    ]

    # If just requesting the category list (for UI building)
    if request.GET.get('list') == '1':
        return JsonResponse({'categories': ALL_CATEGORIES})

    # ── Lifetime aggregate categories ──────────────────────────────────────────
    LIFETIME_CATEGORIES = {
        'tarnished_legend', 'undying', 'veteran',
        'the_grind', 'glass_cannon', 'from_hollow_rising', 'sisyphus',
        'hc_perma', 'hc_completions',
    }

    with get_db_session() as db:
        if category in LIFETIME_CATEGORIES:
            # These aggregate across ALL completed sessions per user
            is_personal = (scope == 'personal' and uid)

            if category == 'tarnished_legend':
                # Total bosses killed across all sessions
                sql = f"""
                    SELECT u.username, SUM(le.bosses_defeated) as total_bosses,
                           COUNT(le.id) as run_count, u.id as uid
                    FROM sl_leaderboard_entries le
                    JOIN web_users u ON u.id = le.user_id
                    WHERE le.game=:g AND u.is_banned=0
                    {'AND le.user_id=:uid' if is_personal else ''}
                    GROUP BY le.user_id, u.username
                    HAVING total_bosses > 0
                    ORDER BY total_bosses DESC LIMIT {'50' if is_personal else '100'}
                """
                params = {'g': game, **({'uid': uid} if is_personal else {})}
                rows = db.execute(text(sql), params).fetchall()
                return JsonResponse({'entries': [
                    {'rank': i+1, 'username': r[0], 'value': r[1] or 0,
                     'value_fmt': str(r[1] or 0), 'run_count': r[2] or 0,
                     'label': 'Total Bosses Killed'}
                    for i, r in enumerate(rows)
                ], 'category': category, 'game': game, 'scope': scope})

            elif category == 'undying':
                # Most deathless completed runs (deaths=0)
                sql = f"""
                    SELECT u.username, COUNT(s.id) as deathless_runs, u.id as uid
                    FROM sl_collection_sessions s
                    JOIN web_users u ON u.id = s.user_id
                    WHERE s.game=:g AND s.ended_at IS NOT NULL
                      AND s.death_count = 0 AND u.is_banned=0
                    {'AND s.user_id=:uid' if is_personal else 'AND s.is_public=1'}
                    GROUP BY s.user_id, u.username
                    HAVING deathless_runs > 0
                    ORDER BY deathless_runs DESC LIMIT {'50' if is_personal else '100'}
                """
                params = {'g': game, **({'uid': uid} if is_personal else {})}
                rows = db.execute(text(sql), params).fetchall()
                return JsonResponse({'entries': [
                    {'rank': i+1, 'username': r[0], 'value': r[1] or 0,
                     'value_fmt': str(r[1] or 0), 'label': 'Deathless Runs'}
                    for i, r in enumerate(rows)
                ], 'category': category, 'game': game, 'scope': scope})

            elif category == 'veteran':
                # Most completed runs total
                sql = f"""
                    SELECT u.username, COUNT(s.id) as total_runs,
                           SUM(s.death_count) as total_deaths
                    FROM sl_collection_sessions s
                    JOIN web_users u ON u.id = s.user_id
                    WHERE s.game=:g AND s.ended_at IS NOT NULL AND u.is_banned=0
                    {'AND s.user_id=:uid' if is_personal else 'AND s.is_public=1'}
                    GROUP BY s.user_id, u.username
                    HAVING total_runs > 0
                    ORDER BY total_runs DESC LIMIT {'50' if is_personal else '100'}
                """
                params = {'g': game, **({'uid': uid} if is_personal else {})}
                rows = db.execute(text(sql), params).fetchall()
                return JsonResponse({'entries': [
                    {'rank': i+1, 'username': r[0], 'value': r[1] or 0,
                     'value_fmt': str(r[1] or 0), 'total_deaths': r[2] or 0,
                     'label': 'Completed Runs'}
                    for i, r in enumerate(rows)
                ], 'category': category, 'game': game, 'scope': scope})

            elif category == 'the_grind':
                # Most total hours played across all runs
                sql = f"""
                    SELECT u.username,
                           SUM(s.listener_session_sec) as total_sec,
                           COUNT(s.id) as run_count
                    FROM sl_collection_sessions s
                    JOIN web_users u ON u.id = s.user_id
                    WHERE s.game=:g AND s.ended_at IS NOT NULL AND u.is_banned=0
                      AND s.listener_session_sec > 0
                    {'AND s.user_id=:uid' if is_personal else 'AND s.is_public=1'}
                    GROUP BY s.user_id, u.username
                    HAVING total_sec > 0
                    ORDER BY total_sec DESC LIMIT {'50' if is_personal else '100'}
                """
                params = {'g': game, **({'uid': uid} if is_personal else {})}
                rows = db.execute(text(sql), params).fetchall()
                return JsonResponse({'entries': [
                    {'rank': i+1, 'username': r[0], 'value': r[1] or 0,
                     'value_fmt': fmt(r[1] or 0), 'run_count': r[2] or 0,
                     'label': 'Total Time Played'}
                    for i, r in enumerate(rows)
                ], 'category': category, 'game': game, 'scope': scope})

            elif category == 'glass_cannon':
                # Highest Deaths/Boss with at least 5 bosses killed - chaos meets skill
                sql = f"""
                    SELECT le.username, le.true_death_rate, le.bosses_defeated,
                           le.session_deaths, le.longest_life_sec
                    FROM sl_leaderboard_entries le
                    JOIN web_users u ON u.id = le.user_id
                    WHERE le.game=:g AND le.bosses_defeated >= 5
                      AND le.session_deaths >= 5 AND u.is_banned=0
                    {'AND le.user_id=:uid' if is_personal else ''}
                    ORDER BY le.true_death_rate DESC, le.bosses_defeated DESC
                    LIMIT {'50' if is_personal else '100'}
                """
                params = {'g': game, **({'uid': uid} if is_personal else {})}
                rows = db.execute(text(sql), params).fetchall()
                return JsonResponse({'entries': [
                    {'rank': i+1, 'username': r[0],
                     'value': round(r[1] or 0, 1),
                     'value_fmt': f'{round(r[1] or 0, 1)}/boss',
                     'bosses_defeated': r[2] or 0,
                     'session_deaths': r[3] or 0,
                     'longest_life_fmt': fmt(r[4] or 0),
                     'label': 'Deaths/Boss'}
                    for i, r in enumerate(rows)
                ], 'category': category, 'game': game, 'scope': scope})

            elif category == 'from_hollow_rising':
                # Most boss kills while in HOLLOW state in a single session
                sql = f"""
                    SELECT le.username, le.hollow_boss_kills,
                           le.hollow_streak, le.bosses_defeated
                    FROM sl_leaderboard_entries le
                    JOIN web_users u ON u.id = le.user_id
                    WHERE le.game=:g AND le.hollow_boss_kills > 0 AND u.is_banned=0
                    {'AND le.user_id=:uid' if is_personal else ''}
                    ORDER BY le.hollow_boss_kills DESC LIMIT {'50' if is_personal else '100'}
                """
                params = {'g': game, **({'uid': uid} if is_personal else {})}
                rows = db.execute(text(sql), params).fetchall()
                return JsonResponse({'entries': [
                    {'rank': i+1, 'username': r[0], 'value': r[1] or 0,
                     'value_fmt': str(r[1] or 0),
                     'hollow_streak': r[2] or 0,
                     'bosses_total': r[3] or 0,
                     'label': 'Bosses Killed While Hollow'}
                    for i, r in enumerate(rows)
                ], 'category': category, 'game': game, 'scope': scope})

            elif category == 'sisyphus':
                # Most resets in a single session (tracked via reset_count on sessions)
                sql = f"""
                    SELECT u.username, MAX(s.reset_count) as max_resets,
                           SUM(s.reset_count) as total_resets
                    FROM sl_collection_sessions s
                    JOIN web_users u ON u.id = s.user_id
                    WHERE s.game=:g AND s.ended_at IS NOT NULL
                      AND s.reset_count > 0 AND u.is_banned=0
                    {'AND s.user_id=:uid' if is_personal else 'AND s.is_public=1'}
                    GROUP BY s.user_id, u.username
                    HAVING max_resets > 0
                    ORDER BY max_resets DESC LIMIT {'50' if is_personal else '100'}
                """
                params = {'g': game, **({'uid': uid} if is_personal else {})}
                rows = db.execute(text(sql), params).fetchall()
                return JsonResponse({'entries': [
                    {'rank': i+1, 'username': r[0], 'value': r[1] or 0,
                     'value_fmt': str(r[1] or 0),
                     'total_resets': r[2] or 0,
                     'label': 'Most Resets in One Session'}
                    for i, r in enumerate(rows)
                ], 'category': category, 'game': game, 'scope': scope})

            elif category == 'hc_perma':
                # Lifetime total HC permadeaths - how many HC runs ended in death across all time
                sql = f"""
                    SELECT u.username, COUNT(s.id) as perma_deaths,
                           SUM(s.hc_score) as total_hc_score
                    FROM sl_collection_sessions s
                    JOIN web_users u ON u.id = s.user_id
                    WHERE s.game=:g AND s.ended_at IS NOT NULL
                      AND s.is_hardcore=1 AND s.death_count >= 1
                      AND u.is_banned=0
                    {'AND s.user_id=:uid' if is_personal else 'AND s.is_public=1'}
                    GROUP BY s.user_id, u.username
                    HAVING perma_deaths > 0
                    ORDER BY perma_deaths DESC LIMIT {'50' if is_personal else '100'}
                """
                params = {'g': game, **({'uid': uid} if is_personal else {})}
                rows = db.execute(text(sql), params).fetchall()
                return JsonResponse({'entries': [
                    {'rank': i+1, 'username': r[0], 'value': r[1] or 0,
                     'value_fmt': str(r[1] or 0),
                     'total_hc_score': r[2] or 0,
                     'label': 'Perma-Deaths'}
                    for i, r in enumerate(rows)
                ], 'category': category, 'game': game, 'scope': scope})

            elif category == 'hc_completions':
                # Fastest deathless HC full clears - lifetime, ordered by best time
                sql = f"""
                    SELECT u.username, MIN(s.listener_session_sec) as best_time,
                           COUNT(s.id) as total_clears, MAX(s.hc_score) as best_score
                    FROM sl_collection_sessions s
                    JOIN web_users u ON u.id = s.user_id
                    WHERE s.game=:g AND s.ended_at IS NOT NULL
                      AND s.is_hardcore=1 AND s.hc_completed=1
                      AND s.death_count=0 AND u.is_banned=0
                    {'AND s.user_id=:uid' if is_personal else 'AND s.is_public=1'}
                    GROUP BY s.user_id, u.username
                    HAVING total_clears > 0
                    ORDER BY best_time ASC LIMIT {'50' if is_personal else '100'}
                """
                params = {'g': game, **({'uid': uid} if is_personal else {})}
                rows = db.execute(text(sql), params).fetchall()
                return JsonResponse({'entries': [
                    {'rank': i+1, 'username': r[0], 'value': r[1] or 0,
                     'value_fmt': _fmt_time(r[1] or 0),
                     'session_dur_fmt': _fmt_time(r[1] or 0),
                     'total_clears': r[2] or 0,
                     'hc_score': r[3] or 0,
                     'label': 'Best Clear Time'}
                    for i, r in enumerate(rows)
                ], 'category': category, 'game': game, 'scope': scope})

        # ── Per-session query ──────────────────────────────────────────────────
        col, direction, _, min_deaths = SESSION_CATEGORIES.get(
            category, ('longest_life_sec', 'DESC', 'min_deaths', 0)
        )
        is_personal = (scope == 'personal' and uid)
        death_filter = f"AND session_deaths >= {int(min_deaths)}" if min_deaths > 0 else ""

        # Hardcore categories require is_hardcore=1 + special filters
        hc_filter = ""
        if category in ('hc_score', 'hc_completions', 'hc_perma'):
            hc_filter = "AND is_hardcore=1"
            if category == 'hc_completions':
                hc_filter += " AND hc_completed=1 AND session_deaths=0"
            elif category == 'hc_perma':
                hc_filter += " AND session_deaths >= 1"

        all_filters = f"{death_filter} {hc_filter}"

        if is_personal:
            rows = db.execute(text(f"""
                SELECT username, session_deaths, total_survival_sec, longest_life_sec,
                       true_death_rate, hollow_streak, time_in_hollow_sec,
                       bosses_defeated, session_duration_sec, game, game_mode, created_at,
                       hc_score, is_hardcore, hc_completed
                FROM sl_leaderboard_entries
                WHERE user_id=:uid AND game=:g {all_filters}
                ORDER BY {col} {direction} LIMIT 50
            """), {'uid': uid, 'g': game}).fetchall()
        else:
            # Community: one best entry per user
            rows = db.execute(text(f"""
                SELECT le.username, le.session_deaths, le.total_survival_sec, le.longest_life_sec,
                       le.true_death_rate, le.hollow_streak, le.time_in_hollow_sec,
                       le.bosses_defeated, le.session_duration_sec, le.game, le.game_mode, le.created_at,
                       le.hc_score, le.is_hardcore, le.hc_completed
                FROM sl_leaderboard_entries le
                INNER JOIN (
                    SELECT user_id, {direction == 'DESC' and 'MAX' or 'MIN'}({col}) as best_val
                    FROM sl_leaderboard_entries
                    WHERE game=:g {all_filters}
                    GROUP BY user_id
                ) best ON le.user_id = best.user_id AND le.{col} = best.best_val
                WHERE le.game=:g {all_filters}
                GROUP BY le.user_id
                ORDER BY le.{col} {direction} LIMIT 100
            """), {'g': game}).fetchall()

    return JsonResponse({'entries': [
        {
            'rank':             i + 1,
            'username':         r[0],
            'session_deaths':   r[1] or 0,
            'survival_fmt':     fmt(r[2]),
            'longest_life_fmt': fmt(r[3]),
            'true_death_rate':  round(r[4] or 0, 1),
            'hollow_streak':    r[5] or 0,
            'hollow_time_fmt':  fmt(r[6]),
            'bosses_defeated':  r[7] or 0,
            'session_dur_fmt':  fmt(r[8]),
            'game':             r[9],
            'game_mode':        r[10] or '',
            'created_at':       r[11],
            'hc_score':         r[12] if len(r) > 12 else 0,
            'is_hardcore':      bool(r[13]) if len(r) > 13 else False,
            'hc_completed':     bool(r[14]) if len(r) > 14 else False,
        }
        for i, r in enumerate(rows)
    ], 'category': category, 'game': game, 'scope': scope})


@require_http_methods(['GET'])
def api_sl_leaderboards(request):
    """Return live personal or public SoulsLike run rankings.

    Active runs are ranked from their authoritative tracking rows. Completed
    runs remain in the same result, so ending a run freezes its final values
    instead of creating a separate leaderboard-only copy.
    """
    category = request.GET.get('category', 'longest_life')[:30]
    game = request.GET.get('game', 'all')[:32]
    scope = request.GET.get('scope', 'community')[:20]
    if game not in {'all', 'elden_ring', 'err'}:
        game = 'all'
    if scope not in {'personal', 'community'}:
        scope = 'community'

    uid = _owner_uid_from_request(request)
    if scope == 'personal' and not uid:
        return JsonResponse({'error': 'QuestLog account required'}, status=401)

    def fmt(seconds):
        seconds = int(seconds or 0)
        hours = seconds // 3600
        minutes = (seconds % 3600) // 60
        remainder = seconds % 60
        return f'{hours:02d}:{minutes:02d}:{remainder:02d}'

    categories = [
        {'id': 'longest_life', 'name': 'Iron Tarnished', 'desc': 'Longest single life before dying', 'type': 'session', 'min_deaths': 0},
        {'id': 'true_grit', 'name': 'True Grit', 'desc': 'Lowest Deaths/Boss (min 5 deaths)', 'type': 'session', 'min_deaths': 5},
        {'id': 'death_machine', 'name': 'Death Machine', 'desc': 'Most deaths in a single run', 'type': 'session', 'min_deaths': 1},
        {'id': 'hollow_lord', 'name': 'Hollow Lord', 'desc': 'Most time spent in HOLLOW state', 'type': 'session', 'min_deaths': 1},
        {'id': 'hollow_depth', 'name': 'Hollow Depth', 'desc': 'Most times gone hollow in a single run', 'type': 'session', 'min_deaths': 1},
        {'id': 'boss_slayer', 'name': 'Boss Slayer', 'desc': 'Most bosses defeated in a single run', 'type': 'session', 'min_deaths': 1},
        {'id': 'glass_cannon', 'name': 'Glass Cannon', 'desc': 'Highest Deaths/Boss with 5+ bosses killed', 'type': 'session', 'min_deaths': 5},
        {'id': 'from_hollow_rising', 'name': 'From Hollow, Rising', 'desc': 'Most boss kills while in HOLLOW state', 'type': 'session', 'min_deaths': 1},
        {'id': 'clean_victory', 'name': 'Clean Victory', 'desc': 'Fewest deaths to one boss before defeating it', 'type': 'session', 'min_deaths': 0},
        {'id': 'tarnished_legend', 'name': 'Tarnished Legend', 'desc': 'Most bosses killed across all runs', 'type': 'lifetime', 'min_deaths': 0},
        {'id': 'undying', 'name': 'Undying', 'desc': 'Most completed runs with 0 deaths', 'type': 'lifetime', 'min_deaths': 0},
        {'id': 'veteran', 'name': 'Veteran', 'desc': 'Most completed runs total', 'type': 'lifetime', 'min_deaths': 0},
        {'id': 'the_grind', 'name': 'The Grind', 'desc': 'Most total hours played across all runs', 'type': 'lifetime', 'min_deaths': 0},
        {'id': 'sisyphus', 'name': 'Sisyphus', 'desc': 'Most deaths to one boss before defeating it', 'type': 'session', 'min_deaths': 1},
        {'id': 'hc_score', 'name': 'HC Score', 'desc': 'Highest point score in Hardcore mode', 'type': 'hardcore', 'min_deaths': 0},
        {'id': 'hc_completions', 'name': 'HC Completions', 'desc': 'Fastest full clear with 0 deaths in Hardcore mode', 'type': 'hardcore', 'min_deaths': 0},
        {'id': 'hc_perma', 'name': 'Perma Deaths', 'desc': 'Most Hardcore permadeaths', 'type': 'hardcore', 'min_deaths': 1},
    ]
    if request.GET.get('list') == '1':
        return JsonResponse({'categories': categories})
    valid_categories = {item['id'] for item in categories}
    if category not in valid_categories:
        category = 'longest_life'

    with get_db_session() as db:
        run_rows = _sl_leaderboard_session_rows(
            db,
            game,
            scope,
            uid,
            include_boss_records=category in {'sisyphus', 'clean_victory'},
        )

    active_count = sum(1 for row in run_rows if row['is_live'])

    def response(entries):
        for index, entry in enumerate(entries):
            entry['rank'] = index + 1
        return JsonResponse({
            'entries': entries,
            'category': category,
            'game': game,
            'scope': scope,
            'active_count': active_count,
            'live': True,
            'refresh_after': 10,
        })

    def session_payload(row):
        return {
            'username': row['username'],
            'profile_url': f"/u/{row['username']}/",
            'run_url': f"/soulslike/runs/{row['session_token']}/",
            'build_name': row.get('build_name') or '',
            'build_url': (
                '/soulslike/builder/?view='
                f"{row['build_share_token']}&game="
                f"{'err' if row['game_mode'] == 'err' else 'elden_ring'}"
                if row.get('build_share_token') else ''
            ),
            'session_deaths': int(row['session_deaths'] or 0),
            'survival_fmt': fmt(row['total_survival_sec']),
            'longest_life_fmt': fmt(row['longest_life_sec']),
            'true_death_rate': row['true_death_rate'],
            'hollow_streak': int(row['hollow_streak'] or 0),
            'hollow_time_fmt': fmt(row['time_in_hollow_sec']),
            'bosses_defeated': int(row['bosses_defeated'] or 0),
            'session_dur_fmt': fmt(row['session_duration_sec']),
            'game': row['game'],
            'game_mode': row['game_mode'],
            'created_at': row['created_at'],
            'hc_score': int(row['hc_score'] or 0),
            'is_hardcore': bool(row['is_hardcore']),
            'hc_completed': bool(row['hc_completed']),
            'is_live': bool(row['is_live']),
        }

    if category in {
        'glass_cannon', 'from_hollow_rising', 'sisyphus', 'clean_victory'
    }:
        ranked = _sl_rank_session_rows(run_rows, category, scope)
        entries = []
        for row in ranked:
            entry = session_payload(row)
            if category == 'glass_cannon':
                entry.update({
                    'value': row['true_death_rate'],
                    'value_fmt': f"{row['true_death_rate']}/boss",
                    'label': 'Deaths/Boss',
                })
            elif category == 'from_hollow_rising':
                value = int(row['hollow_boss_kills'] or 0)
                entry.update({
                    'value': value,
                    'value_fmt': str(value),
                    'bosses_total': int(row['bosses_defeated'] or 0),
                    'label': 'Bosses Killed While Hollow',
                })
            elif category == 'sisyphus':
                value = int(row['hardest_boss_deaths'] or 0)
                entry.update({
                    'value': value,
                    'value_fmt': str(value),
                    'boss_name': row['hardest_boss_name'],
                    'boss_key': row['hardest_boss_key'],
                    'label': 'Deaths Before Victory',
                })
            else:
                value = int(row['cleanest_boss_deaths'] or 0)
                entry.update({
                    'value': value,
                    'value_fmt': str(value),
                    'boss_name': row['cleanest_boss_name'],
                    'boss_key': row['cleanest_boss_key'],
                    'label': 'Deaths Before Victory',
                })
            entries.append(entry)
        return response(entries)

    lifetime_categories = {
        'tarnished_legend', 'undying', 'veteran', 'the_grind',
        'hc_perma', 'hc_completions',
    }
    if category in lifetime_categories:
        grouped = {}
        for row in run_rows:
            player = grouped.setdefault(row['user_id'], {
                'username': row['username'],
                'rows': [],
                'is_live': False,
            })
            player['rows'].append(row)
            player['is_live'] = player['is_live'] or row['is_live']

        entries = []
        for player in grouped.values():
            rows = player['rows']
            completed = [row for row in rows if not row['is_live']]
            representative = next(
                (row for row in rows if row['is_live']),
                rows[0],
            )
            base = {
                'username': player['username'],
                'profile_url': f"/u/{player['username']}/",
                'run_url': (
                    f"/soulslike/runs/{representative['session_token']}/"
                ),
                'build_name': representative.get('build_name') or '',
                'build_url': (
                    '/soulslike/builder/?view='
                    f"{representative['build_share_token']}&game="
                    f"{'err' if representative['game_mode'] == 'err' else 'elden_ring'}"
                    if representative.get('build_share_token') else ''
                ),
                'is_live': bool(player['is_live']),
                'game_modes': sorted({
                    'err' if row['game_mode'] == 'err' else 'elden_ring'
                    for row in rows
                }),
            }
            if category == 'tarnished_legend':
                value = sum(int(row['bosses_defeated'] or 0) for row in rows)
                if value:
                    entries.append({
                        **base,
                        'value': value,
                        'value_fmt': str(value),
                        'run_count': len(rows),
                        'label': 'Total Bosses Killed',
                    })
            elif category == 'undying':
                value = sum(
                    1 for row in completed if row['session_deaths'] == 0
                )
                if value:
                    entries.append({
                        **base,
                        'is_live': False,
                        'value': value,
                        'value_fmt': str(value),
                        'label': 'Deathless Runs',
                    })
            elif category == 'veteran':
                value = len(completed)
                if value:
                    entries.append({
                        **base,
                        'is_live': False,
                        'value': value,
                        'value_fmt': str(value),
                        'total_deaths': sum(
                            int(row['session_deaths'] or 0)
                            for row in completed
                        ),
                        'label': 'Completed Runs',
                    })
            elif category == 'the_grind':
                value = sum(
                    int(row['session_duration_sec'] or 0) for row in rows
                )
                if value:
                    entries.append({
                        **base,
                        'value': value,
                        'value_fmt': fmt(value),
                        'run_count': len(rows),
                        'label': 'Total Time Played',
                    })
            elif category == 'hc_perma':
                eligible = [
                    row for row in completed
                    if row['is_hardcore'] and row['session_deaths'] >= 1
                ]
                value = len(eligible)
                if value:
                    entries.append({
                        **base,
                        'is_live': False,
                        'value': value,
                        'value_fmt': str(value),
                        'total_hc_score': sum(
                            int(row['hc_score'] or 0) for row in eligible
                        ),
                        'label': 'Perma-Deaths',
                    })
            elif category == 'hc_completions':
                eligible = [
                    row for row in completed
                    if row['is_hardcore']
                    and row['hc_completed']
                    and row['session_deaths'] == 0
                ]
                if eligible:
                    best = min(
                        eligible,
                        key=lambda row: int(row['session_duration_sec'] or 0),
                    )
                    value = int(best['session_duration_sec'] or 0)
                    entries.append({
                        **base,
                        'is_live': False,
                        'value': value,
                        'value_fmt': fmt(value),
                        'session_dur_fmt': fmt(value),
                        'total_clears': len(eligible),
                        'hc_score': max(
                            int(row['hc_score'] or 0) for row in eligible
                        ),
                        'label': 'Best Clear Time',
                    })

        entries.sort(
            key=lambda entry: entry['value'],
            reverse=category != 'hc_completions',
        )
        limit = 50 if scope == 'personal' else 100
        return response(entries[:limit])

    ranked = _sl_rank_session_rows(run_rows, category, scope)
    return response([session_payload(row) for row in ranked])


def _linked_run_build_action(
    db, *, build_id, owner_user_id, game, game_mode, is_owner, build_name='',
):
    """Resolve an editable owner link or public read-only build link."""
    if game == 'ffxiv':
        return None
    build_id = safe_int(build_id, None, 1)
    build_name = sanitize_text(str(build_name or '')[:200])
    if not build_id and not build_name:
        return None

    if game == 'remnant_2':
        row = db.execute(text("""
            SELECT id AS build_id, share_token, is_public,
                   NULL AS total_level, playstyle AS playstyle_tag
            FROM r2_builds
            WHERE user_id=:owner_user_id
              AND (id=:build_id OR name=:build_name)
            ORDER BY (id=:build_id) DESC, updated_at DESC
            LIMIT 1
        """), {
            'build_id': build_id,
            'build_name': build_name,
            'owner_user_id': owner_user_id,
        }).mappings().first()
        builder_path = '/soulslike/builder/'
        builder_game = 'remnant_2'
    elif game == 'nrftw':
        row = db.execute(text("""
            SELECT share_token, is_public, NULL AS total_level, playstyle_tag
            FROM sl_builds_v2
            WHERE user_id=:owner_user_id
              AND game_key='no_rest_for_the_wicked'
              AND (id=:build_id OR name=:build_name)
            ORDER BY (id=:build_id) DESC, updated_at DESC
            LIMIT 1
        """), {
            'build_id': build_id,
            'build_name': build_name,
            'owner_user_id': owner_user_id,
        }).mappings().first()
        builder_path = '/soulslike/builder/'
        builder_game = 'nrftw'
    elif game == 'mortal_shell_2':
        row = db.execute(text("""
            SELECT id AS build_id, share_token, is_public, NULL AS total_level,
                   NULL AS playstyle_tag
            FROM ms2_builds
            WHERE user_id=:owner_user_id
              AND (id=:build_id OR name=:build_name)
            ORDER BY (id=:build_id) DESC, updated_at DESC
            LIMIT 1
        """), {
            'build_id': build_id,
            'build_name': build_name,
            'owner_user_id': owner_user_id,
        }).mappings().first()
        builder_path = '/soulslike/builder/'
        builder_game = 'mortal_shell_2'
    elif game == 'crimson_desert':
        row = db.execute(text("""
            SELECT id AS build_id, share_token, is_public, NULL AS total_level,
                   NULL AS playstyle_tag
            FROM cd_builds
            WHERE user_id=:owner_user_id
              AND (id=:build_id OR name=:build_name)
            ORDER BY (id=:build_id) DESC, updated_at DESC
            LIMIT 1
        """), {
            'build_id': build_id,
            'build_name': build_name,
            'owner_user_id': owner_user_id,
        }).mappings().first()
        builder_path = '/soulslike/builder/'
        builder_game = 'crimson_desert'
    elif game == 'dragons_dogma_2':
        row = db.execute(text("""
            SELECT id AS build_id, share_token, is_public,
                   NULL AS total_level, NULL AS playstyle_tag
            FROM sl_wiki_builds
            WHERE user_id=:owner_user_id AND game_id='dragons_dogma_2'
              AND (id=:build_id OR name=:build_name)
            ORDER BY (id=:build_id) DESC, updated_at DESC LIMIT 1
        """), {
            'build_id': build_id,
            'build_name': build_name,
            'owner_user_id': owner_user_id,
        }).mappings().first()
        builder_path = '/soulslike/builder/'
        builder_game = 'dragons_dogma_2'
    elif game == 'enshrouded':
        row = db.execute(text("""
            SELECT id AS build_id, share_token, is_public,
                   NULL AS total_level, NULL AS playstyle_tag
            FROM sl_wiki_builds
            WHERE user_id=:owner_user_id AND game_id='enshrouded'
              AND (id=:build_id OR name=:build_name)
            ORDER BY (id=:build_id) DESC, updated_at DESC LIMIT 1
        """), {
            'build_id': build_id,
            'build_name': build_name,
            'owner_user_id': owner_user_id,
        }).mappings().first()
        builder_path = '/survival/enshrouded/builder/'
        builder_game = 'enshrouded'
    else:
        table_name = 'sl_err_builds' if game_mode == 'err' else 'sl_er_builds'
        row = db.execute(text(f"""
            SELECT share_token, is_public, total_level, playstyle_tag
            FROM {table_name}
            WHERE user_id=:owner_user_id
              AND (id=:build_id OR BINARY name=BINARY :build_name)
            ORDER BY (id=:build_id) DESC, updated_at DESC
            LIMIT 1
        """), {
            'build_id': build_id,
            'build_name': build_name,
            'owner_user_id': owner_user_id,
        }).mappings().first()
        builder_path = '/soulslike/builder/'
        builder_game = 'err' if game_mode == 'err' else 'elden_ring'

    if not row or not row.get('share_token'):
        return None
    if not is_owner and not bool(row.get('is_public')):
        return None

    mode = 'load' if is_owner else 'view'
    suffix = '' if is_owner else '#build-community'
    return {
        'url': (
            f"{builder_path}?build={row['build_id']}"
            if builder_game == 'enshrouded' and is_owner
            else f"{builder_path}?view={row['share_token']}"
            if builder_game == 'enshrouded'
            else f"{builder_path}?game={builder_game}&build={row['build_id']}"
            if builder_game in {'crimson_desert', 'dragons_dogma_2'} and is_owner
            else f"/soulslike/crimson-desert/builds/{row['share_token']}/{suffix}"
            if builder_game == 'crimson_desert'
            else f"{builder_path}?game=dragons_dogma_2&view={row['share_token']}"
            if builder_game == 'dragons_dogma_2'
            else f"{builder_path}?{mode}={row['share_token']}"
                 f"&game={builder_game}{suffix}"
        ),
        'label': 'Open Build' if is_owner else 'View Community Build',
        'is_owner_path': bool(is_owner),
        'level': row.get('total_level'),
        'playstyle': row.get('playstyle_tag') or '',
        'share_token': row['share_token'],
        'builder_game': builder_game,
    }


def _owned_journey_build_choices(db, *, user_id, game, game_mode):
    """Return only compatible owned builds that may be linked to a Journey."""
    if game == 'mortal_shell_2':
        query, params = (
            "SELECT id, name FROM ms2_builds WHERE user_id=:uid ORDER BY updated_at DESC LIMIT 100",
            {'uid': user_id},
        )
    elif game == 'crimson_desert':
        query, params = (
            "SELECT id, name FROM cd_builds WHERE user_id=:uid ORDER BY updated_at DESC LIMIT 100",
            {'uid': user_id},
        )
    elif game == 'dragons_dogma_2':
        query, params = (
            "SELECT id, name FROM sl_wiki_builds WHERE user_id=:uid "
            "AND game_id='dragons_dogma_2' ORDER BY updated_at DESC LIMIT 100",
            {'uid': user_id},
        )
    elif game == 'enshrouded':
        query, params = (
            "SELECT id, name FROM sl_wiki_builds WHERE user_id=:uid "
            "AND game_id='enshrouded' ORDER BY updated_at DESC LIMIT 100",
            {'uid': user_id},
        )
    elif game == 'nrftw':
        query, params = (
            "SELECT id, name FROM sl_builds_v2 WHERE user_id=:uid "
            "AND game_key='no_rest_for_the_wicked' ORDER BY updated_at DESC LIMIT 100",
            {'uid': user_id},
        )
    elif game == 'remnant_2':
        query, params = (
            "SELECT id, name FROM r2_builds WHERE user_id=:uid ORDER BY updated_at DESC LIMIT 100",
            {'uid': user_id},
        )
    else:
        table_name = 'sl_err_builds' if game_mode == 'err' else 'sl_er_builds'
        query, params = (
            f"SELECT id, name FROM {table_name} WHERE user_id=:uid ORDER BY updated_at DESC LIMIT 100",
            {'uid': user_id},
        )
    try:
        rows = db.execute(text(query), params).fetchall()
    except SQLAlchemyError:
        logger.warning(
            'Compatible Journey builds unavailable for %s/%s',
            game,
            game_mode,
            exc_info=True,
        )
        return []
    return [
        {'id': int(row[0]), 'name': str(row[1] or 'Untitled build')}
        for row in rows
    ]


def builder_journey_context(request, game_key):
    """Return active Journeys compatible with one builder.

    The query parameter is only a preselection hint. Ownership, state and game
    scope are resolved on the server before a token is returned to a template.
    """
    normalized_key = str(game_key or '').strip().casefold()
    game_labels = {
        'elden_ring': 'Elden Ring',
        'err': 'Elden Ring Reforged',
        'nrftw': 'No Rest for the Wicked',
        'mortal_shell_2': 'Mortal Shell II',
        'crimson_desert': 'Crimson Desert',
        'remnant_2': 'Remnant II',
        'dragons_dogma_2': "Dragon's Dogma 2",
        'enshrouded': 'Enshrouded',
    }
    empty = {
        'builder_journeys': [],
        'builder_linked_journeys': [],
        'connected_builder_journey': None,
        'selected_journey_token': '',
        'builder_game_label': game_labels.get(normalized_key, 'this game'),
    }
    if not getattr(request, 'web_user', None):
        return empty
    scopes = {
        'elden_ring': ('elden_ring', 'vanilla'),
        'err': ('elden_ring', 'err'),
        'nrftw': ('nrftw', 'early_access'),
        'mortal_shell_2': ('mortal_shell_2', 'retail'),
        'crimson_desert': ('crimson_desert', 'retail'),
        'remnant_2': ('remnant_2', 'retail'),
        'dragons_dogma_2': ('dragons_dogma_2', 'vanilla'),
        'enshrouded': ('enshrouded', 'retail'),
    }
    scope = scopes.get(normalized_key)
    if not scope:
        return empty
    requested = str(request.GET.get('journey') or '')[:64]
    if requested and not re.fullmatch(r'[A-Za-z0-9_-]{8,64}', requested):
        requested = ''
    game, game_mode = scope
    load_token = str(request.GET.get('load') or '')[:64]
    load_id = safe_int(request.GET.get('build'), None, 1)
    current_build_id = None
    try:
        with get_db_session() as db:
            if normalized_key in {'elden_ring', 'err'} and load_token:
                table_name = (
                    'sl_err_builds' if normalized_key == 'err'
                    else 'sl_er_builds'
                )
                current_build_id = safe_int(db.execute(text(f"""
                    SELECT id FROM {table_name}
                    WHERE share_token=:token AND user_id=:uid LIMIT 1
                """), {
                    'token': load_token,
                    'uid': request.web_user.id,
                }).scalar(), None, 1)
            elif normalized_key == 'nrftw' and load_token:
                current_build_id = safe_int(db.execute(text("""
                    SELECT id FROM sl_builds_v2
                    WHERE share_token=:token AND user_id=:uid
                      AND game_key='no_rest_for_the_wicked'
                    LIMIT 1
                """), {
                    'token': load_token,
                    'uid': request.web_user.id,
                }).scalar(), None, 1)
            elif normalized_key == 'remnant_2' and load_token:
                current_build_id = safe_int(db.execute(text("""
                    SELECT id FROM r2_builds
                    WHERE share_token=:token AND user_id=:uid LIMIT 1
                """), {
                    'token': load_token,
                    'uid': request.web_user.id,
                }).scalar(), None, 1)
            elif normalized_key in {'mortal_shell_2', 'crimson_desert'} and load_id:
                table_name = (
                    'ms2_builds' if normalized_key == 'mortal_shell_2'
                    else 'cd_builds'
                )
                current_build_id = safe_int(db.execute(text(f"""
                    SELECT id FROM {table_name}
                    WHERE id=:build_id AND user_id=:uid LIMIT 1
                """), {
                    'build_id': load_id,
                    'uid': request.web_user.id,
                }).scalar(), None, 1)
            elif normalized_key == 'dragons_dogma_2' and load_id:
                current_build_id = safe_int(db.execute(text("""
                    SELECT id FROM sl_wiki_builds
                    WHERE id=:build_id AND user_id=:uid
                      AND game_id='dragons_dogma_2' LIMIT 1
                """), {
                    'build_id': load_id,
                    'uid': request.web_user.id,
                }).scalar(), None, 1)
            elif normalized_key == 'enshrouded' and load_id:
                current_build_id = safe_int(db.execute(text("""
                    SELECT id FROM sl_wiki_builds
                    WHERE id=:build_id AND user_id=:uid
                      AND game_id='enshrouded' LIMIT 1
                """), {
                    'build_id': load_id,
                    'uid': request.web_user.id,
                }).scalar(), None, 1)
            rows = db.execute(text("""
                SELECT session_token, build_name, build_id, ended_at,
                       COALESCE(is_archived, 0) AS is_archived
                FROM sl_collection_sessions
                WHERE user_id=:uid
                  AND game=:game AND COALESCE(game_mode, 'vanilla')=:game_mode
                  AND COALESCE(is_archived, 0) != 2
                  AND (
                    ended_at IS NULL
                    OR (:current_build_id IS NOT NULL AND build_id=:current_build_id)
                  )
                ORDER BY started_at DESC
                LIMIT 100
            """), {
                'uid': request.web_user.id,
                'game': game,
                'game_mode': game_mode,
                'current_build_id': current_build_id,
            }).mappings().all()
    except SQLAlchemyError:
        logger.warning(
            'Builder Journey choices unavailable for %s', game_key,
            exc_info=True,
        )
        return empty
    connected_rows = [
        row for row in rows
        if current_build_id and safe_int(row.get('build_id'), None, 1) == current_build_id
    ]
    if len(connected_rows) > 1:
        logger.warning(
            'Build %s for %s is connected to %s Journeys; showing the newest',
            current_build_id,
            normalized_key,
            len(connected_rows),
        )
    connected = connected_rows[0] if connected_rows else None
    journeys = [
        {
            'token': str(row['session_token']),
            'name': str(row.get('build_name') or 'Untitled Journey'),
            'has_build': False,
        }
        for row in rows
        if not row.get('build_id')
        and row.get('ended_at') is None
        and int(row.get('is_archived') or 0) != 2
    ]
    linked_journeys = []
    if normalized_key in {'dragons_dogma_2', 'enshrouded'}:
        builder_base = (
            '/survival/enshrouded/builder/'
            if normalized_key == 'enshrouded'
            else '/soulslike/builder/?game=dragons_dogma_2'
        )
        linked_journeys = [
            {
                'token': str(row['session_token']),
                'name': str(row.get('build_name') or 'Untitled Journey'),
                'build_id': safe_int(row.get('build_id'), None, 1),
                'url': (
                    f"{builder_base}{'?' if normalized_key == 'enshrouded' else '&'}"
                    f"build={safe_int(row.get('build_id'), 0, 0)}"
                    f"&journey={row['session_token']}"
                ),
            }
            for row in rows
            if row.get('build_id')
            and row.get('ended_at') is None
            and int(row.get('is_archived') or 0) != 2
            and not (
                connected
                and row.get('session_token') == connected.get('session_token')
            )
        ]
    owned_tokens = {journey['token'] for journey in journeys}
    return {
        'builder_journeys': journeys,
        'builder_linked_journeys': linked_journeys,
        'connected_builder_journey': ({
            'token': str(connected['session_token']),
            'name': str(connected.get('build_name') or 'Untitled Journey'),
            'is_active': connected.get('ended_at') is None,
            'url': f"/soulslike/runs/{connected['session_token']}/",
        } if connected else None),
        'selected_journey_token': (
            requested if requested in owned_tokens else ''
        ),
        'builder_game_label': game_labels[normalized_key],
    }


def attach_owned_journey_build(
    db, *, user_id, token, build_id, replace=False,
):
    """Connect two owned, same-game records in one caller transaction."""
    source = db.execute(text("""
        SELECT id, game, game_mode, build_id
        FROM sl_collection_sessions
        WHERE session_token=:token AND user_id=:uid
          AND COALESCE(is_archived, 0) != 2
        LIMIT 1 FOR UPDATE
    """), {'token': token, 'uid': user_id}).mappings().first()
    if not source:
        return {'ok': False, 'status': 404, 'error': 'Journey not found.'}
    choices = _owned_journey_build_choices(
        db,
        user_id=user_id,
        game=source['game'],
        game_mode=source.get('game_mode') or 'vanilla',
    )
    if build_id not in {choice['id'] for choice in choices}:
        return {
            'ok': False,
            'status': 404,
            'error': 'That compatible build is not available.',
        }
    # Serialize the owner's compatible Journey set before enforcing the
    # one-build-to-one-Journey invariant. Completed Journeys remain part of
    # the build's history; starting NG+ requires a distinct saved build.
    other_connection = _locked_build_journey(
        db,
        user_id=user_id,
        game=source['game'],
        game_mode=source.get('game_mode') or 'vanilla',
        build_id=build_id,
        exclude_session_id=source['id'],
    )
    if other_connection:
        return {
            'ok': False,
            'status': 409,
            'code': 'build_already_connected',
            'error': (
                'This build is already connected to '
                f"{other_connection.get('build_name') or 'another Journey'}. "
                'Create a new build for a new Journey or NG+.'
            ),
            'journey_token': str(other_connection['session_token']),
        }
    existing_id = safe_int(source.get('build_id'), None, 1)
    if existing_id and existing_id != build_id and not replace:
        return {
            'ok': False,
            'status': 409,
            'error': (
                'This Journey already has a build. Confirm replacement first.'
            ),
            'code': 'replace_confirmation_required',
        }
    db.execute(text("""
        UPDATE sl_collection_sessions SET build_id=:build_id
        WHERE id=:session_id AND user_id=:uid
    """), {
        'build_id': build_id,
        'session_id': source['id'],
        'uid': user_id,
    })
    capture_run_build_snapshot(
        db,
        session_id=source['id'],
        user_id=user_id,
        game=source['game'],
        game_mode=source.get('game_mode') or 'vanilla',
        build_id=build_id,
        captured_at=int(time.time()),
    )
    return {'ok': True, 'build_id': build_id}


@api_login_required
@ratelimit(key='user', rate='20/h', method='POST', block=True)
@require_http_methods(['POST'])
def api_sl_journey_link_build(request, token):
    """Attach or replace one compatible owned build on an owned Journey."""
    try:
        data = json.loads(request.body or '{}')
    except (TypeError, ValueError, json.JSONDecodeError):
        return JsonResponse({'error': 'Invalid JSON'}, status=400)
    build_id = safe_int(data.get('build_id'), None, 1)
    if not build_id:
        return JsonResponse({'error': 'Choose a build to connect.'}, status=400)

    with get_db_session() as db:
        result = attach_owned_journey_build(
            db,
            user_id=request.web_user.id,
            token=token,
            build_id=build_id,
            replace=data.get('replace') is True,
        )
        if not result['ok']:
            return JsonResponse(
                {key: value for key, value in result.items()
                 if key not in {'ok', 'status'}},
                status=result['status'],
            )
        db.commit()
    return JsonResponse(result)


@add_web_user_context
def sl_run_detail(request, token):
    """Run detail - owner sees full controls; public runs visible to anyone; private = 404 for non-owners."""
    with get_db_session() as db:
        uid = request.web_user.id if request.web_user else None
        access = resolve_journey_read(db, token, uid)
        if access is None:
            raise Http404
        run, access_kind = access
        token = run['session_token']
        session = db.execute(text("""
            SELECT s.id, s.build_name, s.game, s.spoiler_mode, s.started_at, s.ended_at,
                   s.death_count, s.last_death_boss, s.user_id, s.session_type, s.game_mode, s.timing_mode,
                   s.total_survival_sec, s.longest_life_sec, s.listener_session_sec,
                   s.hollow_streak, s.time_in_hollow_sec, s.rage_pct,
                   s.is_hardcore, s.hc_score, s.hc_completed, s.is_public,
                   u.username, u.avatar_url, u.is_live, u.live_platform,
                   u.twitch_username, u.youtube_channel_id, u.is_banned, u.live_url,
                   s.session_start_ts, s.leaderboard_submitted_at, s.build_id,
                   s.session_token
            FROM sl_collection_sessions s
            JOIN web_users u ON u.id = s.user_id
            WHERE s.session_token=:tok AND COALESCE(s.is_archived, 0) != 2
        """), {'tok': token}).fetchone()
        if not session:
            raise Http404

        is_owner = uid == session[8]
        is_public = bool(session[21])
        owner_banned = bool(session[28])

        # Non-owners can only view public runs from non-banned users - 404 to avoid confirming existence
        if not is_owner and (not is_public or owner_banned):
            raise Http404
        if session[2] == 'ffxiv':
            if not is_owner:
                raise Http404
            return redirect('/ffxiv/tools/journeys/'+token+'/')

        sid       = session[0]
        overlay_token = overlay_reference(db, sid) if is_owner else None
        is_active = session[5] is None
        independent_tracker_controls = (
            is_owner and is_active and native_clocks(db, uid, sid, time.time()) is not None
        )
        summary   = None
        linked_build_action = _linked_run_build_action(
            db,
            build_id=session[32],
            build_name=session[1],
            owner_user_id=session[8],
            game=session[2],
            game_mode=session[10] or 'vanilla',
            is_owner=is_owner,
        )

        pulse = db.execute(text("""
            SELECT COUNT(DISTINCT user_id),
                   SUM(CASE WHEN is_public=1 THEN 1 ELSE 0 END)
            FROM sl_collection_sessions
            WHERE COALESCE(is_archived, 0) != 2
        """)).fetchone()
        social_pulse = {
            'tracker_count': int((pulse[0] if pulse else 0) or 0),
            'public_run_count': int((pulse[1] if pulse else 0) or 0),
        }
        session_debrief = (
            latest_owned_play_session_debrief(db, uid, token)
            if is_owner else None
        )
        journey_state = load_journey_state(
            db,
            source_type=SOURCE_SOULSLIKE,
            source_id=session[33],
            owner_user_id=session[8],
            is_owner=is_owner,
        )
        dd2_plan_records = []
        if is_owner and session[2] == 'dragons_dogma_2':
            try:
                rows = db.execute(text("""
                    SELECT p.record_state, p.purpose, p.personal_note,
                           p.is_current_objective, p.is_up_next, p.is_checklist,
                           e.entity_type, e.route_key, e.spoiler_hidden,
                           CASE WHEN e.spoiler_hidden=1
                                THEN e.safe_label ELSE e.canonical_label END AS label
                    FROM sl_wiki_player_records p
                    JOIN sl_wiki_releases r
                      ON r.game_id=p.game_id AND r.status='active'
                    JOIN sl_wiki_entities e
                      ON e.release_row_id=r.id AND e.stable_id=p.stable_id
                    WHERE p.user_id=:user_id AND p.game_id='dragons_dogma_2'
                      AND p.journey_token=:journey_token AND e.is_public=1
                    ORDER BY p.is_current_objective DESC, p.is_up_next DESC,
                             p.updated_at DESC LIMIT 50
                """), {
                    'user_id': uid, 'journey_token': session[33],
                }).mappings().all()
                for row in rows:
                    value = dict(row)
                    value['url'] = None if value['spoiler_hidden'] else reverse(
                        'questlog_web_wiki_entity_detail', kwargs={
                            'game_slug': 'dragons-dogma-2',
                            'entity_type': value['entity_type'],
                            'route_key': value['route_key'],
                        },
                    )
                    dd2_plan_records.append(value)
            except SQLAlchemyError:
                logger.warning('DD2 Journey record plan unavailable', exc_info=True)
        ms2_reference_ready = True
        if session[2] == 'mortal_shell_2':
            from app.mortal_shell_2.mortal_shell_2_releases import integration_status
            ms2_reference_ready = integration_status()['reference_ready']

        # Owner streaming info
        owner_is_live     = bool(session[24])
        owner_platform    = session[25] or ''
        owner_twitch      = session[26] or ''
        owner_youtube_id  = session[27] or ''
        owner_live_url    = session[29] or ''  # custom stream URL from profile
        stream_url = None
        if owner_is_live:
            if owner_platform == 'twitch' and owner_twitch:
                stream_url = f'https://twitch.tv/{owner_twitch}'
            elif owner_platform == 'youtube' and owner_youtube_id:
                stream_url = f'https://youtube.com/channel/{owner_youtube_id}/live'
            elif owner_live_url:
                stream_url = owner_live_url  # Kick or any other platform set in profile

        if not is_active:
            # Build summary for completed run view
            bosses_killed = db.execute(text(
                "SELECT COUNT(*) FROM sl_session_bosses WHERE session_id=:sid AND is_defeated=1"
            ), {'sid': sid}).scalar() or 0
            bosses_total = db.execute(text(
                "SELECT COUNT(*) FROM sl_session_bosses WHERE session_id=:sid"
            ), {'sid': sid}).scalar() or 0
            items_found = db.execute(text(
                "SELECT COUNT(*) FROM sl_collection_item_status WHERE session_id=:sid AND is_collected=1"
            ), {'sid': sid}).scalar() or 0
            items_total = db.execute(text(
                "SELECT COUNT(*) FROM sl_collection_item_status WHERE session_id=:sid"
            ), {'sid': sid}).scalar() or 0
            death_log = db.execute(text(
                "SELECT boss_name, life_duration_sec FROM sl_death_events WHERE session_id=:sid ORDER BY died_at ASC"
            ), {'sid': sid}).fetchall()

            total_surv    = session[12] or 0
            longest_life  = session[13] or 0
            session_sec   = session[14] or 0
            hollow_streak = session[15] or 0
            deaths        = session[6] or 0
            started_at    = session[4]
            ended_at      = session[5]
            duration_sec  = max(0, (ended_at - started_at)) if ended_at and started_at else session_sec
            boss_deaths   = sum(1 for d in death_log if d[0])
            deaths_hr     = round(boss_deaths / bosses_killed, 1) if bosses_killed >= 1 else 0.0

            hc_score_summary = db.execute(text(
                "SELECT hc_score, hc_completed FROM sl_collection_sessions WHERE id=:sid"
            ), {'sid': sid}).fetchone()

            summary = {
                'deaths':        deaths,
                'deaths_hr':     deaths_hr,
                'session_time':  _fmt_time(session_sec or duration_sec),
                'longest_life':  _fmt_time(longest_life),
                'survival_time': _fmt_time(total_surv),
                'bosses_killed': bosses_killed,
                'bosses_total':  bosses_total,
                'items_found':   items_found,
                'items_total':   items_total,
                'hollow_streak': hollow_streak,
                'death_log':     [{'boss': d[0] or 'Unknown', 'life': _fmt_time(d[1] or 0)} for d in death_log],
                'hc_score':      hc_score_summary[0] if hc_score_summary else 0,
                'hc_completed':  bool(hc_score_summary[1]) if hc_score_summary else False,
            }

    response = render(request, 'questlog_web/sl_run_detail.html', {
        'web_user':    request.web_user,
        'active_page': 'questlog_web_sl_runs',
        'token':       token if access_kind == 'owner' else f'public-{sid}',
        'overlay_token': overlay_token,
        'overlay_session_id': sid if is_owner else None,
        'build_name':  session[1],
        'tracker_unlink_url': '/alfador-tracker/unlink/'+str(session[0])+'/' if is_owner and session[2]=='elden_ring' else None,
        'game':        session[2],
        'spoiler_mode': session[3],
        'run_started_at': session[4] or 0,
        'is_active':   is_active,
        'independent_tracker_controls': independent_tracker_controls,
        'is_owner':    is_owner,
        'is_public':   is_public,
        'session_type': session[9] or 'run',
        'game_mode':   session[10] or 'vanilla',
        'timing_mode': session[11] or 'listener',
        'session_started': bool(session[30]),
        'is_hardcore': bool(session[18]),
        'hc_score':    session[19] or 0,
        'hc_completed': bool(session[20]),
        # Owner profile for viewer
        'owner_username':  session[22] or '',
        'owner_avatar':    session[23] or '',
        'owner_is_live':   owner_is_live,
        'owner_platform':  owner_platform,
        'stream_url':      stream_url,
        'summary':         summary,
        'leaderboard_submitted': bool(session[31]),
        'social_pulse':    social_pulse,
        'session_debrief': session_debrief,
        'journey_state': journey_state,
        'dd2_plan_records': dd2_plan_records,
        'linked_build_action': linked_build_action,
        'ms2_reference_ready': ms2_reference_ready,
    })
    response['Cache-Control'] = 'private, no-store'
    response['Referrer-Policy'] = 'same-origin' if is_owner else 'no-referrer'
    return response


@web_login_required
@ratelimit(key='user_or_ip', rate='30/m', method='POST', block=True)
@add_web_user_context
@require_http_methods(['GET', 'POST'])
def sl_journey_planner(request, token):
    """Owner-only planning workspace for one existing Soulslike Journey."""
    from django.http import Http404

    if not token or len(token) > 100:
        raise Http404
    planner_error = ''
    with get_db_session() as db:
        source = db.execute(text("""
            SELECT id, user_id, build_name, game, game_mode, session_token,
                   build_id
            FROM sl_collection_sessions
            WHERE session_token=:token AND user_id=:user_id
              AND COALESCE(is_archived, 0) != 2
            LIMIT 1
        """), {
            'token': token,
            'user_id': request.web_user.id,
        }).mappings().first()
        if not source:
            raise Http404

        if request.method == 'POST':
            raw_action = str(request.POST.get('planner_action') or '').strip()
            action, separator, objective_id = raw_action.partition(':')
            try:
                if action in {'save_state', 'save_notes'}:
                    state = save_owned_soulslike_state(
                        db,
                        user_id=request.web_user.id,
                        token=source['session_token'],
                        payload={
                            'current_goal': request.POST.get('current_goal'),
                            'next_action': request.POST.get('next_action'),
                            'current_objective_type': request.POST.get(
                                'current_objective_type',
                            ),
                            'next_objective_type': request.POST.get(
                                'next_objective_type',
                            ),
                            'private_notes': request.POST.get('private_notes'),
                            'share_current_goal': (
                                'share_current_goal' in request.POST
                            ),
                            'share_next_action': (
                                'share_next_action' in request.POST
                            ),
                        },
                    )
                else:
                    plan_payload = {'action': action}
                    if action == 'add':
                        plan_payload.update({
                            'title': request.POST.get('new_objective_title'),
                            'objective_type': request.POST.get(
                                'new_objective_type',
                            ),
                            'is_public': (
                                'new_objective_public' in request.POST
                            ),
                        })
                    elif action in {'make_next', 'remove_queued'}:
                        if not separator:
                            raise ValueError(
                                'A valid queued objective is required.',
                            )
                        plan_payload['objective_id'] = objective_id
                    state = mutate_owned_soulslike_plan(
                        db,
                        user_id=request.web_user.id,
                        token=source['session_token'],
                        payload=plan_payload,
                    )
                if state is None:
                    raise Http404
                db.commit()
                planner_url = reverse(
                    'questlog_web_sl_journey_planner',
                    kwargs={'token': source['session_token']},
                )
                return redirect(f'{planner_url}?updated=1')
            except ValueError as exc:
                db.rollback()
                planner_error = str(exc)
            except JourneyStateUnavailable:
                db.rollback()
                logger.exception('Journey Planner write unavailable')
                planner_error = 'Journey objectives are temporarily unavailable.'

        journey_state = load_journey_state(
            db,
            source_type=SOURCE_SOULSLIKE,
            source_id=source['session_token'],
            owner_user_id=request.web_user.id,
            is_owner=True,
        )
        build_choices = _owned_journey_build_choices(
            db,
            user_id=request.web_user.id,
            game=source['game'],
            game_mode=source.get('game_mode') or 'vanilla',
        )
        linked_build_action = _linked_run_build_action(
            db,
            build_id=source.get('build_id'),
            build_name='',
            owner_user_id=request.web_user.id,
            game=source['game'],
            game_mode=source.get('game_mode') or 'vanilla',
            is_owner=True,
        )

    return render(request, 'questlog_web/sl_journey_planner.html', {
        'web_user': request.web_user,
        'active_page': 'questlog_web_sl_runs',
        'token': source['session_token'],
        'build_name': source.get('build_name') or 'Journey',
        'game': source.get('game') or '',
        'game_mode': source.get('game_mode') or 'vanilla',
        'journey_state': journey_state,
        'build_choices': build_choices,
        'linked_build_action': linked_build_action,
        'linked_build_id': source.get('build_id'),
        'planner_notice': (
            'Saved.' if request.GET.get('updated') == '1' else ''
        ),
        'planner_error': planner_error,
    })


@api_login_required
@require_http_methods(['GET'])
def api_sl_boss_walls(request):
    """Owner-only boss pressure, session, and build-revision evidence."""
    run_token = (request.GET.get('run') or '').strip()[:64]
    if not run_token:
        return JsonResponse({
            'error': 'run is required',
            'schema_version': 'soulslike.boss-wall.v1',
        }, status=400)
    with get_db_session() as db:
        result = load_owned_boss_wall_analysis(
            db, request.web_user.id, run_token,
        )
    if not result:
        return JsonResponse({
            'error': 'run_not_found',
            'message': 'That owned supported SoulsLike run was not found.',
            'schema_version': 'soulslike.boss-wall.v1',
        }, status=404)
    return JsonResponse(result)


@web_login_required
@add_web_user_context
def sl_boss_wall_intelligence(request, token):
    """Member-facing boss-wall analysis for one supported journey."""
    from django.http import Http404

    with get_db_session() as db:
        analysis = load_owned_boss_wall_analysis(
            db, request.web_user.id, token,
        )
        linked_build = None
        if analysis:
            linked_build = _linked_run_build_action(
                db,
                build_id=analysis.get('build_id'),
                owner_user_id=request.web_user.id,
                game=analysis.get('game'),
                game_mode=analysis.get('game_mode'),
                is_owner=True,
                build_name=analysis.get('build_name'),
            )
    if not analysis:
        raise Http404

    if linked_build and linked_build.get('builder_game') in {'elden_ring', 'err'}:
        for boss in (analysis.get('walls') or []) + (analysis.get('conquered') or []):
            boss_key = str(boss.get('boss_key') or '').strip()
            if not boss_key:
                continue
            boss['matchup_url'] = (
                reverse(
                    'questlog_web_soulslike_boss_detail',
                    kwargs={'boss_key': boss_key},
                )
                + f"?game={linked_build['builder_game']}"
                + f"&build={linked_build['share_token']}"
                + '#against-build'
            )
            boss['matchup_build_name'] = (
                analysis.get('build_name')
                or (analysis.get('build') or {}).get('name')
                or 'run build'
            )

    seen = set()
    for boss in (analysis.get('walls') or []) + (analysis.get('conquered') or []):
        if boss['identity'] in seen:
            continue
        seen.add(boss['identity'])
        defeated_at = int(boss.get('defeated_at') or 0)
        boss['defeated_label'] = (
            time.strftime('%b %d, %Y at %I:%M %p', time.localtime(defeated_at))
            if defeated_at else None
        )
        for session in boss.get('sessions') or []:
            started_at = int(session.get('started_at') or 0)
            session['started_label'] = (
                time.strftime('%b %d at %I:%M %p', time.localtime(started_at))
                if started_at else 'Unknown session'
            )

    return render(request, 'questlog_web/sl_boss_wall_intelligence.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_intelligence',
        'run_token': token,
        'intelligence_active': 'boss-walls',
        'intelligence_game_scope': (
            'nrftw' if analysis.get('game') == 'nrftw'
            else 'mortal_shell_2' if analysis.get('game') == 'mortal_shell_2'
            else 'err' if analysis.get('game_mode') == 'err'
            else 'elden_ring'
        ),
        'analysis': analysis,
    })


@api_login_required
@require_http_methods(['GET'])
def api_sl_run_comparison(request):
    """Owner-only ended/current or ended/ended deterministic comparison."""
    left_token = (request.GET.get('left') or '').strip()[:64]
    right_token = (request.GET.get('right') or '').strip()[:64]
    if not left_token or not right_token:
        return JsonResponse({
            'error': 'left and right run tokens are required',
            'schema_version': INTELLIGENCE_SCHEMA_VERSION,
        }, status=400)
    with get_db_session() as db:
        comparison, error = compare_owned_runs(
            db, request.web_user.id, left_token, right_token,
        )
    if error:
        statuses = {
            'run_not_found': 404,
            'same_run': 400,
            'both_runs_active': 400,
            'game_mode_mismatch': 400,
        }
        messages = {
            'run_not_found': 'One or both runs were not found.',
            'same_run': 'Choose two different runs.',
            'both_runs_active': (
                'Compare a current run with an ended run, not another current run.'
            ),
            'game_mode_mismatch': (
                'Compare Elden Ring with Elden Ring, or Reforged with Reforged.'
            ),
        }
        return JsonResponse({
            'error': error,
            'message': messages.get(error, 'Comparison is unavailable.'),
            'schema_version': INTELLIGENCE_SCHEMA_VERSION,
        }, status=statuses.get(error, 400))
    return JsonResponse(comparison)


@api_login_required
@require_http_methods(['GET'])
def api_sl_play_sessions(request):
    """Owner-only durable sitting history for one SoulsLike run."""
    run_token = (request.GET.get('run') or '').strip()[:64]
    if not run_token:
        return JsonResponse({
            'error': 'run is required',
            'schema_version': 'soulslike.play-session-history.v1',
        }, status=400)
    with get_db_session() as db:
        sessions = load_owned_play_sessions(
            db, request.web_user.id, run_token,
        )
        debrief = latest_owned_play_session_debrief(
            db, request.web_user.id, run_token,
        )
    return JsonResponse({
        'schema_version': 'soulslike.play-session-history.v1',
        'run_token': run_token,
        'sessions': sessions,
        'latest_debrief_schema_version': DEBRIEF_SCHEMA_VERSION,
        'latest_debrief': debrief,
    })


@api_login_required
@require_http_methods(['GET'])
def api_sl_play_session_comparison(request):
    """Owner-only comparison of two sittings inside the same run."""
    left_id = (request.GET.get('left') or '').strip()[:32]
    right_id = (request.GET.get('right') or '').strip()[:32]
    with get_db_session() as db:
        comparison, error = compare_owned_play_sessions(
            db, request.web_user.id, left_id, right_id,
        )
    if error:
        statuses = {
            'session_not_found': 404,
            'same_session': 400,
            'run_mismatch': 400,
            'sessions_required': 400,
        }
        messages = {
            'session_not_found': 'One or both play sessions were not found.',
            'same_session': 'Choose two different play sessions.',
            'run_mismatch': 'Compare play sessions from the same run.',
            'sessions_required': 'left and right play-session IDs are required.',
        }
        return JsonResponse({
            'error': error,
            'message': messages.get(error, 'Session comparison is unavailable.'),
            'schema_version': PLAY_SESSION_SCHEMA_VERSION,
        }, status=statuses.get(error, 400))
    return JsonResponse(comparison)


@api_login_required
@require_http_methods(['POST'])
def api_sl_play_session_delete(request, session_id):
    """Delete one owned play-session record, never its parent journey."""
    with get_db_session() as db:
        deleted, error = delete_owned_play_session(
            db, request.web_user.id, session_id,
        )
        if error:
            db.rollback()
            messages = {'session_not_found': 'Play session not found.'}
            return JsonResponse({
                'ok': False,
                'error': error,
                'message': messages[error],
            }, status=404)
        db.commit()
    return JsonResponse({'ok': True, **deleted})


@web_login_required
@add_web_user_context
def sl_play_session_comparison(request, token):
    """Compare the latest sitting with the previous one by default."""
    from django.http import Http404

    with get_db_session() as db:
        sessions = load_owned_play_sessions(db, request.web_user.id, token)
        run_row = db.execute(text("""
            SELECT build_name, game, game_mode FROM sl_collection_sessions
            WHERE session_token=:token AND user_id=:user_id
              AND COALESCE(is_archived,0) != 2 LIMIT 1
        """), {
            'token': token, 'user_id': request.web_user.id,
        }).mappings().first()
        if not run_row:
            raise Http404
        run_name = (
            sessions[0]['run_name'] if sessions
            else run_row.get('build_name') or 'Untitled run'
        )

        left_id = (request.GET.get('left') or '').strip()[:32]
        right_id = (request.GET.get('right') or '').strip()[:32]
        if not left_id and len(sessions) >= 2:
            left_id = sessions[1]['id']
        if not right_id and sessions:
            right_id = sessions[0]['id']

        comparison = None
        comparison_error = None
        if left_id and right_id:
            comparison, comparison_error = compare_owned_play_sessions(
                db, request.web_user.id, left_id, right_id,
            )

    for item in sessions:
        item['started_label'] = time.strftime(
            '%b %d, %Y at %I:%M %p', time.localtime(item['started_at']),
        )
    if comparison:
        comparison['sessions'] = [comparison['left'], comparison['right']]
        for item in comparison['sessions']:
            item['started_label'] = time.strftime(
                '%b %d, %Y at %I:%M %p', time.localtime(item['started_at']),
            )
        duration_metrics = {
            'average_recorded_survival_seconds', 'longest_life_seconds',
        }
        for delta in comparison['deltas']:
            if not delta.get('available'):
                continue
            if delta['metric'] in duration_metrics:
                delta['left_label'] = _fmt_time(delta['left'])
                delta['right_label'] = _fmt_time(delta['right'])
            else:
                delta['left_label'] = f"{delta['left']:g}"
                delta['right_label'] = f"{delta['right']:g}"
            percent = delta.get('percent_change')
            delta['percent_label'] = (
                f"{abs(percent):g}% {'lower' if percent < 0 else 'higher'}"
                if percent else 'No change'
            )

    return render(request, 'questlog_web/sl_play_session_comparison.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_intelligence',
        'run_token': token,
        'intelligence_active': 'sessions',
        'intelligence_game_scope': (
            'nrftw' if run_row.get('game') == 'nrftw'
            else 'mortal_shell_2' if run_row.get('game') == 'mortal_shell_2'
            else 'crimson_desert' if run_row.get('game') == 'crimson_desert'
            else 'err' if run_row.get('game_mode') == 'err'
            else 'elden_ring'
        ),
        'run_name': run_name,
        'sessions': sessions,
        'left_id': left_id,
        'right_id': right_id,
        'comparison': comparison,
        'comparison_error': comparison_error,
        'schema_version': PLAY_SESSION_SCHEMA_VERSION,
    })


@web_login_required
@add_web_user_context
def sl_run_comparison(request, token):
    """Member-facing first slice of the QuestLog Intelligence layer."""
    from django.http import Http404

    uid = request.web_user.id
    right_token = (request.GET.get('against') or '').strip()[:64]
    with get_db_session() as db:
        anchor, candidates = comparable_owned_runs(db, uid, token)
        if not anchor:
            raise Http404
        comparison = None
        comparison_error = None
        if right_token:
            comparison, comparison_error = compare_owned_runs(
                db, uid, token, right_token,
            )

    if comparison:
        comparison['runs'] = [comparison['left'], comparison['right']]
        for side in ('left', 'right'):
            run = comparison[side]
            started = int(run.get('started_at') or 0)
            run['started_label'] = time.strftime(
                '%b %d, %Y', time.localtime(started),
            ) if started else 'Date unavailable'
        for delta in comparison['deltas']:
            if not delta.get('available'):
                continue
            if delta.get('unit') == 'seconds':
                delta['left_label'] = _fmt_time(delta['left'])
                delta['right_label'] = _fmt_time(delta['right'])
                delta['change_label'] = _fmt_time(abs(delta['change']))
            else:
                delta['left_label'] = str(delta['left'])
                delta['right_label'] = str(delta['right'])
                delta['change_label'] = str(abs(delta['change']))
            percent = delta.get('percent_change')
            delta['has_percent'] = percent is not None
            if percent is not None:
                if percent < 0:
                    delta['percent_label'] = f'{abs(percent):g}% lower'
                elif percent > 0:
                    delta['percent_label'] = f'{percent:g}% higher'
                else:
                    delta['percent_label'] = '0%'

    for candidate in candidates:
        try:
            started = int(candidate.get('started_at') or 0)
        except (TypeError, ValueError):
            started = 0
        candidate['started_label'] = time.strftime(
            '%b %d, %Y', time.localtime(started),
        ) if started else 'Date unavailable'
        candidate['deaths'] = int(candidate.get('deaths') or 0)

    anchor_game_scope = (
        'nrftw' if anchor.get('game') == 'nrftw'
        else 'mortal_shell_2' if anchor.get('game') == 'mortal_shell_2'
        else 'crimson_desert' if anchor.get('game') == 'crimson_desert'
        else 'err' if anchor.get('game_mode') == 'err'
        else 'elden_ring'
    )
    return render(request, 'questlog_web/sl_run_comparison.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_intelligence',
        'anchor_token': token,
        'intelligence_run_token': token,
        'intelligence_active': 'journey',
        'intelligence_game_scope': anchor_game_scope,
        'anchor_name': anchor.get('build_name') or 'Completed run',
        'anchor_game_scope': anchor_game_scope,
        'candidates': candidates,
        'selected_token': right_token,
        'comparison': comparison,
        'comparison_error': comparison_error,
        'schema_version': INTELLIGENCE_SCHEMA_VERSION,
    })


@api_login_required
@require_http_methods(['GET'])
def api_sl_run_trends(request):
    """Versioned owner-only longitudinal SoulsLike journey metrics."""
    requested_game = (request.GET.get('game') or '').strip().lower()
    requested_mode = (request.GET.get('game_mode') or '').strip().lower()
    if requested_game == 'nrftw':
        game, game_mode = 'nrftw', 'early_access'
    elif requested_game == 'mortal_shell_2':
        game, game_mode = 'mortal_shell_2', 'retail'
    elif requested_game == 'crimson_desert':
        game, game_mode = 'crimson_desert', 'retail'
    else:
        game = 'elden_ring'
        game_mode = (
            'err' if requested_game == 'err' or requested_mode == 'err'
            else 'vanilla'
        )
    window = safe_int(request.GET.get('window'), 10, 2, 20)
    with get_db_session() as db:
        result = owned_run_trends(
            db, request.web_user.id, game=game, game_mode=game_mode,
            window=window,
        )
    return JsonResponse(result)


@web_login_required
@add_web_user_context
def sl_intelligence(request):
    """Longitudinal QuestLog Intelligence dashboard for SoulsLike owners."""
    requested_game = (request.GET.get('game') or '').strip().lower()
    requested_mode = (request.GET.get('game_mode') or '').strip().lower()
    intelligence_view = (
        'revisions' if request.GET.get('view') == 'revisions' else 'journey'
    )
    window = safe_int(request.GET.get('window'), 10, 2, 20)
    with get_db_session() as db:
        if requested_game == 'nrftw':
            game, game_mode = 'nrftw', 'early_access'
        elif requested_game == 'mortal_shell_2':
            game, game_mode = 'mortal_shell_2', 'retail'
        elif requested_game == 'crimson_desert':
            game, game_mode = 'crimson_desert', 'retail'
        elif requested_game in {'elden_ring', 'err'}:
            game = 'elden_ring'
            game_mode = 'err' if requested_game == 'err' else 'vanilla'
        elif requested_mode in {'vanilla', 'err'}:
            game, game_mode = 'elden_ring', requested_mode
        else:
            # Open on the member's active journey when possible, regardless of
            # which supported SoulsLike tracker created it.
            preferred = db.execute(text("""
                SELECT game,
                       CASE
                           WHEN game='nrftw' THEN 'early_access'
                           WHEN game='mortal_shell_2' THEN 'retail'
                           WHEN game='crimson_desert' THEN 'retail'
                           WHEN game_mode='err' THEN 'err'
                           ELSE 'vanilla'
                       END AS resolved_mode
                FROM sl_collection_sessions
                WHERE user_id=:user_id
                  AND game IN ('elden_ring', 'nrftw', 'mortal_shell_2', 'crimson_desert')
                  AND COALESCE(is_archived, 0) != 2
                ORDER BY CASE WHEN ended_at IS NULL THEN 0 ELSE 1 END,
                         started_at DESC
                LIMIT 1
            """), {'user_id': request.web_user.id}).mappings().first()
            game = preferred.get('game') if preferred else 'elden_ring'
            game_mode = preferred.get('resolved_mode') if preferred else 'vanilla'
        trends = owned_run_trends(
            db, request.web_user.id, game=game, game_mode=game_mode,
            window=window,
            include_revision_detail=intelligence_view == 'revisions',
        )
        trends['session_run_token'] = (
            trends['runs'][-1]['token'] if trends.get('runs') else None
        )

    trends['totals']['tracked_play_label'] = _fmt_time(
        trends['totals']['tracked_play_seconds']
    )
    tracked = trends['trends']['tracked_play_seconds']
    if tracked.get('available'):
        tracked['average_label'] = _fmt_time(tracked['average'])

    for boss in trends['repeat_bosses']:
        boss['best_time_to_defeat_label'] = _fmt_time(
            boss.get('best_time_to_defeat_seconds')
        ) if boss.get('best_time_to_defeat_seconds') is not None else None
        boss['average_time_to_defeat_label'] = _fmt_time(
            boss.get('average_time_to_defeat_seconds')
        ) if boss.get('average_time_to_defeat_seconds') is not None else None

    for cohort in trends['build_cohorts']:
        cohort['average_tracked_play_label'] = _fmt_time(
            cohort.get('average_tracked_play_seconds')
        ) if cohort.get('average_tracked_play_seconds') is not None else None

    for version in trends['build_version_performance'].get('versions', []):
        version['tracked_play_label'] = _fmt_time(
            version.get('tracked_play_seconds')
        ) if version.get('tracked_play_seconds') else 'Not recorded'
    for transition in trends['build_version_performance'].get('transitions', []):
        evidence = transition.get('evidence') or {}
        evidence['before_tracked_play_label'] = _fmt_time(
            evidence.get('before_tracked_play_seconds')
        ) if evidence.get('before_tracked_play_seconds') else 'Not recorded'
        evidence['after_tracked_play_label'] = _fmt_time(
            evidence.get('after_tracked_play_seconds')
        ) if evidence.get('after_tracked_play_seconds') else 'Not recorded'
        for boss in transition.get('boss_outcomes') or []:
            boss['after_time_to_clear_label'] = _fmt_time(
                boss.get('after_time_to_clear_seconds')
            ) if boss.get('after_time_to_clear_seconds') is not None else None

    width, height, padding = 640, 180, 20
    deaths = [run['metrics']['deaths'] for run in trends['runs']]
    maximum = max(deaths or [1]) or 1
    chart_points = []
    for index, run in enumerate(trends['runs']):
        x = (
            width / 2 if len(trends['runs']) == 1
            else padding + index * (width - padding * 2) / (len(trends['runs']) - 1)
        )
        y = height - padding - (run['metrics']['deaths'] / maximum) * (
            height - padding * 2
        )
        run['chart_x'] = round(x, 1)
        run['chart_y'] = round(y, 1)
        started = int(run.get('started_at') or 0)
        run['started_label'] = time.strftime(
            '%b %d', time.localtime(started),
        ) if started else 'Unknown'
        chart_points.append(f"{run['chart_x']},{run['chart_y']}")
    trends['death_chart_points'] = ' '.join(chart_points)
    trends['chart_width'] = width
    trends['chart_height'] = height
    ms2_reference_ready = True
    if game == 'mortal_shell_2':
        from app.mortal_shell_2.mortal_shell_2_releases import integration_status
        ms2_reference_ready = integration_status()['reference_ready']
        if not ms2_reference_ready:
            intelligence_view = 'journey'

    return render(request, 'questlog_web/sl_intelligence.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_intelligence',
        'trends': trends,
        'selected_game_mode': game_mode,
        'selected_game_scope': (
            'nrftw' if game == 'nrftw'
            else 'mortal_shell_2' if game == 'mortal_shell_2'
            else 'crimson_desert' if game == 'crimson_desert'
            else 'err' if game_mode == 'err'
            else 'elden_ring'
        ),
        'selected_window': window,
        'selected_intelligence_view': intelligence_view,
        'ms2_reference_ready': ms2_reference_ready,
    })


# ── OBS Overlays ─────────────────────────────────────────────────────────────

def _render_run_overlay(request, reference, variant, *, compact=False, **context):
    # Public-reference pages contain a shell only. Private credentials arrive
    # in a URL fragment, which the browser does not send with the page request.
    if not PUBLIC_REFERENCE.fullmatch(reference):
        uid = _owner_uid_from_request(request)
        with get_db_session() as db:
            access = resolve_journey_read(db, reference, uid)
        if access is None:
            raise Http404
        reference = f"public-{access[0]['id']}"
    query = '?compact=1' if compact else ''
    response = render(request, f'questlog_web/sl_overlay_{variant}.html', {
        'token': reference,
        'poll_url': f'/api/soulslike/session/{reference}/status/{query}',
        **context,
    })
    response['Cache-Control'] = 'private, no-store'
    response['Referrer-Policy'] = 'no-referrer'
    return response


def sl_overlay_collection(request, token):
    return _render_run_overlay(request, token, 'collection')


def sl_overlay_deaths(request, token):
    return _render_run_overlay(request, token, 'deaths')


def sl_overlay_mortality(request, token):
    return _render_run_overlay(request, token, 'mortality')


def sl_overlay_hollow(request, token):
    return _render_run_overlay(request, token, 'hollow')


def sl_overlay_combined(request, token):
    theme = 'classic' if request.GET.get('theme') == 'classic' else 'relic'
    return _render_run_overlay(request, token, 'combined', compact=True, overlay_theme=theme)


@require_http_methods(['POST'])
@web_login_required
@csrf_protect
def sl_manage_overlay_access(request, token):
    action = request.POST.get('action')
    uid = request.web_user.id
    run = None
    with get_db_session() as db:
        if action not in {'rotate', 'revoke'}:
            action = 'invalid'
            outcome = 'rejected'
        else:
            access = resolve_journey_read(db, token, uid)
            outcome = 'denied'
            if access is not None and access[1] == 'owner':
                run, _ = access
                replace_overlay_credential(db, run['id'], revoke=action == 'revoke')
                outcome = 'success'

        db.add(build_admin_audit_log(
            request,
            'soulslike_overlay_access',
            target_type='soulslike_journey',
            target_id=run['id'] if run is not None else None,
            details={'action': action, 'outcome': outcome},
        ))

    if action == 'invalid':
        return JsonResponse({'error': 'Invalid overlay action'}, status=400)
    if run is None:
        raise Http404
    return redirect('questlog_web_sl_run_detail', token=run['session_token'])


@require_http_methods(['GET'])
@never_cache
def sl_run_manifest(request, token):
    """PWA manifest for a run visible to the requesting viewer."""
    uid = _owner_uid_from_request(request)
    with get_db_session() as db:
        access = resolve_journey_read(db, token, uid)
        if access is None:
            raise Http404
        run, _ = access
        name = db.execute(text(
            "SELECT build_name FROM sl_collection_sessions WHERE id=:sid"
        ), {'sid': run['id']}).scalar() or 'QuestLog Run'
    manifest = {
        'name': name,
        'short_name': 'QL Run',
        'description': 'QuestLog SoulsLike Run Tracker',
        'start_url': f'/soulslike/runs/{token}/',
        'scope': '/soulslike/runs/',
        'display': 'standalone',
        'background_color': '#0a0a0f',
        'theme_color': '#d97706',
        'orientation': 'portrait-primary',
        'icons': [
            {'src': '/static/img/siteassets/ql-logo.png', 'sizes': 'any', 'type': 'image/png', 'purpose': 'any maskable'},
        ],
    }
    response = JsonResponse(manifest)
    response['Content-Type'] = 'application/manifest+json'
    return response


@require_http_methods(['GET'])
def soulslike_service_worker(request):
    """Serve the run PWA worker from inside the scope it controls."""
    response = HttpResponse(
        SOULSLIKE_SERVICE_WORKER_PATH.read_text(encoding='utf-8'),
        content_type='application/javascript; charset=utf-8',
    )
    response['Cache-Control'] = 'no-cache'
    response['Service-Worker-Allowed'] = '/soulslike/'
    return response


# ── Desktop app session create (API key auth, no CSRF) ────────────────────────

@csrf_exempt
@ratelimit(key='ip', rate='20/h', block=True)
@require_http_methods(['POST'])
def api_sl_desktop_session_create(request):
    """
    POST /api/soulslike/desktop/session/create/
    Header: X-Listener-Key: ql_xxx
    Same as web session create but authenticated via API key for the desktop app.
    No CSRF needed - API key is the auth.
    """
    from .views_pages import _check_app_version
    gate = _check_app_version(request)
    if gate: return gate
    api_key = request.headers.get('X-Listener-Key', '').strip()
    if not api_key or not api_key.startswith('ql_'):
        return JsonResponse({'error': 'Missing or invalid API key'}, status=401)

    with get_db_session() as _db:
        _u = _db.execute(text(
            "SELECT id FROM web_users WHERE listener_api_key=:k "
            "AND is_banned=0 AND is_disabled=0"
        ), {'k': hash_listener_secret(api_key)}).fetchone()
    if not _u:
        return JsonResponse({'error': 'Invalid API key'}, status=401)

    # Inject user_id so the existing create logic can use request.web_user.id pattern
    class _FakeUser:
        id = _u[0]
    request.web_user = _FakeUser()

    # Delegate entirely to the shared create logic
    return _sl_session_create_inner(request)


def _insert_desktop_journey(
    db, *, user_id, game, game_mode, build_id, build_name, spoiler_mode,
    session_type, timing_mode, is_hardcore, is_public, items, now, token,
):
    """Create the Journey, build snapshot and checklist in the caller's transaction."""
    inserted = db.execute(text("""
        INSERT INTO sl_collection_sessions
            (build_id, game, user_id, spoiler_mode, build_name, started_at,
             session_type, game_mode, timing_mode, is_hardcore, is_public,
             session_start_ts, current_life_start,
             total_survival_sec, longest_life_sec, rage_pct, rage_name,
             hollow_streak, time_in_hollow_sec)
        VALUES (:bid, :game, :uid, :sm, :bn, :ts,
                :stype, :gmode, :tmode, :hc, :pub, :ts, :ts,
                0, 0, 0, 'Maiden''s Grace', 0, 0)
    """), {
        'bid': build_id,
        'game': game, 'uid': user_id,
        'sm': spoiler_mode, 'bn': build_name, 'ts': now,
        'stype': session_type, 'gmode': game_mode, 'tmode': timing_mode,
        'hc': is_hardcore, 'pub': is_public,
    })
    session_id = inserted.lastrowid
    capture_run_build_snapshot(
        db,
        session_id=session_id,
        user_id=user_id,
        game=game,
        game_mode=game_mode,
        build_id=build_id,
        captured_at=now,
    )
    db.execute(text(
        "UPDATE sl_collection_sessions SET session_token=:tok WHERE id=:sid"
    ), {'tok': token, 'sid': session_id})

    boss_rows = _session_boss_rows(db, game, game_mode)
    boss_insert = 'INSERT OR IGNORE' if db.bind.dialect.name == 'sqlite' else 'INSERT IGNORE'
    for b in boss_rows:
        db.execute(text(f"""
            {boss_insert} INTO sl_session_bosses
                (session_id, boss_key, boss_name, location, region, tier, game, game_mode)
            VALUES (:sid, :key, :name, :loc, :region, :tier, :g, :gm)
        """), {'sid': session_id, 'key': b[0], 'name': b[1],
               'loc': b[2], 'region': b[3], 'tier': b[4],
               'g': game, 'gm': game_mode})

    for item in items[:200]:
        itype = str(item.get('item_type', 'weapon'))[:16]
        iid   = safe_int(item.get('item_id'), 0) or 0  # 0 for non-DB items
        iname = sanitize_text(str(item.get('item_name', ''))[:200])
        hint  = sanitize_text(str(item.get('location_hint', ''))[:300])
        if not iname:
            continue
        db.execute(text("""
            INSERT INTO sl_collection_item_status
                (session_id, item_type, item_id, item_name, location_hint, is_collected, collection_method)
            VALUES (:sid, :itype, :iid, :iname, :hint, 0, NULL)
        """), {'sid': session_id, 'itype': itype, 'iid': iid, 'iname': iname, 'hint': hint})
    return session_id, len(boss_rows)


def _sl_session_create_inner(request):
    """Shared session create logic used by both web and desktop endpoints."""
    import secrets as _sec
    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    user_id      = request.web_user.id
    raw_game     = str(data.get('game', 'elden_ring'))[:32]
    if raw_game == 'ffxiv':
        return JsonResponse({'error': 'Use the FFXIV Journey workspace and independent Tracker enrollment.'}, status=400)
    build_name   = sanitize_text(str(data.get('build_name', 'My Build'))[:200])
    spoiler_mode = str(data.get('spoiler_mode', 'region'))[:16]
    game_mode    = str(data.get('game_mode', 'vanilla'))[:32]
    if spoiler_mode not in ('blind', 'region', 'full'):
        spoiler_mode = 'region'
    game, game_mode = _normalize_session_game(raw_game, game_mode)
    session_type = 'run'
    timing_mode  = str(data.get('timing_mode', 'listener'))[:10]
    if timing_mode not in ('listener', 'manual'):
        timing_mode = 'listener'
    if game in {'mortal_shell_2', 'crimson_desert', 'dragons_dogma_2'}:
        timing_mode = 'manual'
    is_hardcore  = 1 if data.get('is_hardcore') else 0
    items = data.get('items', [])
    now   = int(time.time())
    token = _sec.token_urlsafe(16)
    build_id = safe_int(data.get('build_id'), None)

    with get_db_session() as db:
        owned_build = None
        if game == 'mortal_shell_2':
            if not build_id:
                return JsonResponse({
                    'ok': False,
                    'error': 'Save a Mortal Shell II build before starting its run.',
                }, status=400)
            owned_build = db.execute(text("""
                SELECT id, name, is_public
                FROM ms2_builds
                WHERE id=:bid AND user_id=:uid
                LIMIT 1
            """), {'bid': build_id, 'uid': user_id}).mappings().first()
        elif game == 'crimson_desert':
            if not build_id:
                return JsonResponse({
                    'ok': False,
                    'error': 'Save this Crimson Desert build before starting its journey.',
                }, status=400)
            owned_build = db.execute(text("""
                SELECT id, name, is_public
                FROM cd_builds
                WHERE id=:bid AND user_id=:uid
                LIMIT 1
            """), {'bid': build_id, 'uid': user_id}).mappings().first()
        elif game == 'dragons_dogma_2':
            if not build_id:
                return JsonResponse({
                    'ok': False,
                    'error': "Save this Dragon's Dogma 2 build before starting its journey.",
                }, status=400)
            owned_build = db.execute(text("""
                SELECT id, name, is_public FROM sl_wiki_builds
                WHERE id=:bid AND user_id=:uid
                  AND game_id='dragons_dogma_2' LIMIT 1
            """), {'bid': build_id, 'uid': user_id}).mappings().first()
        elif game == 'elden_ring':
            if not build_id:
                return JsonResponse({
                    'ok': False,
                    'error': 'Save this build before starting its run.',
                }, status=400)
            build_table = (
                'sl_err_builds' if game_mode == 'err' else 'sl_er_builds'
            )
            owned_build = db.execute(text(f"""
                SELECT id, name, is_public
                FROM {build_table}
                WHERE id=:bid AND user_id=:uid
                LIMIT 1
            """), {'bid': build_id, 'uid': user_id}).mappings().first()
        if game in {
            'elden_ring', 'mortal_shell_2', 'crimson_desert',
            'dragons_dogma_2',
        } and not owned_build:
            return JsonResponse({
                'ok': False,
                'error': 'That saved build is not available.',
            }, status=404)
        if owned_build:
            build_name = sanitize_text(str(owned_build['name'] or '')[:200]) \
                or 'Saved build'

        connected_journey = _locked_build_journey(
            db,
            user_id=user_id,
            game=game,
            game_mode=game_mode,
            build_id=build_id,
        )
        if connected_journey:
            return JsonResponse({
                'ok': False,
                'error': (
                    'This build is already connected to '
                    f"{connected_journey.get('build_name') or 'another Journey'}. "
                    'Create a new build for a new Journey or NG+.'
                ),
                'code': 'build_already_connected',
                'journey_token': str(connected_journey['session_token']),
            }, status=409)

        inherited_public = 0
        if owned_build:
            inherited_public = 1 if owned_build['is_public'] else 0
        elif build_id and game == 'nrftw':
            pub_row = db.execute(text(
                "SELECT is_public FROM sl_builds_v2 "
                "WHERE id=:bid AND user_id=:uid AND game_key='no_rest_for_the_wicked' LIMIT 1"
            ), {'bid': build_id, 'uid': user_id}).fetchone()
            if pub_row:
                inherited_public = 1 if pub_row[0] else 0
        is_public = _requested_run_visibility(data, inherited_public)

        items = _merge_linked_err_fortunes(
            db, items, build_id, user_id, game_mode
        )

        session_id, boss_count = _insert_desktop_journey(
            db, user_id=user_id, game=game, game_mode=game_mode, build_id=build_id,
            build_name=build_name, spoiler_mode=spoiler_mode, session_type=session_type,
            timing_mode=timing_mode, is_hardcore=is_hardcore, is_public=is_public,
            items=items, now=now, token=token,
        )

        logger.info("sl_session_create uid=%s game=%s/%s session_id=%s bosses=%d items=%d",
                    user_id, game, game_mode, session_id, boss_count, len(items))
        db.commit()

    def _url(path):
        return f'https://questlog.casual-heroes.com{path}'

    return JsonResponse({
        'ok': True,
        'session_id':     session_id,
        'token':          token,
        'overlay_combined':   _url(f'/soulslike/overlay/{token}/combined/'),
        'overlay_mortality':  _url(f'/soulslike/overlay/{token}/mortality/'),
        'overlay_deaths':     _url(f'/soulslike/overlay/{token}/deaths/'),
        'overlay_hollow':     _url(f'/soulslike/overlay/{token}/hollow/'),
        'overlay_collection': _url(f'/soulslike/overlay/{token}/collection/'),
        'manage_url':         _url(f'/soulslike/runs/{token}/'),
    })


# ── Server-Sent Events (real-time push) ───────────────────────────────────────

import threading as _threading

# In-memory registry of active SSE subscribers per session token
# { token: [queue, queue, ...] }
_SSE_SUBSCRIBERS = {}
_SSE_CLIENT_COUNTS = {}
_SSE_QUEUE_CLIENTS = {}
_SSE_LOCK = _threading.Lock()
_SSE_MAX_PER_TOKEN = 20
_SSE_MAX_PER_CLIENT = 10
_SSE_MAX_TOTAL = 200


def _remove_sse_subscriber_locked(token, subscriber):
    """Remove a subscriber and its accounting while _SSE_LOCK is held."""
    subscribers = _SSE_SUBSCRIBERS.get(token, [])
    if subscriber in subscribers:
        subscribers.remove(subscriber)
    client_ip = _SSE_QUEUE_CLIENTS.pop(subscriber, None)
    if client_ip is not None:
        remaining = _SSE_CLIENT_COUNTS.get(client_ip, 0) - 1
        if remaining > 0:
            _SSE_CLIENT_COUNTS[client_ip] = remaining
        else:
            _SSE_CLIENT_COUNTS.pop(client_ip, None)
    if not subscribers:
        _SSE_SUBSCRIBERS.pop(token, None)


def sse_publish(token, data):
    """
    Push data to all browser clients subscribed to this session.
    Called by death, heartbeat, boss mark etc whenever state changes.
    data = dict that will be JSON-encoded and sent as SSE event.
    """
    with _SSE_LOCK:
        queues = _SSE_SUBSCRIBERS.get(token, [])
        dead = []
        for q in queues:
            try:
                q.put_nowait(data)
            except _queue.Full:
                # A slow but connected client must remain counted against all
                # connection limits. Drop this update rather than its quota.
                continue
            except Exception:
                dead.append(q)
        for q in dead:
            _remove_sse_subscriber_locked(token, q)


@csrf_exempt
@require_http_methods(['GET'])
def api_sl_stream(request, token):
    """
    GET /api/soulslike/session/<token>/stream/
    Server-Sent Events stream. Browser connects once, server pushes updates instantly.
    Public read-only feed for shared run pages and browser-source overlays.
    """
    reference = token
    uid = _owner_uid_from_request(request)
    overlay_key = request.headers.get('X-QuestLog-Overlay-Key', '')
    with get_db_session() as db:
        granted = resolve_journey_read(db, reference, uid, overlay_key=overlay_key)
    if granted is None:
        return JsonResponse({'error': 'Session not found'}, status=404)
    run, access_kind = granted
    token = run['session_token']

    client_ip = trusted_client_ip(request, default='unknown') or 'unknown'
    q = _queue.Queue(maxsize=50)

    with _SSE_LOCK:
        token_subscribers = _SSE_SUBSCRIBERS.get(token, [])
        total_subscribers = sum(
            len(queues) for queues in _SSE_SUBSCRIBERS.values()
        )
        if len(token_subscribers) >= _SSE_MAX_PER_TOKEN:
            return JsonResponse({'error': 'Too many concurrent stream connections'}, status=429)
        if _SSE_CLIENT_COUNTS.get(client_ip, 0) >= _SSE_MAX_PER_CLIENT:
            return JsonResponse({'error': 'Too many concurrent stream connections'}, status=429)
        if total_subscribers >= _SSE_MAX_TOTAL:
            return JsonResponse({'error': 'Stream capacity reached'}, status=503)
        if token not in _SSE_SUBSCRIBERS:
            _SSE_SUBSCRIBERS[token] = token_subscribers
        token_subscribers.append(q)
        _SSE_QUEUE_CLIENTS[q] = client_ip
        _SSE_CLIENT_COUNTS[client_ip] = (
            _SSE_CLIENT_COUNTS.get(client_ip, 0) + 1
        )

    def event_stream():
        try:
            # Keep the first yield inside the protected lifecycle so an
            # immediate disconnect still releases subscriber accounting.
            yield 'event: connected\ndata: {"ok":true}\n\n'
            while True:
                try:
                    data = q.get(timeout=25)
                except _queue.Empty:
                    data = None
                with get_db_session() as db:
                    current = resolve_journey_read(db, reference, uid, overlay_key=overlay_key)
                if current is None or current[0]['id'] != run['id']:
                    return
                if data is None:
                    yield ': ping\n\n'
                    continue
                if access_kind != 'owner':
                    fields = {
                        'event', 'boss_key', 'boss_name', 'fighting', 'defeated',
                        'session_deaths', 'deaths', 'rage_pct', 'rage_name',
                        'is_hollow', 'hollow_streak', 'session_sec', 'streak_sec',
                        'longest_sec',
                    }
                    data = {key: value for key, value in data.items() if key in fields}
                yield f'data: {json.dumps(data)}\n\n'
        except GeneratorExit:
            pass
        finally:
            with _SSE_LOCK:
                _remove_sse_subscriber_locked(token, q)

    response = StreamingHttpResponse(event_stream(), content_type='text/event-stream')
    response['Cache-Control']     = 'no-store, no-cache'
    response['X-Accel-Buffering'] = 'no'   # disable nginx buffering
    response['Access-Control-Allow-Origin'] = '*'
    return response


# =============================================================================
# TOURNAMENTS
# =============================================================================

def _fmt_time(sec):
    sec = int(sec or 0)
    h, m, s = sec // 3600, (sec % 3600) // 60, sec % 60
    return f'{h:02d}:{m:02d}:{s:02d}'


def _get_score_for_category(category: str, session_data: dict):
    """Returns (score_numeric, score_fmt) or (None, None) if doesn't qualify."""
    c = category
    deaths = session_data.get('deaths', 0) or 0
    bosses = session_data.get('bosses_defeated', 0) or 0

    if c == 'longest_life':
        v = session_data.get('longest_life_sec', 0) or 0
        return (v, _fmt_time(v))
    elif c == 'true_grit':
        if deaths < 5: return (None, None)
        v = session_data.get('true_death_rate', 0) or 0
        # Store as negative so DESC sort = lowest rate wins
        return (-round(v, 4), f'{round(v, 1)}/hr')
    elif c == 'death_machine':
        return (deaths, str(deaths))
    elif c == 'hollow_lord':
        v = session_data.get('time_in_hollow_sec', 0) or 0
        return (v, _fmt_time(v))
    elif c == 'hollow_depth':
        v = session_data.get('hollow_streak', 0) or 0
        return (v, str(v))
    elif c == 'boss_slayer':
        return (bosses, str(bosses))
    elif c == 'glass_cannon':
        if deaths < 5 or bosses < 5: return (None, None)
        v = session_data.get('true_death_rate', 0) or 0
        return (round(v, 4), f'{round(v, 1)}/hr ({bosses} bosses)')
    elif c == 'from_hollow_rising':
        v = session_data.get('hollow_boss_kills', 0) or 0
        return (v, str(v))
    elif c == 'undying':
        return (1, '1 deathless run') if deaths == 0 else (None, None)
    elif c == 'tarnished_legend':
        return (bosses, str(bosses)) if bosses > 0 else (None, None)
    elif c == 'veteran':
        return (1, '1 run')
    elif c == 'the_grind':
        v = session_data.get('session_sec', 0) or 0
        return (v, _fmt_time(v)) if v > 0 else (None, None)
    elif c == 'sisyphus':
        v = session_data.get('hardest_boss_deaths', 0) or 0
        boss_name = session_data.get('hardest_boss_name', '') or ''
        return (v, f'{v} vs {boss_name}') if v > 0 and boss_name else (None, None)
    elif c == 'hc_score':
        if not session_data.get('is_hardcore'): return (None, None)
        v = session_data.get('hc_score', 0) or 0
        return (v, f'{v} pts') if v > 0 else (None, None)
    elif c == 'hc_completions':
        if not session_data.get('is_hardcore'): return (None, None)
        if not session_data.get('hc_completed') or deaths > 0: return (None, None)
        v = session_data.get('session_sec', 0) or 0
        # Store as negative so DESC sort = fastest time wins
        return (-v, _fmt_time(v)) if v > 0 else (None, None)
    elif c == 'hc_perma':
        if not session_data.get('is_hardcore'): return (None, None)
        return (1, '1 perma-death') if deaths > 0 else (None, None)
    elif c.startswith('custom:'):
        # Custom tournaments - score = bosses defeated (a reasonable default)
        return (bosses, str(bosses)) if bosses > 0 else (deaths, str(deaths))
    return (None, None)


def _auto_enter_tournaments(db, sid: int, uid: int, username: str,
                             game: str, game_mode: str,
                             session_data: dict, started_at: int, now: int):
    """
    Called at session end. Enters the run into all tournaments the user
    registered for, where this session started within the tournament window.
    Only runs that started AND ended within the window count.
    """
    # Find tournaments user registered for that match this run
    tournaments = db.execute(text("""
        SELECT t.id, t.category, t.starts_at, t.ends_at
        FROM sl_tournament_registrations r
        JOIN sl_tournaments t ON t.id = r.tournament_id
        WHERE r.user_id = :uid
          AND t.game = :g AND t.game_mode = :gm
          AND t.is_active = 1 AND t.is_finalized = 0
          AND t.starts_at <= :started
          AND t.ends_at >= :now
    """), {'uid': uid, 'g': game, 'gm': game_mode,
           'started': started_at, 'now': now}).fetchall()

    for tid, cat, tstart, tend in tournaments:
        score, score_fmt = _get_score_for_category(cat, session_data)
        if score is None:
            continue

        try:
            # Upsert - keep best score per user per tournament
            db.execute(text("""
                INSERT INTO sl_tournament_entries
                    (tournament_id, user_id, username, session_id,
                     score, score_fmt, created_at)
                VALUES (:tid, :uid, :uname, :sid, :score, :sfmt, :now)
                ON DUPLICATE KEY UPDATE
                    score = GREATEST(score, :score),
                    score_fmt = IF(score < :score, :sfmt, score_fmt),
                    session_id = IF(score < :score, :sid, session_id)
            """), {
                'tid': tid, 'uid': uid, 'uname': username,
                'sid': sid, 'score': float(score),
                'sfmt': score_fmt, 'now': now
            })
            logger.info("tournament_entry uid=%s tid=%s cat=%s score=%s",
                        uid, tid, cat, score)
        except Exception as e:
            logger.warning("tournament_entry failed tid=%s: %s", tid, e)


# ── Tournament register/unregister ───────────────────────────────────────────

@csrf_exempt
@ratelimit(key='ip', rate='30/m', block=True)
@require_http_methods(['POST'])
def api_sl_tournament_join(request, tournament_id):
    """
    POST /api/soulslike/tournaments/<id>/join/
    POST /api/soulslike/tournaments/<id>/leave/
    Opt in or out of a tournament. Web session OR X-Listener-Key.
    """
    leaving = request.path.endswith('/leave/')
    uid = _owner_uid_from_request(request)
    if not uid:
        return JsonResponse({'error': 'Authentication required'}, status=401)

    now = int(time.time())
    with get_db_session() as db:
        active_user = db.execute(text(
            "SELECT 1 FROM web_users "
            "WHERE id=:uid AND is_banned=0 AND COALESCE(is_disabled, 0)=0"
        ), {'uid': uid}).scalar()
        if not active_user:
            return JsonResponse({'error': 'Authentication required'}, status=401)
        t = db.execute(text(
            "SELECT id, ends_at, is_finalized FROM sl_tournaments WHERE id=:id"
        ), {'id': tournament_id}).fetchone()
        if not t:
            return JsonResponse({'error': 'Tournament not found'}, status=404)
        if t[2]:
            return JsonResponse({'error': 'Tournament already finalized'}, status=400)
        if t[1] < now:
            return JsonResponse({'error': 'Tournament has ended'}, status=400)

        if leaving:
            db.execute(text(
                "DELETE FROM sl_tournament_registrations "
                "WHERE tournament_id=:tid AND user_id=:uid"
            ), {'tid': tournament_id, 'uid': uid})
        else:
            db.execute(text(
                "INSERT IGNORE INTO sl_tournament_registrations "
                "(tournament_id, user_id, registered_at) VALUES (:tid, :uid, :now)"
            ), {'tid': tournament_id, 'uid': uid, 'now': now})
        db.commit()

    response = JsonResponse({'ok': True, 'joined': not leaving})
    response['Access-Control-Allow-Origin'] = '*'
    return response


# ── Tournament list ───────────────────────────────────────────────────────────

@require_http_methods(['GET'])
def api_sl_tournaments(request):
    """
    GET /api/soulslike/tournaments/
    ?game=elden_ring&status=active|upcoming|past|all
    Returns tournaments with participant counts and user's join status.
    """
    game   = request.GET.get('game', 'all')[:32]
    status = request.GET.get('status', 'active')[:10]
    now    = int(time.time())
    if game not in {'all', 'elden_ring', 'err'}:
        game = 'all'

    uid = _owner_uid_from_request(request)

    if status == 'active':
        where = "t.starts_at <= :now AND t.ends_at >= :now AND t.is_active=1"
    elif status == 'upcoming':
        where = "t.starts_at > :now AND t.is_active=1"
    elif status == 'past':
        # Only show past tournaments that actually had participants
        where = "(t.ends_at < :now OR t.is_finalized=1)"
        having = "HAVING participant_count > 0"
    else:
        where = "1=1"

    having = locals().get('having', '')

    with get_db_session() as db:
        game_filter = '1=1' if game == 'all' else 't.game=:g'
        rows = db.execute(text(f"""
            SELECT t.id, t.name, t.season_type, t.game, t.game_mode,
                   t.category, t.starts_at, t.ends_at,
                   t.is_finalized, t.banner_color, t.description,
                   COUNT(DISTINCT r.user_id) as participant_count,
                   MAX(CASE WHEN r.user_id=:uid THEN 1 ELSE 0 END) as is_joined
            FROM sl_tournaments t
            LEFT JOIN sl_tournament_registrations r ON r.tournament_id=t.id
            WHERE {game_filter} AND {where}
            GROUP BY t.id
            {having}
            ORDER BY t.starts_at DESC LIMIT 100
        """), {'g': game, 'now': now, 'uid': uid or -1}).fetchall()

    def time_str(start, end):
        if now < start:
            d = (start - now) // 86400
            return f'Starts in {d}d' if d > 0 else f'Starts in {(start-now)//3600}h'
        elif now <= end:
            diff = end - now
            d, h = diff // 86400, (diff % 86400) // 3600
            return f'{d}d {h}h left' if d > 0 else f'{h}h left'
        return 'Ended'

    return JsonResponse({'tournaments': [
        {
            'id':                r[0],
            'name':              r[1],
            'season_type':       r[2],
            'game':              r[3],
            'game_mode':         r[4] or 'vanilla',
            'category':          r[5],
            'starts_at':         r[6],
            'ends_at':           r[7],
            'is_finalized':      bool(r[8]),
            'is_active':         r[6] <= now <= r[7],
            'banner_color':      r[9] or '#d97706',
            'description':       r[10] or '',
            'participant_count': r[11] or 0,
            'is_joined':         bool(r[12]),
            'time_str':          time_str(r[6], r[7]),
        }
        for r in rows
    ]})


# ── Tournament detail + live leaderboard ─────────────────────────────────────

@require_http_methods(['GET'])
def api_sl_tournament_detail(request, tournament_id):
    """
    GET /api/soulslike/tournaments/<id>/
    Tournament info + live leaderboard + user's current rank.
    """
    now = int(time.time())
    uid = _owner_uid_from_request(request)

    with get_db_session() as db:
        t = db.execute(text("""
            SELECT t.id, t.name, t.season_type, t.game, t.game_mode,
                   t.category, t.starts_at, t.ends_at,
                   t.is_finalized, t.banner_color, t.description,
                   COUNT(DISTINCT r.user_id) as participant_count,
                   MAX(CASE WHEN r.user_id=:uid THEN 1 ELSE 0 END) as is_joined
            FROM sl_tournaments t
            LEFT JOIN sl_tournament_registrations r ON r.tournament_id=t.id
            WHERE t.id=:id GROUP BY t.id
        """), {'id': tournament_id, 'uid': uid or -1}).fetchone()
        if not t:
            return JsonResponse({'error': 'Tournament not found'}, status=404)

        if t[8]:  # finalized
            entries = db.execute(text("""
                SELECT username, final_rank, score, score_fmt, flair_awarded, user_id
                FROM sl_tournament_results
                WHERE tournament_id=:id ORDER BY final_rank LIMIT 100
            """), {'id': tournament_id}).fetchall()
            leaderboard = [
                {'rank': r[1], 'username': r[0], 'score': float(r[2]),
                 'score_fmt': r[3], 'flair_awarded': bool(r[4]),
                 'is_me': r[5] == uid}
                for r in entries
            ]
        else:  # live
            entries = db.execute(text("""
                SELECT username, MAX(score) as best, score_fmt,
                       COUNT(*) as run_count, user_id
                FROM sl_tournament_entries
                WHERE tournament_id=:id
                GROUP BY user_id, username
                ORDER BY best DESC LIMIT 100
            """), {'id': tournament_id}).fetchall()
            leaderboard = [
                {'rank': i+1, 'username': r[0], 'score': float(r[1]),
                 'score_fmt': r[2], 'run_count': r[3], 'is_me': r[4] == uid}
                for i, r in enumerate(entries)
            ]

        # Personal rank
        personal = None
        if uid:
            my_score = db.execute(text(
                "SELECT MAX(score), score_fmt FROM sl_tournament_entries "
                "WHERE tournament_id=:tid AND user_id=:uid GROUP BY user_id"
            ), {'tid': tournament_id, 'uid': uid}).fetchone()
            if my_score:
                my_rank = next((e['rank'] for e in leaderboard if e.get('is_me')), None)
                personal = {'rank': my_rank, 'score': float(my_score[0]),
                            'score_fmt': my_score[1]}

    def time_str(start, end):
        if now < start:
            d = (start - now) // 86400
            return f'Starts in {d}d' if d > 0 else f'Starts in {(start-now)//3600}h'
        elif now <= end:
            diff = end - now
            d, h = diff // 86400, (diff % 86400) // 3600
            return f'{d}d {h}h left' if d > 0 else f'{h}h left'
        return 'Ended'

    return JsonResponse({
        'id':                t[0],
        'name':              t[1],
        'season_type':       t[2],
        'game':              t[3],
        'game_mode':         t[4] or 'vanilla',
        'category':          t[5],
        'starts_at':         t[6],
        'ends_at':           t[7],
        'is_finalized':      bool(t[8]),
        'is_active':         t[6] <= now <= t[7],
        'banner_color':      t[9] or '#d97706',
        'description':       t[10] or '',
        'participant_count': t[11] or 0,
        'is_joined':         bool(t[12]),
        'time_str':          time_str(t[6], t[7]),
        'leaderboard':       leaderboard,
        'personal':          personal,
    })


# ── Admin: finalize + create ──────────────────────────────────────────────────

@web_admin_required
@require_http_methods(['POST'])
def api_sl_tournament_finalize(request, tournament_id):
    """Admin only - lock results, award flairs to top 3."""
    now = int(time.time())
    with get_db_session() as db:
        t = db.execute(text(
            "SELECT id, prize_flair_id FROM sl_tournaments WHERE id=:id"
        ), {'id': tournament_id}).fetchone()
        if not t:
            return JsonResponse({'error': 'Not found'}, status=404)

        entries = db.execute(text("""
            SELECT user_id, username, MAX(score) as best, score_fmt
            FROM sl_tournament_entries WHERE tournament_id=:id
            GROUP BY user_id, username ORDER BY best DESC LIMIT 100
        """), {'id': tournament_id}).fetchall()

        for i, (fuid, funame, fscore, sfmt) in enumerate(entries):
            rank = i + 1
            flair_awarded = 0
            if rank <= 3 and t[1]:
                flair_awarded = 1
                db.execute(text(
                    "INSERT IGNORE INTO web_user_flairs (user_id, flair_id, earned_at) "
                    "VALUES (:uid, :fid, :now)"
                ), {'uid': fuid, 'fid': t[1], 'now': now})
            db.execute(text("""
                INSERT INTO sl_tournament_results
                    (tournament_id, user_id, username, final_rank,
                     score, score_fmt, flair_awarded, created_at)
                VALUES (:tid, :uid, :uname, :rank, :score, :sfmt, :fa, :now)
                ON DUPLICATE KEY UPDATE final_rank=:rank, flair_awarded=:fa
            """), {'tid': tournament_id, 'uid': fuid, 'uname': funame,
                   'rank': rank, 'score': float(fscore), 'sfmt': sfmt,
                   'fa': flair_awarded, 'now': now})

        db.execute(text(
            "UPDATE sl_tournaments SET is_finalized=1, is_active=0 WHERE id=:id"
        ), {'id': tournament_id})
        db.commit()

    return JsonResponse({'ok': True, 'ranked': len(entries)})


@web_admin_required
@require_http_methods(['GET', 'POST', 'DELETE'])
def api_sl_admin_tournaments(request, tournament_id=None):
    """Admin: list / create / delete tournaments."""
    now = int(time.time())

    # DELETE a specific tournament
    if request.method == 'DELETE' and tournament_id:
        with get_db_session() as db:
            db.execute(text("DELETE FROM sl_tournament_entries WHERE tournament_id=:id"), {'id': tournament_id})
            db.execute(text("DELETE FROM sl_tournament_registrations WHERE tournament_id=:id"), {'id': tournament_id})
            db.execute(text("DELETE FROM sl_tournament_results WHERE tournament_id=:id"), {'id': tournament_id})
            db.execute(text("DELETE FROM sl_tournaments WHERE id=:id"), {'id': tournament_id})
            db.commit()
        return JsonResponse({'ok': True})

    if request.method == 'GET':
        with get_db_session() as db:
            rows = db.execute(text("""
                SELECT t.id, t.name, t.season_type, t.game, t.game_mode,
                       t.category, t.starts_at, t.ends_at,
                       t.is_finalized, t.is_active,
                       COUNT(DISTINCT r.user_id) as participants
                FROM sl_tournaments t
                LEFT JOIN sl_tournament_registrations r ON r.tournament_id=t.id
                GROUP BY t.id ORDER BY t.starts_at DESC LIMIT 200
            """)).fetchall()
        return JsonResponse({'tournaments': [
            {'id': r[0], 'name': r[1], 'season_type': r[2], 'game': r[3],
             'game_mode': r[4], 'category': r[5], 'starts_at': r[6],
             'ends_at': r[7], 'is_finalized': bool(r[8]),
             'is_active': bool(r[9]), 'participants': r[10]}
            for r in rows
        ]})

    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    with get_db_session() as db:
        db.execute(text("""
            INSERT INTO sl_tournaments
                (name, description, season_type, game, game_mode, category,
                 starts_at, ends_at, is_active, banner_color, created_by, created_at)
            VALUES
                (:name, :desc, :stype, :game, :gmode, :cat,
                 :start, :end, 1, :color, :uid, :now)
        """), {
            'name':  sanitize_text(str(data.get('name', ''))[:200]),
            'desc':  sanitize_text(str(data.get('description', ''))[:1000]),
            'stype': str(data.get('season_type', 'custom'))[:30],
            'game':  str(data.get('game', 'elden_ring'))[:32],
            'gmode': str(data.get('game_mode', 'vanilla'))[:32],
            'cat':   str(data.get('category', 'longest_life'))[:40],
            'start': safe_int(data.get('starts_at'), now),
            'end':   safe_int(data.get('ends_at'), now + 604800),
            'color': str(data.get('banner_color', '#d97706'))[:20],
            'uid':   request.web_user.id, 'now': now,
        })
        tid = db.execute(text("SELECT LAST_INSERT_ID()")).scalar()
        db.commit()

    return JsonResponse({'ok': True, 'tournament_id': tid})
