"""Public Crimson Desert catalog, saved builds, and journey entry points."""

import json
import secrets
import time
import re
from urllib.parse import urlencode

from django.http import Http404, JsonResponse
from django.core.paginator import Paginator
from django.shortcuts import render, redirect
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_http_methods
from django.views.decorators.cache import never_cache
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.public_errors import PublicInputError
from app.db import get_db_session
from .player_entities import ENTITY_DOMAINS, entity_rows, entity_detail, projection
from .quests import status as quest_status
from . import skills as player_skills

from app.questlog_web.database_navigation import database_category_groups
from app.questlog_web.helpers import add_web_user_context, web_verified_required
from app.questlog_web.soulslike_run_snapshots import advance_active_run_build_segments
from .builds import (
    BUILD_TABLE,
    VERSION_TABLE,
    canonical_snapshot,
    normalize_snapshot,
    present_snapshot,
    record_version,
    snapshot_from_row,
)
from .release import (
    CATEGORY_CLASSES,
    BUILDER_SLOTS,
    RARITY_LABELS,
    builder_search,
    catalog,
    category_counts,
    equipment_by_id,
    equipment_detail,
    equip_types,
    release_status,
)


CRIMSON_DESERT_DATABASE_SECTIONS = (
    *({'key':key,'label':'NPCs' if key=='npcs' else key.title(),'icon':'fa-book',
       'description':'Browse named entries, descriptions and linked progression records.'}
      for key in ('quests','missions','npcs','knowledge','stages')),
    {'key':'activities','label':'Activities & challenges','icon':'fa-compass',
     'description':'Reviewed exploration and activity collections, separate from quest lines.'},
    {'key':'equipment','label':'Packs, tools & special gear','icon':'fa-toolbox',
     'description':'Utility packs, tools and special equipment.'},
    {
        "key": "weapons", "label": "Weapons", "icon": "fa-khanda",
        "description": "Weapon families, combat properties, upgrades, and build interactions.",
    },
    {
        "key": "armor", "label": "Armor", "icon": "fa-shirt",
        "description": "Equipment slots, defensive values, weight, and passive effects.",
    },
    {
        "key": "accessories", "label": "Accessories", "icon": "fa-gem",
        "description": "Rings, necklaces, earrings, and their extracted equipment values.",
    },
    {
        "key": "skills", "label": "Skills", "icon": "fa-burst",
        "description": "Combat abilities, requirements, costs, and upgrade relationships.",
    },
    {
        "key": "companions", "label": "Companions", "icon": "fa-user-group",
        "description": "Companion records, roles, abilities, and progression links.",
    },
    {
        "key": "mounts", "label": "Mounts", "icon": "fa-horse",
        "description": "Mount records, traversal properties, equipment, and progression.",
    },
    {
        "key": "bosses", "label": "Bosses", "icon": "fa-skull",
        "description": "Authored boss encounter missions and their linked progression. No inferred combat statistics.",
    },
    {
        "key": "world", "label": "World", "icon": "fa-map",
        "description": "Regions, activities, encounters, vendors, and connected discoveries.",
    },
    {
        "key": "items", "label": "Items", "icon": "fa-box-open",
        "description": "Consumables, materials, tools, prices, stack sizes, and item descriptions.",
    },
)


