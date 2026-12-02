"""Mortal Shell II hub, catalog, builder, matchup, and build views."""

import json
import logging
import time
from urllib.parse import urlencode

from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.public_errors import PublicInputError
from app.db import get_db_session
from app.questlog_web.helpers import add_web_user_context, web_verified_required
from app.questlog_web.views_pages import (
    _sl_public_share_token,
    render_soulslike_live_game,
    safe_int,
)


logger = logging.getLogger(__name__)


@ensure_csrf_cookie
@add_web_user_context
def soulslike_mortal_shell_2_home(request):
    """Mortal Shell II destination using the shared game-home UI."""
    return render_soulslike_live_game(request, 'mortal_shell_2')


@ensure_csrf_cookie
@add_web_user_context
def soulslike_mortal_shell_2(request):
    """Mortal Shell II player dashboard and compact build lab."""
    from .mortal_shell_2_builds import present_snapshot, snapshot_from_row
    from .mortal_shell_2_reference import build_reference_data
    from .mortal_shell_2_releases import (
        integration_status, mortal_shell_2_boss_registry,
    )
    from app.questlog_web.soulslike_games import get_soulslike_game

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
    from app.questlog_web.soulslike_intelligence import load_owned_boss_wall_analysis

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
    from .mortal_shell_2_reference import (
        build_reference_data,
        tarstone_reference_rows,
    )
    from .mortal_shell_2_releases import integration_status

    integration = integration_status()
    release = integration.get('release')
    stone_by_id = {
        row['source_id']: row for row in tarstone_reference_rows(release)
    }
    references = build_reference_data(release)
    for weapon in references.get('weapons') or []:
        for stone in weapon.get('compatible_upgrades') or []:
            stone_by_id.setdefault(stone['source_id'], stone)
    stones = sorted(
        stone_by_id.values(),
        key=lambda stone: (
            str(stone.get('category') or ''),
            str(stone.get('name') or '').casefold(),
        ),
    )
    return render(request, 'questlog_web/mortal_shell_2_tarstones.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_mortal_shell_2_tarstones',
        'integration': integration,
        'tarstone_count': len(stones),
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
@require_http_methods(['GET'])
def mortal_shell_2_catalog_detail(request, category, source_id):
    """A stable player-facing page for every non-weapon MS2 catalog row."""
    from .mortal_shell_2_reference import (
        build_reference_data, item_reference_rows, permanent_pickup_reference,
        seal_reference, shell_reference_rows, tarstone_reference_rows,
    )
    from .mortal_shell_2_releases import integration_status

    integration = integration_status()
    release = integration.get('release')
    if category == 'shells':
        rows, identity_fields = shell_reference_rows(release), ('source_id',)
    elif category == 'tarstones':
        rows_by_id = {
            str(row.get('source_id')): row
            for row in tarstone_reference_rows(release)
        }
        for weapon in build_reference_data(release).get('weapons') or []:
            for stone in weapon.get('compatible_upgrades') or []:
                rows_by_id.setdefault(str(stone.get('source_id')), stone)
        rows, identity_fields = list(rows_by_id.values()), ('source_id', 'asset_id')
    elif category == 'pickups':
        rows = permanent_pickup_reference().get('items') or []
        identity_fields = ('item_id', 'internal_item_id')
    elif category == 'seals':
        rows = seal_reference().get('seals') or []
        identity_fields = ('seal_id', 'internal_item_id')
    elif category == 'items':
        rows, identity_fields = item_reference_rows(release), (
            'source_id', 'item_id', 'asset_id',
        )
    else:
        raise Http404('Mortal Shell II catalog family not found')

    record = next((
        row for row in rows
        if any(str(row.get(field) or '') == source_id for field in identity_fields)
    ), None)
    if not record:
        raise Http404('Mortal Shell II catalog entry not found')
    item = dict(record)
    item['name'] = item.get('name') or item.get('display_name') or source_id
    return render(request, 'questlog_web/mortal_shell_2_catalog_detail.html', {
        'web_user': request.web_user,
        'active_page': f'soulslike_mortal_shell_2_{category}',
        'integration': integration,
        'category': category,
        'item': item,
        'back_url': f'/soulslike/mortal-shell-2/{category}/',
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
    from app.questlog_web.soulslike_run_snapshots import advance_active_run_build_segments

    if request.method == 'POST':
        if not request.web_user:
            return redirect(reverse(
                'questlog_web_login', query={'next': request.get_full_path()},
            ))
        if not request.web_user.email_verified:
            query = request.GET.copy()
            query.appendlist('verify_required', '1')
            return redirect(reverse('questlog_web_soulslike_builder', query=query))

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
                    from app.questlog_web.views_soulslike import attach_owned_journey_build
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
                    return redirect(reverse(
                        'questlog_web_ms2_boss_detail',
                        kwargs={'source_id': boss_id},
                        query={'build': token},
                    ))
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

    from app.questlog_web.views_soulslike import builder_journey_context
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
    except PublicInputError as exc:
        return JsonResponse({"error": exc.public_message}, status=400)
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid build request."}, status=400)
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
