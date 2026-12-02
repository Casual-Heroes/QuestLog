"""
Remnant 2 views - Hub, Builder, Runs, Run Detail, and API endpoints.
Lives under /soulslike/r2/
Mirrors existing SoulsLike infrastructure exactly - same auth, same patterns.
"""
import json
import secrets
import time

from django.http import Http404, JsonResponse
from django.shortcuts import render, redirect
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit

from app.public_errors import PublicInputError
from app.db import get_db_session
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.questlog_web.helpers import sanitize_text, award_xp, web_login_required, add_web_user_context, require_verified
from app.questlog_web.views_pages import safe_int
from .catalog import (
    BUILD_ID, TRAIT_POINT_CAP, builder_payloads, release_status, system_dataset,
    affix_options, catalog as release_catalog, static_icon_url,
    validate_build_state,
)


@ensure_csrf_cookie
@add_web_user_context
def remnant_2_home(request):
    """Render the existing Remnant II destination unchanged."""
    from app.questlog_web.views_pages import render_soulslike_live_game

    return render_soulslike_live_game(request, "remnant_2")


def _decode_release_build(raw):
    try:
        state = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return None
    if (isinstance(state, dict)
            and state.get("schema") == "questlog.r2.build.v2"
            and str(state.get("game_build_id")) == BUILD_ID):
        return state
    return None


def _release_archetype_names(state):
    if not state:
        return "", "", None
    by_source = {row["source_id"]: row for row in builder_payloads()["archetypes"]}
    selected = state.get("archetypes") or {}
    primary = by_source.get(selected.get("primary")) or {}
    secondary = by_source.get(selected.get("secondary")) or {}
    return primary.get("name", ""), secondary.get("name", ""), primary.get("image_path")


# ── Hub ──────────────────────────────────────────────────────────────────────

@add_web_user_context
def r2_hub(request):
    legacy_counts = {'builds': 0, 'journeys': 0}
    try:
        with get_db_session() as db:
            table_names = {
                row[0] for row in db.execute(text("""
                    SELECT TABLE_NAME FROM information_schema.TABLES
                    WHERE TABLE_SCHEMA=DATABASE()
                      AND TABLE_NAME IN ('r2_builds', 'r2_runs')
                """)).fetchall()
            }
            if 'r2_builds' in table_names:
                legacy_counts['builds'] = int(db.execute(text(
                    'SELECT COUNT(*) FROM r2_builds WHERE is_public=1'
                )).scalar() or 0)
            if 'r2_runs' in table_names:
                legacy_counts['journeys'] = int(db.execute(text(
                    'SELECT COUNT(*) FROM r2_runs WHERE is_public=1'
                )).scalar() or 0)
    except Exception:
        # The return-status page stays useful before the refreshed schema is
        # imported into a new environment.
        pass

    return render(request, 'questlog_web/r2_hub.html', {
        'web_user': request.web_user,
        'active_page': 'questlog_web_r2_hub',
        'legacy_counts': legacy_counts,
    })


# ── Builder ───────────────────────────────────────────────────────────────────

@add_web_user_context
def r2_builder(request):
    """Build planner - archetypes, gear, traits, weapons."""
    from app.questlog_web.views_soulslike import builder_journey_context
    share_token = request.GET.get('load', '')[:32]
    load_build = None
    if share_token:
        with get_db_session() as db:
            row = db.execute(text(
                'SELECT id, name, description, is_public, primary_archetype_id, '
                'secondary_archetype_id, primary_skill_id, secondary_skill_id, '
                'amulet_id, trait_points_json, playstyle, notes, user_id '
                'FROM r2_builds WHERE share_token=:tok'
            ), {'tok': share_token}).fetchone()
            if row:
                is_owner = bool(request.web_user and request.web_user.id == row[12])
                if not row[3] and not is_owner:
                    row = None
            if row:
                load_build = dict(zip([
                    'id', 'name', 'description', 'is_public',
                    'primary_archetype_id', 'secondary_archetype_id',
                    'primary_skill_id', 'secondary_skill_id',
                    'amulet_id', 'trait_points_json', 'playstyle', 'notes', 'user_id'
                ], row))
                release_state = _decode_release_build(load_build.pop('trait_points_json', None))
                if release_state:
                    load_build['state'] = release_state
                    load_build['share_token'] = share_token

    builder_saved_builds = []
    if request.web_user:
        try:
            with get_db_session() as db:
                rows = db.execute(text("""
                    SELECT name, share_token, trait_points_json, is_public,
                           playstyle
                    FROM r2_builds WHERE user_id=:uid
                    ORDER BY updated_at DESC LIMIT 100
                """), {'uid': request.web_user.id}).fetchall()
            for row in rows:
                primary, secondary, _ = _release_archetype_names(
                    _decode_release_build(row[2]),
                )
                archetypes = ' / '.join(
                    name for name in (primary, secondary) if name
                ) or 'No Archetypes'
                playstyle = str(row[4] or '').strip()
                builder_saved_builds.append({
                    'name': row[0],
                    'load_param': 'load',
                    'load_value': row[1],
                    'meta': (
                        f'{archetypes} · {playstyle}'
                        if playstyle else archetypes
                    ),
                    'is_public': bool(row[3]),
                })
        except SQLAlchemyError:
            pass

    return render(request, 'questlog_web/r2_builder.html', {
        'web_user': request.web_user,
        'load_build': load_build,
        'load_build_is_owner': bool(
            load_build and request.web_user
            and int(load_build.get('user_id') or 0) == request.web_user.id
        ),
        'share_token': share_token,
        'active_page': 'soulslike_builder',
        'builder_game': 'remnant_2',
        'r2_release': release_status(),
        'builder_saved_builds': builder_saved_builds,
        'builder_saved_build_game': 'remnant_2',
        'builder_my_builds_url': '/soulslike/r2/my-builds/',
        'builder_public_builds_url': '/soulslike/builds/?game=remnant_2',
        **builder_journey_context(request, 'remnant_2'),
        'weapon_slots': [
            ('main',      'fas fa-crosshairs', 'Long Gun'),
            ('secondary', 'fas fa-gun',         'Hand Gun'),
            ('melee',     'fas fa-khanda',       'Melee'),
        ],
        'playstyle_tags': (
            ('pve', 'General PvE'), ('bossing', 'Bossing'),
            ('hardcore', 'Hardcore'), ('support', 'Co-op Support'),
            ('mod', 'Mod Power'), ('skill', 'Skill Damage'),
            ('melee', 'Melee'), ('ranged', 'Ranged'),
        ),
    })