def _preview_context(request, *, database=False, category="overview"):
    section_by_key = {row["key"]: row for row in CRIMSON_DESERT_DATABASE_SECTIONS}
    if category != "overview" and category not in section_by_key:
        raise Http404("This Crimson Desert database section does not exist")
    query = str(request.GET.get("q") or "").strip()[:100]
    equip_type = str(request.GET.get("type") or "").strip()[:80]
    source = str(request.GET.get("source") or "").strip().casefold()[:20]
    rarity = str(
        request.GET.get("set_rarity")
        if request.GET.get("set_rarity") is not None
        else request.GET.get("rarity") or ""
    ).strip()
    if rarity not in {"", "0", "1", "2", "3", "4", "5"}:
        rarity = ""
    counts = category_counts()
    counts.update(projection()['counts'])
    counts.update(quest_status()['counts'])
    counts['skills'] = player_skills.status()['family_pages']
    character = str(request.GET.get('character') or '').strip()[:40]
    package=str(request.GET.get('package') or 'base')
    if package not in ('base','dlc/dlc_01','all'):package='base'
    if category=='skills':
        package='all'
        character=player_skills.normalize_character(character)
    catalog_is_ready = category in CATEGORY_CLASSES or category in ENTITY_DOMAINS
    rows = catalog(
        category, query=query, equip_type=equip_type, source=source,
        tier=rarity,package=package,
    ) if category in CATEGORY_CLASSES else entity_rows(category, query=query, package=package, character=character)
    page = Paginator(rows, 36).get_page(request.GET.get("page")) if catalog_is_ready else None
    sections = tuple({**row, "count": counts.get(row["key"])} for row in CRIMSON_DESERT_DATABASE_SECTIONS)
    database_categories = (
        {
            "key": "overview",
            "label": "Overview",
            "href": reverse("questlog_web_database_crimson_desert"),
        },
        *(
            {
                "key": row["key"],
                "label": row["label"],
                "href": reverse(
                    "questlog_web_database_crimson_desert_category",
                    args=(row["key"],),
                ),
            }
            for row in sections
        ),
    )
    return {
        "web_user": request.web_user,
        "active_page": "soulslike_crimson_desert",
        "database_mode": database,
        "database_category": category,
        "database_section": section_by_key.get(category),
        "database_sections": sections,
        "database_categories": database_categories,
        "database_category_groups": database_category_groups(
            database_categories, category
        ),
        "database_navigation_theme": "crimson_desert",
        "release": release_status(),
        "category_counts": counts,
        "catalog_is_ready": catalog_is_ready,
        "catalog_page": page,
        "catalog_total": len(rows),
        "catalog_query": query,
        "catalog_package":package,
        "catalog_filter_query":urlencode({'q':query,'character':character} if category=='skills' else {'q':query,'type':equip_type,'source':source,'package':package,'character':character}),
        "catalog_equip_type": equip_type,
        "catalog_source": source,
        "catalog_rarity": rarity,
        "catalog_rarity_options": (
            {"value": "", "label": "All", "active": rarity == ""},
            *(
                {
                    "value": str(value),
                    "label": label,
                    "active": rarity == str(value),
                }
                for value, label in RARITY_LABELS.items()
            ),
        ),
        "catalog_equip_types": equip_types(category) if category in CATEGORY_CLASSES else (),
        "entity_category": category in ENTITY_DOMAINS,
        "quest_category": category in ('quests', 'activities'),
        "skill_category": category == 'skills',
        "skill_characters": player_skills.CHARACTERS,
        "catalog_character": character,
        "equipment_category": category in {"weapons", "armor", "accessories", "companions", "mounts", "equipment"},
    }


@ensure_csrf_cookie
@add_web_user_context
@never_cache
def crimson_desert_home(request):
    from app.questlog_web.game_hub_sections import hub_journey

    return render(
        request,
        "questlog_web/soulslike_crimson_desert.html",
        {
            **_preview_context(request),
            "hub_journey": hub_journey(
                getattr(request.web_user, "id", None), "Crimson Desert",
            ),
        },
    )


@ensure_csrf_cookie
@add_web_user_context
@never_cache
def crimson_desert_database(request, category="overview"):
    requested = str(request.GET.get("category") or category).strip().casefold()
    return render(
        request,
        "questlog_web/soulslike_crimson_desert.html",
        _preview_context(request, database=True, category=requested),
    )


