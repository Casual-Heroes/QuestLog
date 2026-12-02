from __future__ import annotations

from django.http import Http404, JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET, require_POST
from django_ratelimit.decorators import ratelimit
from sqlalchemy.exc import SQLAlchemyError

from app.public_errors import PublicInputError
from app.questlog_web.helpers import add_web_user_context, web_verified_required
from app.questlog_web.database_navigation import database_category_groups

from .catalog import (
    CATEGORY_META, catalog, category_page, categories, record_detail,
    search, select_equipment_roll, select_weapon_roll,
)
from .builder import builder_catalog
from .builds import BuildLimitReached, BuildNotFound, delete_build, load_builder_context, save_build


def _record_facts(record):
    facts = []
    if record["kind"] == "item":
        if record.get("category"):
            facts.append(f"Type: {record.get('display_type') or record['category']}")
        if record.get("equipment_slot") not in (None, "", "Invalid"):
            facts.append(f"Equipment slot: {record['equipment_slot']}")
        if record.get("ammunition_type") not in (None, "", "Invalid"):
            facts.append(f"Ammunition type: {record['ammunition_type']}")
        if record.get("max_stack_value"):
            facts.append(f"Maximum stack: {record['max_stack_value']}")
        if record.get("blueprint"):
            facts.append(f"Blueprint size: {record['blueprint']['size']}")
    elif record["kind"] == "recipe":
        facts.extend((
            f"Craft at: {record.get('workshop_label') or 'Hand crafting'}",
            f"Inputs: {len(record.get('ingredients') or [])}",
            f"Outputs: {len(record.get('outputs') or [])}",
        ))
        if record.get("server_progress_level_value"):
            facts.append(f"World progression: {record['server_progress_level_value']}")
        if record.get("requires_sheltered_value"):
            facts.append("Placement: Must be sheltered")
    elif record["kind"] == "enemy":
        if record.get("is_boss"):
            facts.append("Encounter: Boss")
        combat = record.get("combat") or {}
        if combat.get("level_display"):
            facts.append(f"Levels: {combat['level_display']}")
        if combat.get("health_display"):
            facts.append(f"Health: {combat['health_display']}")
        if combat.get("server_damage_display"):
            facts.append(f"ShroudQuest damage: {combat['server_damage_display']}")
    elif record["kind"] == "location":
        facts.append(f"Location type: {record.get('location_type') or 'Location'}")
    elif record["kind"] == "skill":
        facts.append(f"Type: {record.get('display_type') or 'Skill'}")
        if record.get("tree_label"):
            facts.append(f"Path: {record['tree_label']}")
        if record.get("cost_values"):
            facts.append(f"Skill-point cost: {record['cost_display']}")
        if record.get("max_level_values"):
            facts.append(f"Maximum ranks: {record['rank_display']}")
    elif record["kind"] == "npc":
        facts.append(f"Role: {record['role']}")
        facts.append(f"Type: {record['category']}")
        facts.append(f"Found at: {record['location']}")
        if record.get("assistant_for"):
            facts.append(f"Duplicates: {record['assistant_for']}'s workshop")
        if record.get("quests"):
            facts.append(f"Related quests: {len(record['quests'])}")
    elif record["kind"] == "quest":
        facts.append(f"Quest type: {record['category']}")
        facts.append(f"Given by: {record['source_label']}")
        facts.append(f"Objectives: {len(record['objectives'])}")
        if record.get("level_value"):
            facts.append(f"Recommended level: {record['level_value']}")
        if record.get("reward_items"):
            facts.append(f"Item rewards: {len(record['reward_items'])}")
        if record.get("recipe_unlocks"):
            facts.append(f"Recipe unlocks: {len(record['recipe_unlocks'])}")
    return facts[:6]