@add_web_user_context
def r2_database_detail(request, category, item_id):
    """Player-facing class and encounter detail for build 16320528."""
    build_token = ''.join(
        char for char in request.GET.get('build', '')[:32]
        if char.isalnum() or char in {'-', '_'}
    )
    if category not in {'archetypes', 'bosses', 'aberrations'}:
        raise Http404('This Remnant 2 detail page does not exist')
    rows = builder_payloads()[category] if category in {'archetypes', 'bosses'} else release_catalog(category)
    row = next((item for item in rows if int(item.get('id') or 0) == int(item_id)), None)
    if not row:
        raise Http404('Remnant 2 record not found')
    item = dict(row)
    if category == 'archetypes':
        package_names = {
            value.get('package'): value.get('name')
            for catalog_name in ('weapons', 'armor', 'engrams')
            for value in release_catalog(catalog_name)
        }
        item['starting_gear'] = [
            package_names.get(path) or path.rsplit('/', 1)[-1].replace('_', ' ')
            for path in item.get('starting_gear_paths') or []
        ]
        builder_url = '/soulslike/builder/?game=remnant_2&archetype=' + item['source_id']
    else:
        builder_url = '/soulslike/builder/?game=remnant_2&boss=' + item['source_id']
        if build_token:
            builder_url += '&load=' + build_token
    return render(request, 'questlog_web/r2_database_detail.html', {
        'web_user': request.web_user,
        'active_page': 'soulslike_database',
        'record': item,
        'record_category': category,
        'builder_url': builder_url,
        'build_token': build_token,
        'r2_release': release_status(),
    })


# ── My Builds ─────────────────────────────────────────────────────────────────

@web_login_required
@add_web_user_context
def r2_my_builds(request):
    uid = request.web_user.id
    with get_db_session() as db:
        rows = db.execute(text("""
            SELECT b.id, b.name, b.share_token, b.is_public, b.playstyle,
                   b.created_at, b.updated_at,
                   b.trait_points_json,
                   a1.name as primary_arch, a2.name as secondary_arch
            FROM r2_builds b
            LEFT JOIN r2_archetypes a1 ON b.primary_archetype_id = a1.id
            LEFT JOIN r2_archetypes a2 ON b.secondary_archetype_id = a2.id
            WHERE b.user_id = :uid
            ORDER BY b.updated_at DESC LIMIT 50
        """), {'uid': uid}).fetchall()

        builds = []
        for r in rows:
            primary_arch, secondary_arch, _ = _release_archetype_names(_decode_release_build(r[7]))
            builds.append({
                'id': r[0], 'name': r[1], 'token': r[2], 'is_public': r[3],
                'playstyle': r[4], 'created_at': r[5], 'updated_at': r[6],
                'primary_arch': primary_arch or r[8] or '',
                'secondary_arch': secondary_arch or r[9] or '',
            })

    return render(request, 'questlog_web/r2_my_builds.html', {
        'web_user': request.web_user,
        'active_page': 'questlog_web_r2_my_builds',
        'builds': builds,
    })


# ── Runs list ─────────────────────────────────────────────────────────────────

@web_login_required
@add_web_user_context
def r2_runs(request):
    uid = request.web_user.id
    with get_db_session() as db:
        rows = db.execute(text("""
            SELECT r.token, r.name, r.run_type, r.is_hardcore, r.is_active,
                   r.is_public, r.death_count, r.bosses_killed, r.items_found,
                   r.created_at, r.completed_at,
                   b.name as build_name,
                   GROUP_CONCAT(z.world ORDER BY z.world SEPARATOR ', ') as zones
            FROM r2_runs r
            LEFT JOIN r2_builds b ON r.build_id = b.id
            LEFT JOIN r2_run_zones z ON z.run_id = r.id
            WHERE r.user_id = :uid
            GROUP BY r.id
            ORDER BY r.created_at DESC LIMIT 50
        """), {'uid': uid}).fetchall()

        runs = []
        for row in rows:
            runs.append({
                'token': row[0], 'name': row[1], 'run_type': row[2],
                'is_hardcore': row[3], 'is_active': row[4], 'is_public': row[5],
                'deaths': row[6], 'bosses_killed': row[7], 'items_found': row[8],
                'created_at': row[9], 'completed_at': row[10],
                'build_name': row[11] or '', 'zones': row[12] or '',
            })

        # Previous completed runs available for import
        completed = db.execute(text("""
            SELECT token, name, completed_at, bosses_killed, items_found
            FROM r2_runs
            WHERE user_id = :uid AND is_active = 0
            ORDER BY completed_at DESC LIMIT 20
        """), {'uid': uid}).fetchall()

        previous_runs = [
            {'token': r[0], 'name': r[1], 'completed_at': r[2],
             'bosses_killed': r[3], 'items_found': r[4]}
            for r in completed
        ]

    return render(request, 'questlog_web/r2_runs.html', {
        'web_user': request.web_user,
        'active_page': 'questlog_web_r2_runs',
        'runs': runs,
        'previous_runs': previous_runs,
        'worlds': [
            {'name': "N'Erud"},
            {'name': 'Yaesha'},
            {'name': 'Losomn'},
            {'name': 'Root Earth'},
            {'name': 'Labyrinth'},
        ],
    })


# ── Run Detail ────────────────────────────────────────────────────────────────