@ensure_csrf_cookie
@add_web_user_context
@never_cache
def crimson_desert_item_detail(request, category, item_id):
    category = str(category or "").strip().casefold()
    item_id = str(item_id or "").strip()
    if category not in {*CATEGORY_CLASSES, *ENTITY_DOMAINS} or not item_id or len(item_id) > (110 if category == 'skills' else 32):
        raise Http404("Crimson Desert item not found")
    item = entity_detail(category, item_id) if category in ENTITY_DOMAINS else equipment_detail(item_id) if category!='items' else next(
        (row for row in catalog(category,package='all') if str(row.get("id")) == item_id),
        None,
    )
    if not item:
        raise Http404("Crimson Desert item not found")
    if category == 'skills':
        item = player_skills.skill(item_id, character=request.GET.get('character'))
        if item is None:
            raise Http404('Crimson Desert skill not found')
        character = item['selected_character'] or ''
        old_family = item_id if item_id.startswith('skill-family:') else 'skill-family:'+item_id
        if old_family in player_skills.page_aliases():
            url = reverse('questlog_web_database_crimson_desert_item', args=('skills',item['id']))
            if character:url += '?'+urlencode({'character':character})
            return redirect(url, permanent=True)
    if category in CATEGORY_CLASSES and category!='items' and item['item_class'] not in CATEGORY_CLASSES[category]:
        raise Http404('Crimson Desert item not found')
    section = next(
        row for row in CRIMSON_DESERT_DATABASE_SECTIONS
        if row["key"] == category
    )
    template = "questlog_web/crimson_desert_quest_detail.html" if category in ('quests', 'activities') else "questlog_web/crimson_desert_item_detail.html"
    if category == 'skills':
        template = 'questlog_web/crimson_desert_skill_detail.html'
    return render(request, template, {
        "web_user": request.web_user,
        "active_page": "soulslike_crimson_desert",
        "database_category": category,
        "database_section": section,
        "item": item,
        "release": release_status(),
        "skill_characters": player_skills.CHARACTERS if category == 'skills' else (),
        "skill_filter_query": urlencode({'character': character}) if category == 'skills' and character else '',
    })


@ensure_csrf_cookie
@add_web_user_context
@never_cache
def crimson_desert_builder(request):
    from app.questlog_web.views_soulslike import builder_journey_context
    group_labels = {
        "player": ("Your gear", "Weapons, armor, accessories, packs, and tools."),
        "mount": ("Mount", "Build the equipment carried by your mount."),
        "companion": ("Companion", "Plan companion armor and accessories."),
        "robot": ("Robot", "Configure robot weapons, armor, packs, and tools."),
        "special": ("Vehicles and dragons", "Special equipment with verified slots."),
    }
    slots = tuple({
        "group": group, "key": key, "label": label, "description": description,
    } for group, key, label, description in BUILDER_SLOTS)
    slot_groups = []
    for group, (label, description) in group_labels.items():
        slot_groups.append({
            "key": group,
            "label": label,
            "description": description,
            "slots": tuple(slot for slot in slots if slot["group"] == group),
        })
    build_id = 0
    initial_snapshot = {}
    saved_builds = []
    if request.web_user:
        try:
            build_id = max(0, int(request.GET.get("build") or 0))
        except (TypeError, ValueError):
            build_id = 0
        try:
            with get_db_session() as db:
                if build_id:
                    row = db.execute(text(f"""
                        SELECT * FROM {BUILD_TABLE}
                        WHERE id=:build_id AND user_id=:user_id LIMIT 1
                    """), {
                        "build_id": build_id,
                        "user_id": request.web_user.id,
                    }).mappings().first()
                    if not row:
                        raise Http404("Crimson Desert build not found")
                    initial_snapshot = snapshot_from_row(row)
                saved_builds = [dict(row) for row in db.execute(text(f"""
                    SELECT id, name, is_public, updated_at
                    FROM {BUILD_TABLE}
                    WHERE user_id=:user_id ORDER BY updated_at DESC LIMIT 50
                """), {"user_id": request.web_user.id}).mappings().all()]
        except Http404:
            raise
        except SQLAlchemyError:
            # The management command is the deployment boundary. Keep the
            # public planner usable if a worker starts before schema rollout.
            build_id = 0
            initial_snapshot = {}
            saved_builds = []
    return render(request, "questlog_web/crimson_desert_builder.html", {
        "web_user": request.web_user,
        "active_page": "soulslike_builder",
        "builder_game": "crimson_desert",
        "release": release_status(),
        "builder_slots": slots,
        "builder_slot_groups": tuple(slot_groups),
        "build_id": build_id,
        "initial_snapshot": initial_snapshot,
        "saved_builds": saved_builds,
        **builder_journey_context(request, "crimson_desert"),
    })