def _context(request, **values):
    ens_categories = categories()
    database_category = values.get("selected_category") or "overview"
    database_categories = [
        {
            "key": "realm", "label": "Realm",
            "href": reverse("survival_enshrouded"),
        },
        {
            "key": "overview", "label": "Overview",
            "href": reverse("enshrouded_wiki_home"),
        },
        {
            "key": "world", "label": "World",
            "href": reverse("enshrouded_world_map"),
        },
        {
            "key": "builder", "label": "Builder",
            "href": reverse("enshrouded_builder"),
        },
        {
            "key": "search", "label": "Search",
            "href": reverse("enshrouded_wiki_search"),
        },
    ]
    database_categories.extend({
        "key": category["key"],
        "label": category["label"],
        "href": reverse(
            "enshrouded_catalog_index",
            kwargs={"category": category["key"]},
        ),
    } for category in ens_categories if category["key"] != "items")
    return {
        "web_user": request.web_user,
        "active_page": "survival_hub",
        "ens_categories": ens_categories,
        "database_categories": database_categories,
        "database_category_groups": database_category_groups(
            database_categories, database_category
        ),
        "database_category": database_category,
        "database_navigation_theme": "enshrouded",
        "wiki_search_game": "enshrouded",
        "wiki_search_game_label": "Enshrouded",
        **values,
    }


@require_GET
@ensure_csrf_cookie
@add_web_user_context
def wiki_home(request):
    return render(request, "enshrouded/wiki_home.html", _context(request))


@require_GET
@ensure_csrf_cookie
@add_web_user_context
def build_planner(request):
    try:
        build_id = max(0, int(request.GET.get("build") or 0))
    except (TypeError, ValueError):
        build_id = 0
    share_token = str(request.GET.get("view") or "")[:64]
    try:
        saved_builds, initial_build = load_builder_context(
            user_id=getattr(request.web_user, "id", None),
            build_id=build_id,
            share_token=share_token,
        )
    except (SQLAlchemyError, ValueError, TypeError):
        saved_builds, initial_build = [], None
    from app.questlog_web.views_soulslike import builder_journey_context

    return render(request, "enshrouded/builder.html", _context(
        request,
        selected_category="builder",
        builder_catalog=builder_catalog(),
        saved_builds=saved_builds,
        initial_build=initial_build,
        **builder_journey_context(request, "enshrouded"),
    ))


@web_verified_required
@ratelimit(key="user_or_ip", rate="30/m", block=True)
@require_POST
def api_build_save(request):
    import json

    if len(request.body) > 128 * 1024:
        return JsonResponse({"error": "Build request is too large."}, status=413)
    try:
        data = json.loads(request.body.decode("utf-8"))
        result = save_build(user_id=request.web_user.id, data=data)
    except PublicInputError as exc:
        return JsonResponse({"error": exc.public_message}, status=400)
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid build request."}, status=400)
    except BuildNotFound as exc:
        return JsonResponse({"error": exc.public_message}, status=404)
    except LookupError:
        return JsonResponse({"error": "Invalid build request."}, status=404)
    except BuildLimitReached as exc:
        return JsonResponse({"error": exc.public_message}, status=409)
    except OverflowError:
        return JsonResponse({"error": "Invalid build request."}, status=409)
    result.update({
        "ok": True,
        "url": f"{reverse('enshrouded_builder')}?build={result['build_id']}",
        "share_url": (
            f"{reverse('enshrouded_builder')}?view={result['share_token']}"
            if result["is_public"] else ""
        ),
    })
    return JsonResponse(result)


@web_verified_required
@ratelimit(key="user_or_ip", rate="30/m", block=True)
@require_POST
def api_build_delete(request, build_id):
    try:
        delete_build(user_id=request.web_user.id, build_id=build_id)
    except BuildNotFound as exc:
        return JsonResponse({"error": exc.public_message}, status=404)
    except LookupError:
        return JsonResponse({"error": "Invalid build request."}, status=404)
    return JsonResponse({"ok": True})


@require_GET
@ensure_csrf_cookie
@add_web_user_context
def wiki_search(request):
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    rows = search(query, limit=50) if len(query) >= 2 else []
    return render(request, "enshrouded/search_results.html", _context(
        request, selected_category="search", search_query=query,
        search_results=rows,
    ))


@require_GET
@ensure_csrf_cookie
@add_web_user_context
def catalog_index(request, category):
    if category not in CATEGORY_META:
        raise Http404("Enshrouded category not found")
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    try:
        page = int(request.GET.get("page") or 1)
    except ValueError:
        page = 1
    record_type = str(request.GET.get("type") or "")[:64]
    rarity = str(request.GET.get("rarity") or "")[:32]
    sort = str(request.GET.get("sort") or "name")[:16]
    if sort not in {"name", "level", "level-desc"}:
        sort = "name"
    result = category_page(
        category, query=query, page=page, record_type=record_type,
        rarity=rarity, sort=sort,
    )
    return render(request, "enshrouded/catalog_index.html", _context(
        request,
        selected_category=category,
        category_meta={"key": category, "label": CATEGORY_META[category][0],
                       "icon": CATEGORY_META[category][1],
                       "description": CATEGORY_META[category][2]},
        catalog_page=result,
        search_query=query,
        selected_type=record_type,
        selected_rarity=rarity,
        selected_sort=sort,
    ))