@add_web_user_context
def r2_run_detail(request, token):
    uid = request.web_user.id if request.web_user else None
    with get_db_session() as db:
        run = db.execute(text("""
            SELECT r.id, r.token, r.name, r.run_type, r.is_hardcore, r.is_active,
                   r.is_public, r.death_count, r.session_death_count,
                   r.bosses_killed, r.items_found, r.created_at, r.completed_at,
                   r.user_id, r.build_id,
                   u.username, u.avatar_url,
                   b.name as build_name
            FROM r2_runs r
            JOIN web_users u ON r.user_id = u.id
            LEFT JOIN r2_builds b ON r.build_id = b.id
            WHERE r.token = :tok
        """), {'tok': token}).fetchone()

        if not run:
            from django.http import Http404
            raise Http404

        is_owner = uid and run[13] == uid
        if not run[6] and not is_owner:
            from django.http import Http404
            raise Http404

        run_id = run[0]

        # Zones for this run
        zones = [r[0] for r in db.execute(text(
            'SELECT world FROM r2_run_zones WHERE run_id=:rid ORDER BY world'
        ), {'rid': run_id}).fetchall()]

        # Bosses for this run (filtered by spawned=1 OR all if owner)
        boss_rows = db.execute(text("""
            SELECT rb.boss_id, rb.spawned, rb.killed, rb.killed_at,
                   b.name, b.boss_type, b.world, b.zone, b.drop_notes, b.dlc
            FROM r2_run_bosses rb
            JOIN r2_bosses b ON rb.boss_id = b.id
            WHERE rb.run_id = :rid
            ORDER BY b.world, b.boss_type, b.name
        """), {'rid': run_id}).fetchall()

        # Reference pool (all bosses for this run's zones, not yet added)
        zone_filter = zones if zones else []
        if zone_filter:
            placeholders = ','.join([f':z{i}' for i in range(len(zone_filter))])
            params = {'rid': run_id}
            params.update({f'z{i}': z for i, z in enumerate(zone_filter)})
            available_bosses = db.execute(text(f"""
                SELECT b.id, b.name, b.boss_type, b.world, b.zone, b.drop_notes, b.dlc
                FROM r2_bosses b
                WHERE b.world IN ({placeholders})
                  AND b.id NOT IN (
                      SELECT boss_id FROM r2_run_bosses WHERE run_id = :rid
                  )
                ORDER BY b.world, b.boss_type, b.name
            """), params).fetchall()
        else:
            available_bosses = db.execute(text("""
                SELECT b.id, b.name, b.boss_type, b.world, b.zone, b.drop_notes, b.dlc
                FROM r2_bosses b
                WHERE b.id NOT IN (
                    SELECT boss_id FROM r2_run_bosses WHERE run_id = :rid
                )
                ORDER BY b.world, b.boss_type, b.name
            """), {'rid': run_id}).fetchall()

        # Items found this run
        item_rows = db.execute(text("""
            SELECT ri.item_type, ri.item_id, ri.found, ri.found_at
            FROM r2_run_items ri
            WHERE ri.run_id = :rid
            ORDER BY ri.item_type, ri.item_id
        """), {'rid': run_id}).fetchall()

    run_data = {
        'id': run[0], 'token': run[1], 'name': run[2], 'run_type': run[3],
        'is_hardcore': run[4], 'is_active': run[5], 'is_public': run[6],
        'deaths': run[7], 'session_deaths': run[8],
        'bosses_killed': run[9], 'items_found': run[10],
        'created_at': run[11], 'completed_at': run[12],
        'user_id': run[13], 'build_id': run[14],
        'username': run[15], 'avatar': run[16], 'build_name': run[17] or '',
    }

    bosses = [{'boss_id': r[0], 'spawned': r[1], 'killed': r[2], 'killed_at': r[3],
               'name': r[4], 'boss_type': r[5], 'world': r[6], 'zone': r[7],
               'drops': r[8], 'dlc': r[9]} for r in boss_rows]

    ref_bosses = [{'id': r[0], 'name': r[1], 'boss_type': r[2], 'world': r[3],
                   'zone': r[4], 'drops': r[5], 'dlc': r[6]} for r in available_bosses]

    items = [{'type': r[0], 'item_id': r[1], 'found': r[2], 'found_at': r[3]}
             for r in item_rows]

    return render(request, 'questlog_web/r2_run_detail.html', {
        'web_user': request.web_user,
        'active_page': 'questlog_web_r2_run_detail',
        'run': run_data,
        'is_owner': is_owner,
        'zones': zones,
        'bosses': bosses,
        'ref_bosses': ref_bosses,
        'items': items,
        'zones_json': json.dumps(zones),
        'bosses_json': json.dumps(bosses),
        'items_json': json.dumps(items),
    })


# ── API: Reference data ───────────────────────────────────────────────────────

def api_r2_archetypes(request):
    return JsonResponse({'build_id': release_status()['build_id'],
                         'archetypes': list(builder_payloads()['archetypes'])})


def api_r2_weapons(request):
    wtype = request.GET.get('type', '')[:20]
    # The builder uses the installed-build per-level rows directly. Keeping the
    # supplied level model avoids reimplementing upgrade rounding in JavaScript.
    rows = []
    for source in builder_payloads()['weapons']:
        row = dict(source)
        row.pop('base_stats', None)
        rows.append(row)
    if wtype in ('melee', 'long gun', 'hand gun'):
        rows = [row for row in rows if row.get('type') == wtype]
    return JsonResponse({'build_id': release_status()['build_id'], 'weapons': rows})


def api_r2_mods(request):
    rows = [row for row in builder_payloads()['mods_mutators'] if row.get('kind') == 'mod']
    return JsonResponse({'build_id': release_status()['build_id'], 'mods': rows})


def api_r2_mutators(request):
    mtype = request.GET.get('type', '')[:10]
    rows = [row for row in builder_payloads()['mods_mutators'] if row.get('kind') == 'mutator']
    if mtype in ('ranged', 'melee'):
        rows = [row for row in rows if row.get('type') == mtype]
    return JsonResponse({'build_id': release_status()['build_id'], 'mutators': rows})


def api_r2_armor(request):
    slot = request.GET.get('slot', '')[:10]
    rows = list(builder_payloads()['armor'])
    if slot in ('helm', 'torso', 'legs', 'gloves'):
        rows = [row for row in rows if row.get('slot') == slot]
    return JsonResponse({'build_id': release_status()['build_id'], 'armor': rows})


def api_r2_rings(request):
    return JsonResponse({'build_id': release_status()['build_id'],
                         'rings': list(builder_payloads()['rings'])})