@web_verified_required
@require_http_methods(["POST"])
def crimson_desert_build_save(request):
    try:
        data = json.loads(request.body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return JsonResponse({"error": "Invalid build request."}, status=400)
    try:
        snapshot = normalize_snapshot(data)
        build_id = max(0, int(data.get("build_id") or 0))
    except PublicInputError as exc:
        return JsonResponse({"error": exc.public_message}, status=400)
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid build request."}, status=400)
    now = int(time.time())
    try:
        with get_db_session() as db:
            existing = None
            if build_id:
                existing = db.execute(text(f"""
                    SELECT * FROM {BUILD_TABLE}
                    WHERE id=:build_id AND user_id=:user_id FOR UPDATE
                """), {
                    "build_id": build_id,
                    "user_id": request.web_user.id,
                }).mappings().first()
                if not existing:
                    return JsonResponse({"error": "Build not found."}, status=404)
                token = existing["share_token"]
                db.execute(text(f"""
                    UPDATE {BUILD_TABLE}
                    SET name=:name, description=:description,
                        snapshot_json=:snapshot, is_public=:is_public,
                        source_release_id=:release, updated_at=:updated_at
                    WHERE id=:build_id AND user_id=:user_id
                """), {
                    "name": snapshot["name"],
                    "description": snapshot["description"],
                    "snapshot": canonical_snapshot(snapshot),
                    "is_public": 1 if snapshot["is_public"] else 0,
                    "release": release_status()["build"],
                    "updated_at": now,
                    "build_id": build_id,
                    "user_id": request.web_user.id,
                })
                db.execute(text("""
                    UPDATE sl_collection_sessions
                    SET build_name=:name
                    WHERE user_id=:user_id AND game='crimson_desert'
                      AND build_id=:build_id
                """), {
                    "name": snapshot["name"],
                    "user_id": request.web_user.id,
                    "build_id": build_id,
                })
            else:
                count = db.execute(text(f"""
                    SELECT COUNT(*) FROM {BUILD_TABLE} WHERE user_id=:user_id
                """), {"user_id": request.web_user.id}).scalar() or 0
                if int(count) >= 50:
                    return JsonResponse({"error": "You have reached the 50-build limit."}, status=400)
                token = secrets.token_urlsafe(12)
                db.execute(text(f"""
                    INSERT INTO {BUILD_TABLE}
                        (user_id, name, description, snapshot_json, is_public,
                         share_token, source_release_id, created_at, updated_at)
                    VALUES
                        (:user_id, :name, :description, :snapshot, :is_public,
                         :token, :release, :created_at, :updated_at)
                """), {
                    "user_id": request.web_user.id,
                    "name": snapshot["name"],
                    "description": snapshot["description"],
                    "snapshot": canonical_snapshot(snapshot),
                    "is_public": 1 if snapshot["is_public"] else 0,
                    "token": token,
                    "release": release_status()["build"],
                    "created_at": now,
                    "updated_at": now,
                })
                build_id = int(db.execute(text("SELECT LAST_INSERT_ID()" )).scalar())
            version, changed = record_version(
                db, build_id, snapshot, now,
                reason="save" if existing else "created",
            )
            if changed:
                advance_active_run_build_segments(
                    db,
                    user_id=request.web_user.id,
                    game_key="crimson_desert",
                    build_id=build_id,
                    build_version=version,
                    payload_json=canonical_snapshot(snapshot),
                    captured_at=now,
                )
            db.commit()
    except SQLAlchemyError:
        return JsonResponse({"error": "Build storage is temporarily unavailable."}, status=503)
    return JsonResponse({
        "ok": True,
        "build_id": build_id,
        "share_token": token,
        "version": version,
        "changed": changed,
        "edit_url": f"/soulslike/builder/?game=crimson_desert&build={build_id}",
        "detail_url": f"/soulslike/crimson-desert/builds/{token}/",
    })


@web_verified_required
@require_http_methods(["DELETE", "POST"])
def crimson_desert_build_delete(request, build_id):
    try:
        build_id = max(1, int(build_id))
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid build id."}, status=400)
    with get_db_session() as db:
        owned = db.execute(text(f"""
            SELECT id FROM {BUILD_TABLE}
            WHERE id=:build_id AND user_id=:user_id
        """), {"build_id": build_id, "user_id": request.web_user.id}).first()
        if not owned:
            return JsonResponse({"error": "Build not found."}, status=404)
        db.execute(text(f"DELETE FROM {VERSION_TABLE} WHERE build_id=:build_id"), {"build_id": build_id})
        db.execute(text(f"DELETE FROM {BUILD_TABLE} WHERE id=:build_id AND user_id=:user_id"), {
            "build_id": build_id, "user_id": request.web_user.id,
        })
        db.commit()
    return JsonResponse({"ok": True})


@web_verified_required
@add_web_user_context
def crimson_desert_my_builds(request):
    with get_db_session() as db:
        rows = db.execute(text(f"""
            SELECT * FROM {BUILD_TABLE}
            WHERE user_id=:user_id ORDER BY updated_at DESC LIMIT 50
        """), {"user_id": request.web_user.id}).mappings().all()
    builds = [{**dict(row), "loadout": present_snapshot(snapshot_from_row(row))} for row in rows]
    return render(request, "questlog_web/crimson_desert_builds.html", {
        "web_user": request.web_user,
        "active_page": "soulslike_builder",
        "builds": builds,
        "release": release_status(),
    })


@ensure_csrf_cookie
@add_web_user_context
@require_http_methods(["GET"])
def crimson_desert_build_detail(request, share_token):
    share_token = str(share_token or "")[:64]
    with get_db_session() as db:
        build = db.execute(text(f"""
            SELECT * FROM {BUILD_TABLE} WHERE share_token=:token LIMIT 1
        """), {"token": share_token}).mappings().first()
        if not build:
            raise Http404("Crimson Desert build not found")
        is_owner = bool(request.web_user and request.web_user.id == build["user_id"])
        if not build["is_public"] and not is_owner:
            raise Http404("Crimson Desert build not found")
    return render(request, "questlog_web/crimson_desert_build_detail.html", {
        "web_user": request.web_user,
        "active_page": "soulslike_builder",
        "build": build,
        "loadout": present_snapshot(snapshot_from_row(build)),
        "is_owner": is_owner,
        "release": release_status(),
    })


def _builder_item_payload(row):
    return {
        key: row[key] for key in (
            "id", "name", "description", "item_class", "equip_type", "tier",
            "rarity", "prices",
            "slots", "slot_confidence", "slot_is_verified", "stats_by_tier",
            "default_tier_index",
            "default_stats_tier", "variant_ids",
            "passive_skills", "socket_enabled", "socket_count",
            "socket_defaults", "stores", "recipes", "important", "dyeable",
            "icon_url",
            "package", "variant_id", "builder_eligible", "runtime_eligibility_verified",
            "variants", "linked_memories", "acquisition_review", "field_confidence",
            "show_stat_cards", "show_enhancement_section", "show_upgrade_comparison",
            "can_use_in_builder", "show_passive_links", "show_source_evidence", "show_prices",
            "price_label", "acquisition", "quest_memory_titles",
            "acquisition_routes", "initial_crafting_recipes", "acquisition_revision",
        ) if key in row
    }


@require_GET
@never_cache
def crimson_desert_builder_catalog(request):
    item_id = str(request.GET.get("id") or "").strip()
    if item_id:
        if not re.fullmatch(r'(?:dlc_01-)?[0-9]{1,20}',item_id):
            return JsonResponse({"error": "Invalid equipment ID."}, status=400)
        row = equipment_detail(item_id)
        if not row:
            return JsonResponse({"error": "Equipment not found."}, status=404)
        return JsonResponse({"item": _builder_item_payload(row), "build": release_status()["build"]})
    slot = str(request.GET.get("slot") or "").strip().casefold()[:40]
    allowed_slots = {key for _group, key, _label, _description in BUILDER_SLOTS}
    if slot not in allowed_slots:
        return JsonResponse({"error": "Choose a supported loadout slot."}, status=400)
    query = str(request.GET.get("q") or "").strip()[:100]
    tier = str(request.GET.get("tier") or "").strip()
    if tier and tier not in {"0", "1", "2", "3", "4", "5"}:
        return JsonResponse({"error": "Choose a supported rarity."}, status=400)
    try:
        limit = int(request.GET.get("limit") or 24)
    except (TypeError, ValueError):
        limit = 24
    package=str(request.GET.get('package') or 'base')
    if package not in ('base','dlc/dlc_01'):
        return JsonResponse({'error':'Choose an explicit source package.'},status=400)
    rows = builder_search(slot=slot, query=query, tier=tier, limit=limit,package=package)
    return JsonResponse({
        "items": [_builder_item_payload(row) for row in rows],
        "build": release_status()["build"],
        "has_more": len(rows) >= max(1, min(limit, 60)),
    })