@require_GET
@ensure_csrf_cookie
@add_web_user_context
def catalog_detail(request, category, route_key):
    if category not in CATEGORY_META:
        raise Http404("Enshrouded category not found")
    record = record_detail(category, route_key)
    if not record:
        raise Http404("Enshrouded record not found")
    canonical_category = record.get("canonical_category", category)
    if record.get("weapon_profile"):
        # The catalog is process-cached; keep request-specific selections out
        # of the shared record so concurrent visitors cannot affect each other.
        record = dict(record)
        record["weapon_selection"] = select_weapon_roll(
            record,
            level=request.GET.get("level"),
            rarity=str(request.GET.get("rarity") or "")[:32],
            upgrade=request.GET.get("upgrade"),
        )
    elif record.get("equipment_profile"):
        record = dict(record)
        record["equipment_selection"] = select_equipment_roll(
            record,
            level=request.GET.get("level"),
            rarity=str(request.GET.get("rarity") or "")[:32],
            upgrade=request.GET.get("upgrade"),
        )
    if record["route_key"] != route_key or canonical_category != category:
        return redirect(
            "enshrouded_catalog_detail", category=canonical_category,
            route_key=record["route_key"], permanent=True,
        )
    return render(request, "enshrouded/catalog_detail.html", _context(
        request,
        selected_category=category,
        category_meta={"key": category, "label": CATEGORY_META[category][0]},
        record=record,
    ))


@require_GET
@ensure_csrf_cookie
@add_web_user_context
def world_map(request):
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    selected_type = str(request.GET.get("type") or "")[:64]
    dungeon_ids = {
        entry["stable_id"] for entry in catalog()["by_category"]["dungeons"]
    }
    locations = []
    for row in catalog()["locations"]:
        if query and query.casefold() not in row["label"].casefold():
            continue
        if selected_type and row.get("location_type") != selected_type:
            continue
        category_key = "dungeons" if row["stable_id"] in dungeon_ids else "locations"
        locations.append({**row, "category_key": category_key})
    location_types = sorted({
        row.get("location_type") for row in catalog()["locations"]
        if row.get("location_type")
    })
    return render(request, "enshrouded/world_map.html", _context(
        request, selected_category="world", locations=locations,
        search_query=query,
        selected_type=selected_type, location_types=location_types,
    ))


@require_GET
@ratelimit(key="ip", rate="120/m", block=True)
def api_search(request):
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    category = str(request.GET.get("category") or "")[:32]
    if len(query) < 2:
        return JsonResponse({"error": "Enter at least two characters."}, status=400)
    if category and category not in CATEGORY_META:
        return JsonResponse({"query": query, "results": []})
    rows = search(query, category=category, limit=20)
    payload = []
    for row in rows:
        category_key = row["category_key"]
        payload.append({
            "name": row["label"],
            "category": category_key,
            "kind": row["kind"],
            "level": row.get("level") or row.get("level_value") or None,
            "rarity": row.get("rarity") or "",
            "facts": _record_facts(row),
            "detail_url": request.build_absolute_uri(reverse(
                "enshrouded_catalog_detail",
                kwargs={"category": category_key, "route_key": row["route_key"]},
            )),
        })
    response = JsonResponse({"query": query, "results": payload})
    response["Cache-Control"] = "public, max-age=60"
    response["X-Content-Type-Options"] = "nosniff"
    return response


@require_GET
@ratelimit(key="ip", rate="120/m", block=True)
def api_record(request, category, route_key):
    record = record_detail(category, route_key)
    if not record:
        return JsonResponse({"error": "Record not found."}, status=404)
    payload = {
        "name": record["label"],
        "kind": record["kind"], "category": category,
        "level": record.get("level") or record.get("level_value") or None,
        "rarity": record.get("rarity") or "",
        "game_category": record.get("category") or "",
        "description": record.get("description") or "",
        "facts": _record_facts(record),
        "detail_url": request.build_absolute_uri(reverse(
            "enshrouded_catalog_detail",
            kwargs={"category": category, "route_key": route_key},
        )),
    }
    return JsonResponse(payload)