def api_r2_amulets(request):
    return JsonResponse({'build_id': release_status()['build_id'],
                         'amulets': list(builder_payloads()['amulets'])})


def api_r2_relics(request):
    return JsonResponse({'build_id': release_status()['build_id'],
                         'relics': list(builder_payloads()['relics'])})


def api_r2_relic_fragments(request):
    rows = []
    for row in builder_payloads()['relic_fragments']:
        item = dict(row)
        item['type'] = item.get('fragment_type')
        item['value'] = item.get('effect_value')
        rows.append(item)
    return JsonResponse({'build_id': release_status()['build_id'],
                         'fragments': rows, 'fusions': []})


def api_r2_traits(request):
    archetype_by_trait = {
        row.get('trait_source_id'): row.get('id')
        for row in builder_payloads()['archetypes']
        if row.get('trait_source_id')
    }
    rows = []
    for row in builder_payloads()['traits']:
        item = dict(row)
        item['category'] = item.get('trait_type', 'unlockable')
        item['archetype_id'] = archetype_by_trait.get(item.get('source_id'))
        rows.append(item)
    return JsonResponse({'build_id': release_status()['build_id'], 'traits': rows})


def api_r2_bosses(request):
    world = request.GET.get('world', '')[:64]
    btype = request.GET.get('type', '')[:20]
    difficulty = request.GET.get('difficulty', 'survivor')[:20]
    rows = list(builder_payloads()['bosses'])
    if world:
        rows = [row for row in rows if row.get('world') == world]
    if btype in ('campaign_boss', 'world_boss', 'miniboss'):
        rows = [row for row in rows if row.get('type', '').replace(' ', '_') == btype]
    return JsonResponse({'build_id': BUILD_ID, 'bosses': [
        {
            'id': row['id'], 'source_id': row['source_id'], 'name': row['name'],
            'type': row.get('type'), 'world': row.get('world'),
            'zone': row.get('zone'), 'dlc': row.get('dlc'),
            'image_path': row.get('image_path'),
            'base_defenses': row.get('base_defenses'), 'rewards': row.get('rewards'),
            'detail_url': row.get('detail_url'),
            'affixes': affix_options(row.get('type'), difficulty),
            'affixes_by_difficulty': row.get('affixes_by_difficulty') or {},
        }
        for row in rows
    ]})


def api_r2_aberrations(request):
    difficulty = request.GET.get('difficulty', 'survivor')[:20]
    world = request.GET.get('world', '')[:40]
    dlc = request.GET.get('dlc', '')[:16]
    query = request.GET.get('q', '')[:100].strip().casefold()
    profiles = system_dataset('aberration_profiles').get('variants') or []
    enemies = list(release_catalog('aberrations'))
    if world:
        enemies = [row for row in enemies if row.get('world') == world]
    if dlc:
        enemies = [row for row in enemies if row.get('dlc') == dlc]
    if query:
        enemies = [row for row in enemies if query in (
            f"{row.get('name', '')} {row.get('enemy_base', '')} "
            f"{row.get('world', '')}"
        ).casefold()]
    return JsonResponse({
        'build_id': BUILD_ID,
        'difficulty': difficulty,
        'aberrations': [{
            'id': row['id'], 'source_id': row['source_id'],
            'name': row['name'], 'description': row.get('description'),
            'enemy_base': row.get('enemy_base'), 'world': row.get('world'),
            'dlc': row.get('dlc'), 'dlc_label': row.get('dlc_label'),
            'image_path': row.get('image_path'),
            'stats': row.get('stats'), 'base_defenses': row.get('base_defenses'),
            'drop_note': row.get('drop_note'), 'detail_url': row.get('detail_url'),
            'affixes': affix_options('aberration', difficulty, include_complex=True),
        } for row in enemies],
        'profiles': [
            {**row, 'affixes': affix_options(row.get('id'), difficulty, include_complex=True)}
            for row in profiles
        ],
    })


# ── API: Build save/load ──────────────────────────────────────────────────────

@web_login_required
def api_r2_build_save(request):
    """GET owned builds; POST to save or update a build."""
    if request.method == 'GET':
        with get_db_session() as db:
            rows = db.execute(text("""
                SELECT id, name, share_token, trait_points_json, updated_at
                FROM r2_builds WHERE user_id=:uid
                ORDER BY updated_at DESC LIMIT 100
            """), {'uid': request.web_user.id}).fetchall()
        builds = []
        for row in rows:
            state = _decode_release_build(row[3])
            if not state:
                continue
            primary, secondary, _ = _release_archetype_names(state)
            builds.append({
                'id': row[0], 'name': row[1], 'share_token': row[2],
                'primary_arch': primary, 'secondary_arch': secondary,
                'updated_at': row[4],
            })
        return JsonResponse({'build_id': BUILD_ID, 'builds': builds})
    gate = require_verified(request);
    if gate: return gate
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    uid   = request.web_user.id
    now   = int(time.time())
    name  = sanitize_text(str(data.get('name', 'My Build'))[:200])
    desc  = sanitize_text(str(data.get('description', ''))[:2000])
    is_public = 1 if data.get('is_public') else 0
    playstyle = sanitize_text(str(data.get('playstyle', ''))[:100])
    notes = sanitize_text(str(data.get('notes', ''))[:2000])

    try:
        release_state = validate_build_state(data.get('state'))
    except PublicInputError as exc:
        return JsonResponse({"error": exc.public_message}, status=400)
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid build request."}, status=400)
    trait_json = json.dumps(release_state, separators=(',', ':'))

    build_id    = safe_int(data.get('build_id'), None)
    share_token = data.get('share_token', '')[:32]

    with get_db_session() as db:
        existing = None
        if build_id:
            existing = db.execute(text(
                'SELECT id FROM r2_builds WHERE id=:id AND user_id=:uid'
            ), {'id': build_id, 'uid': uid}).scalar()

        if existing:
            db.execute(text("""
                UPDATE r2_builds SET name=:name, description=:desc, is_public=:pub,
                    primary_archetype_id=:pa, secondary_archetype_id=:sa,
                    primary_skill_id=:ps, secondary_skill_id=:ss,
                    amulet_id=:am, trait_points_json=:tp, playstyle=:pl,
                    notes=:notes, updated_at=:now
                WHERE id=:id AND user_id=:uid
            """), {
                'name': name, 'desc': desc, 'pub': is_public,
                'pa': None, 'sa': None, 'ps': None, 'ss': None,
                'am': None, 'tp': trait_json, 'pl': playstyle,
                'notes': notes, 'now': now, 'id': existing, 'uid': uid,
            })
            bid = existing
        else:
            token = secrets.token_urlsafe(16)
            db.execute(text("""
                INSERT INTO r2_builds
                    (user_id, name, description, share_token, is_public,
                     primary_archetype_id, secondary_archetype_id,
                     primary_skill_id, secondary_skill_id,
                     amulet_id, trait_points_json, playstyle, notes,
                     created_at, updated_at)
                VALUES (:uid, :name, :desc, :tok, :pub,
                        :pa, :sa, :ps, :ss, :am, :tp, :pl, :notes, :now, :now)
            """), {
                'uid': uid, 'name': name, 'desc': desc, 'tok': token,
                'pub': is_public, 'pa': None, 'sa': None,
                'ps': None, 'ss': None,
                'am': None, 'tp': trait_json, 'pl': playstyle,
                'notes': notes, 'now': now,
            })
            bid = db.execute(text('SELECT LAST_INSERT_ID()')).scalar()
            share_token = token
            award_xp(uid, 'sl_build_create', ref_id=bid)

        # Build 16320528 uses canonical r2:* ids stored in the versioned JSON
        # envelope above.  Clear legacy numeric joins instead of mixing it with
        # the previous unversioned reference tables.
        db.execute(text('DELETE FROM r2_build_weapons WHERE build_id=:bid'), {'bid': bid})
        db.execute(text('DELETE FROM r2_build_rings WHERE build_id=:bid'), {'bid': bid})
        db.execute(text('DELETE FROM r2_build_armor WHERE build_id=:bid'), {'bid': bid})

        db.commit()

    return JsonResponse({'ok': True, 'build_id': bid, 'share_token': share_token})


@web_login_required
@require_http_methods(['DELETE', 'POST'])
def api_r2_build_delete(request, build_id):
    uid = request.web_user.id
    with get_db_session() as db:
        existing = db.execute(text(
            'SELECT id FROM r2_builds WHERE id=:id AND user_id=:uid'
        ), {'id': build_id, 'uid': uid}).scalar()
        if not existing:
            return JsonResponse({'error': 'Not found'}, status=404)
        db.execute(text('DELETE FROM r2_build_weapons WHERE build_id=:bid'), {'bid': build_id})
        db.execute(text('DELETE FROM r2_build_rings WHERE build_id=:bid'), {'bid': build_id})
        db.execute(text('DELETE FROM r2_build_armor WHERE build_id=:bid'), {'bid': build_id})
        db.execute(text('DELETE FROM r2_builds WHERE id=:id AND user_id=:uid'), {'id': build_id, 'uid': uid})
        db.commit()
    return JsonResponse({'ok': True})


@add_web_user_context
def api_r2_build_detail(request, share_token):
    with get_db_session() as db:
        row = db.execute(text("""
            SELECT b.id, b.name, b.description, b.is_public, b.share_token,
                   b.primary_archetype_id, b.secondary_archetype_id,
                   b.primary_skill_id, b.secondary_skill_id,
                   b.amulet_id, b.trait_points_json, b.playstyle, b.notes,
                   b.user_id, b.created_at, b.updated_at,
                   u.username
            FROM r2_builds b
            JOIN web_users u ON b.user_id = u.id
            WHERE b.share_token = :tok
        """), {'tok': share_token}).fetchone()

        if not row:
            return JsonResponse({'error': 'Not found'}, status=404)

        uid = request.web_user.id if request.web_user else None
        is_owner = uid and row[13] == uid
        if not row[3] and not is_owner:
            return JsonResponse({'error': 'Not found'}, status=404)

        bid = row[0]
        weapons = db.execute(text(
            'SELECT slot, weapon_id, mod_id, mutator_id FROM r2_build_weapons WHERE build_id=:bid'
        ), {'bid': bid}).fetchall()
        rings = db.execute(text(
            'SELECT slot, ring_id FROM r2_build_rings WHERE build_id=:bid ORDER BY slot'
        ), {'bid': bid}).fetchall()
        armor = db.execute(text(
            'SELECT slot, armor_id FROM r2_build_armor WHERE build_id=:bid'
        ), {'bid': bid}).fetchall()

    release_state = _decode_release_build(row[10])
    return JsonResponse({
        'ok': True,
        'build': {
            'id': row[0], 'name': row[1], 'description': row[2],
            'is_public': row[3], 'share_token': row[4],
            'primary_archetype_id': row[5], 'secondary_archetype_id': row[6],
            'primary_skill_id': row[7], 'secondary_skill_id': row[8],
            'amulet_id': row[9],
            'state': release_state,
            'game_build_id': BUILD_ID if release_state else None,
            'trait_points': {} if release_state else (json.loads(row[10]) if row[10] else {}),
            'playstyle': row[11], 'notes': row[12],
            'user_id': row[13], 'username': row[16],
            'weapons': [{'slot': w[0], 'weapon_id': w[1], 'mod_id': w[2], 'mutator_id': w[3]} for w in weapons],
            'rings': [{'slot': r[0], 'ring_id': r[1]} for r in rings],
            'armor': [{'slot': a[0], 'armor_id': a[1]} for a in armor],
        },
        'is_owner': is_owner,
    })


# ── API: Run create ───────────────────────────────────────────────────────────

@web_login_required
@ratelimit(key='user', rate='20/h', method='POST', block=True)
def api_r2_run_create(request):
    gate = require_verified(request);
    if gate: return gate
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    uid         = request.web_user.id
    now         = int(time.time())
    name        = sanitize_text(str(data.get('name', 'My Run'))[:200])
    run_type    = str(data.get('run_type', 'campaign'))[:16]
    is_hardcore = 1 if data.get('is_hardcore') else 0
    is_public   = 1 if data.get('is_public') else 0
    build_id    = safe_int(data.get('build_id'), None)
    zones       = data.get('zones', [])
    import_token= str(data.get('import_from', ''))[:32]

    if run_type not in ('campaign', 'adventure'):
        run_type = 'campaign'
    if not isinstance(zones, list):
        zones = []
    zones = [str(z)[:64] for z in zones[:6] if z]

    token = secrets.token_urlsafe(16)

    with get_db_session() as db:
        # Validate build ownership if provided
        if build_id:
            b = db.execute(text(
                'SELECT id FROM r2_builds WHERE id=:id AND user_id=:uid'
            ), {'id': build_id, 'uid': uid}).scalar()
            if not b:
                build_id = None

        db.execute(text("""
            INSERT INTO r2_runs
                (user_id, build_id, token, name, run_type, is_hardcore, is_public,
                 death_count, session_death_count, session_death_baseline,
                 bosses_killed, items_found, is_active, created_at)
            VALUES (:uid, :bid, :tok, :name, :rtype, :hc, :pub,
                    0, 0, 0, 0, 0, 1, :now)
        """), {
            'uid': uid, 'bid': build_id, 'tok': token, 'name': name,
            'rtype': run_type, 'hc': is_hardcore, 'pub': is_public, 'now': now,
        })
        run_id = db.execute(text('SELECT LAST_INSERT_ID()')).scalar()

        # Insert zones
        for world in zones:
            db.execute(text(
                'INSERT INTO r2_run_zones (run_id, world) VALUES (:rid, :w)'
            ), {'rid': run_id, 'w': world})

        # Import manifest from previous run if requested
        if import_token:
            prev_run = db.execute(text(
                'SELECT id FROM r2_runs WHERE token=:tok AND user_id=:uid AND is_active=0'
            ), {'tok': import_token, 'uid': uid}).fetchone()

            if prev_run:
                prev_id = prev_run[0]
                # Import found items from manifest
                manifest_rows = db.execute(text(
                    'SELECT item_type, item_id FROM r2_manifest WHERE user_id=:uid'
                ), {'uid': uid}).fetchall()

                for item_type, item_id in manifest_rows:
                    db.execute(text("""
                        INSERT IGNORE INTO r2_run_items
                            (run_id, item_type, item_id, found, found_at)
                        VALUES (:rid, :itype, :iid, 1, :now)
                    """), {'rid': run_id, 'itype': item_type, 'iid': item_id, 'now': now})

                # Import killed bosses from manifest
                manifest_bosses = db.execute(text(
                    'SELECT boss_id FROM r2_manifest_bosses WHERE user_id=:uid'
                ), {'uid': uid}).fetchall()

                for (boss_id,) in manifest_bosses:
                    db.execute(text("""
                        INSERT IGNORE INTO r2_run_bosses
                            (run_id, boss_id, spawned, killed, killed_at)
                        VALUES (:rid, :bid, 1, 1, :now)
                    """), {'rid': run_id, 'bid': boss_id, 'now': now})

        db.commit()

    return JsonResponse({
        'ok': True,
        'token': token,
        'run_url': f'/soulslike/r2/runs/{token}/',
    })


# ── API: Run actions (boss/item mark, death, end run) ─────────────────────────

def _get_run_owner(db, token, uid):
    """Return run row if uid owns it, else None."""
    return db.execute(text(
        'SELECT id, is_active, death_count, session_death_count, '
        'session_death_baseline, bosses_killed, items_found '
        'FROM r2_runs WHERE token=:tok AND user_id=:uid'
    ), {'tok': token, 'uid': uid}).fetchone()


@web_login_required
def api_r2_boss_mark(request, token):
    """POST - mark a boss as spawned and/or killed."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    uid     = request.web_user.id
    boss_id = safe_int(data.get('boss_id'), None)
    spawned = 1 if data.get('spawned') else 0
    killed  = 1 if data.get('killed') else 0

    if not boss_id:
        return JsonResponse({'error': 'boss_id required'}, status=400)

    now = int(time.time())
    with get_db_session() as db:
        run = _get_run_owner(db, token, uid)
        if not run:
            return JsonResponse({'error': 'Not found'}, status=404)
        if not run[1]:
            return JsonResponse({'error': 'Run not active'}, status=400)

        run_id = run[0]

        # Upsert boss entry
        existing = db.execute(text(
            'SELECT id, killed FROM r2_run_bosses WHERE run_id=:rid AND boss_id=:bid'
        ), {'rid': run_id, 'bid': boss_id}).fetchone()

        was_killed = existing[1] if existing else 0

        if existing:
            db.execute(text("""
                UPDATE r2_run_bosses SET spawned=:s, killed=:k,
                    killed_at=CASE WHEN :k=1 AND killed=0 THEN :now ELSE killed_at END
                WHERE run_id=:rid AND boss_id=:bid
            """), {'s': spawned, 'k': killed, 'now': now, 'rid': run_id, 'bid': boss_id})
        else:
            db.execute(text("""
                INSERT INTO r2_run_bosses (run_id, boss_id, spawned, killed, killed_at)
                VALUES (:rid, :bid, :s, :k, :ktime)
            """), {'rid': run_id, 'bid': boss_id, 's': spawned, 'k': killed,
                   'ktime': now if killed else None})

        # Update boss kill counter
        if killed and not was_killed:
            db.execute(text(
                'UPDATE r2_runs SET bosses_killed=bosses_killed+1 WHERE id=:rid'
            ), {'rid': run_id})
            # Update manifest
            db.execute(text("""
                INSERT INTO r2_manifest_bosses (user_id, boss_id, first_killed_run_id, kill_count)
                VALUES (:uid, :bid, :rid, 1)
                ON DUPLICATE KEY UPDATE kill_count=kill_count+1
            """), {'uid': uid, 'bid': boss_id, 'rid': run_id})
        elif not killed and was_killed:
            db.execute(text(
                'UPDATE r2_runs SET bosses_killed=GREATEST(0,bosses_killed-1) WHERE id=:rid'
            ), {'rid': run_id})

        db.commit()

    return JsonResponse({'ok': True, 'spawned': spawned, 'killed': killed})


@web_login_required
def api_r2_item_mark(request, token):
    """POST - mark an item as found."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    try:
        data = json.loads(request.body)
    except Exception:
        return JsonResponse({'error': 'Invalid JSON'}, status=400)

    uid       = request.web_user.id
    item_type = str(data.get('item_type', ''))[:16]
    item_id   = safe_int(data.get('item_id'), None)
    found     = 1 if data.get('found') else 0

    VALID_TYPES = ('weapon', 'ring', 'amulet', 'armor', 'mod', 'mutator', 'relic')
    if item_type not in VALID_TYPES or not item_id:
        return JsonResponse({'error': 'Invalid item'}, status=400)

    now = int(time.time())
    with get_db_session() as db:
        run = _get_run_owner(db, token, uid)
        if not run:
            return JsonResponse({'error': 'Not found'}, status=404)
        if not run[1]:
            return JsonResponse({'error': 'Run not active'}, status=400)

        run_id = run[0]
        existing = db.execute(text(
            'SELECT id, found FROM r2_run_items WHERE run_id=:rid AND item_type=:t AND item_id=:iid'
        ), {'rid': run_id, 't': item_type, 'iid': item_id}).fetchone()

        was_found = existing[1] if existing else 0

        if existing:
            db.execute(text("""
                UPDATE r2_run_items SET found=:f,
                    found_at=CASE WHEN :f=1 AND found=0 THEN :now ELSE found_at END
                WHERE id=:eid
            """), {'f': found, 'now': now, 'eid': existing[0]})
        else:
            db.execute(text("""
                INSERT INTO r2_run_items (run_id, item_type, item_id, found, found_at)
                VALUES (:rid, :t, :iid, :f, :ft)
            """), {'rid': run_id, 't': item_type, 'iid': item_id,
                   'f': found, 'ft': now if found else None})

        # Update items_found counter
        if found and not was_found:
            db.execute(text(
                'UPDATE r2_runs SET items_found=items_found+1 WHERE id=:rid'
            ), {'rid': run_id})
            # Update manifest
            db.execute(text("""
                INSERT INTO r2_manifest (user_id, item_type, item_id, first_found_run_id, find_count)
                VALUES (:uid, :t, :iid, :rid, 1)
                ON DUPLICATE KEY UPDATE find_count=find_count+1
            """), {'uid': uid, 't': item_type, 'iid': item_id, 'rid': run_id})
        elif not found and was_found:
            db.execute(text(
                'UPDATE r2_runs SET items_found=GREATEST(0,items_found-1) WHERE id=:rid'
            ), {'rid': run_id})

        db.commit()

    return JsonResponse({'ok': True, 'found': found})


@web_login_required
def api_r2_death(request, token):
    """POST - record a death."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    uid = request.web_user.id
    now = int(time.time())

    with get_db_session() as db:
        run = _get_run_owner(db, token, uid)
        if not run:
            return JsonResponse({'error': 'Not found'}, status=404)
        if not run[1]:
            return JsonResponse({'error': 'Run not active'}, status=400)

        run_id = run[0]
        db.execute(text("""
            UPDATE r2_runs
            SET death_count=death_count+1,
                session_death_count=session_death_count+1
            WHERE id=:rid
        """), {'rid': run_id})
        db.commit()

        new_total   = db.execute(text('SELECT death_count FROM r2_runs WHERE id=:rid'), {'rid': run_id}).scalar()
        new_session = db.execute(text('SELECT session_death_count FROM r2_runs WHERE id=:rid'), {'rid': run_id}).scalar()

    return JsonResponse({'ok': True, 'total_deaths': new_total, 'session_deaths': new_session})


@web_login_required
def api_r2_run_end(request, token):
    """POST - end/complete a run, flush to manifest."""
    if request.method != 'POST':
        return JsonResponse({'error': 'POST required'}, status=405)
    uid = request.web_user.id
    now = int(time.time())

    with get_db_session() as db:
        run = _get_run_owner(db, token, uid)
        if not run:
            return JsonResponse({'error': 'Not found'}, status=404)

        run_id = run[0]

        # Mark complete
        db.execute(text("""
            UPDATE r2_runs SET is_active=0, completed_at=:now WHERE id=:rid
        """), {'now': now, 'rid': run_id})

        # Flush all found items to manifest
        found_items = db.execute(text("""
            SELECT item_type, item_id FROM r2_run_items
            WHERE run_id=:rid AND found=1
        """), {'rid': run_id}).fetchall()

        for item_type, item_id in found_items:
            db.execute(text("""
                INSERT INTO r2_manifest (user_id, item_type, item_id, first_found_run_id, find_count)
                VALUES (:uid, :t, :iid, :rid, 1)
                ON DUPLICATE KEY UPDATE find_count=find_count+1
            """), {'uid': uid, 't': item_type, 'iid': item_id, 'rid': run_id})

        # Flush killed bosses to manifest
        killed_bosses = db.execute(text("""
            SELECT boss_id FROM r2_run_bosses WHERE run_id=:rid AND killed=1
        """), {'rid': run_id}).fetchall()

        for (boss_id,) in killed_bosses:
            db.execute(text("""
                INSERT INTO r2_manifest_bosses (user_id, boss_id, first_killed_run_id, kill_count)
                VALUES (:uid, :bid, :rid, 1)
                ON DUPLICATE KEY UPDATE kill_count=kill_count+1
            """), {'uid': uid, 'bid': boss_id, 'rid': run_id})

        db.commit()
        award_xp(uid, 'sl_run_complete', ref_id=run_id)

    return JsonResponse({'ok': True})


@web_login_required
def api_r2_run_status(request, token):
    """GET - current run status (deaths, bosses, items)."""
    uid = request.web_user.id
    with get_db_session() as db:
        run = db.execute(text("""
            SELECT id, is_active, death_count, session_death_count,
                   bosses_killed, items_found, name, run_type, is_hardcore
            FROM r2_runs WHERE token=:tok AND user_id=:uid
        """), {'tok': token, 'uid': uid}).fetchone()
        if not run:
            return JsonResponse({'error': 'Not found'}, status=404)

    return JsonResponse({
        'ok': True,
        'is_active': bool(run[1]),
        'total_deaths': run[2],
        'session_deaths': run[3],
        'bosses_killed': run[4],
        'items_found': run[5],
        'name': run[6],
        'run_type': run[7],
        'is_hardcore': bool(run[8]),
    })


def api_r2_prisms(request):
    data = system_dataset('prism_planner')
    generic_icon = static_icon_url((data.get('progression') or {}).get('icon'))
    prisms = [
        {**row, 'image_path': static_icon_url(row.get('icon')) or generic_icon}
        for row in data.get('unique_prisms') or []
    ]
    return JsonResponse({
        'build_id': BUILD_ID,
        'equipment_model': data.get('equipment_model'),
        'progression': data.get('progression'),
        'feed_experience_curve': data.get('feed_experience_curve'),
        'feed_weight_curve': data.get('feed_weight_curve'),
        'prisms': prisms,
        'segments': data.get('standard_and_fusion_segments') or [],
        'fusions': data.get('fusion_recipes') or [],
        'legendaries': data.get('legendary_segments') or [],
        'implementation_status': data.get('implementation_status') or {},
    })


def api_r2_legendary_bonuses(request):
    data = system_dataset('prism_planner')
    return JsonResponse({
        'build_id': BUILD_ID,
        'legendaries': data.get('legendary_segments') or [],
        'selection_order_status': (data.get('implementation_status') or {}).get(
            'offer_generation_rng_and_native_selection_order'
        ),
    })


def api_r2_systems(request):
    """Version-pinned inputs for campaign, aberration, affix, and Boss Rush tools."""
    affixes = system_dataset('affix_pools')
    affix_copy = {row['internal_name']: row for row in release_catalog('affixes')}
    readable_modifiers = [
        {
            **row,
            'description': (affix_copy.get(str(row.get('id'))) or {}).get(
                'description', row.get('description') or ''
            ),
        }
        for row in affixes.get('modifiers') or []
    ]
    if request.GET.get('include') == 'affix-pools':
        affix_payload = {**affixes, 'modifiers': readable_modifiers}
    else:
        affix_payload = {
            'normalized_entry_count': affixes.get('normalized_entry_count'),
            'modifiers': readable_modifiers,
            'exposure_status': affixes.get('exposure_status'),
            'runtime_gate': affixes.get('runtime_gate'),
        }
    boss_rush = dict(system_dataset('boss_rush'))
    boss_rush_copy = {
        row['internal_name']: row for row in release_catalog('boss_rush')
    }
    boss_rush['upgrades'] = [
        {
            **row,
            'description': (boss_rush_copy.get('upgrade-' + str(row.get('id'))) or {}).get(
                'description', row.get('description') or ''
            ),
            'image_path': static_icon_url(row.get('icon')),
        }
        for row in boss_rush.get('upgrades') or []
    ]
    boss_rush['modes'] = [
        {
            **row,
            'description': (boss_rush_copy.get(str(row.get('id'))) or {}).get(
                'description', row.get('description') or ''
            ),
            'image_path': static_icon_url(row.get('icon')),
        }
        for row in boss_rush.get('modes') or []
    ]
    return JsonResponse({
        'build_id': BUILD_ID,
        'traits': {
            'spendable_point_cap': TRAIT_POINT_CAP,
            'automatic_archetype_points_count_toward_cap': False,
        },
        'readiness': system_dataset('readiness'),
        'difficulty': system_dataset('difficulty_scaling'),
        'world_and_party': system_dataset('world_and_player_scaling'),
        'aberrations': system_dataset('aberration_profiles'),
        'boss_rush': boss_rush,
        'affixes': affix_payload,
    })


def api_r2_builds_browse(request):
    """GET /api/r2/builds/browse/ - public R2 build browsing."""
    q     = request.GET.get('q', '')[:100]
    sort  = request.GET.get('sort', 'recent')[:16]
    limit = safe_int(request.GET.get('limit', 30), 30, 1, 100)
    order = 'b.updated_at DESC' if sort == 'recent' else 'b.created_at DESC'

    with get_db_session() as db:
        params = {'lim': limit}
        where = 'WHERE b.is_public=1 AND u.is_banned=0'
        if q:
            where += ' AND b.name LIKE :q'
            params['q'] = f'%{q}%'
        rows = db.execute(text(f"""
            SELECT b.id, b.name, b.description, b.share_token, b.playstyle,
                   b.created_at, b.updated_at,
                   u.username, u.avatar_url,
                   a1.name as primary_arch, a2.name as secondary_arch,
                   a1.image_path as arch_img, b.trait_points_json
            FROM r2_builds b
            JOIN web_users u ON b.user_id = u.id
            LEFT JOIN r2_archetypes a1 ON b.primary_archetype_id = a1.id
            LEFT JOIN r2_archetypes a2 ON b.secondary_archetype_id = a2.id
            {where}
            ORDER BY {order} LIMIT :lim
        """), params).fetchall()

    builds = []
    for row in rows:
        primary, secondary, image = _release_archetype_names(_decode_release_build(row[12]))
        builds.append({
            'id': row[0], 'name': row[1], 'description': row[2], 'share_token': row[3],
            'playstyle': row[4], 'created_at': row[5], 'updated_at': row[6],
            'username': row[7], 'avatar': row[8],
            'primary_arch': primary or row[9] or '',
            'secondary_arch': secondary or row[10] or '',
            'arch_img': image or row[11],
        })
    return JsonResponse({'build_id': BUILD_ID, 'builds': builds})


@web_login_required
def api_r2_manifest(request):
    """GET - user's full manifest (all items + bosses found across all runs)."""
    uid = request.web_user.id
    with get_db_session() as db:
        items = db.execute(text(
            'SELECT item_type, item_id, find_count FROM r2_manifest WHERE user_id=:uid'
        ), {'uid': uid}).fetchall()
        bosses = db.execute(text(
            'SELECT boss_id, kill_count FROM r2_manifest_bosses WHERE user_id=:uid'
        ), {'uid': uid}).fetchall()

    return JsonResponse({
        'items': [{'type': r[0], 'item_id': r[1], 'count': r[2]} for r in items],
        'bosses': [{'boss_id': r[0], 'count': r[1]} for r in bosses],
    })
