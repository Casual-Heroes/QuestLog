"""Public, version-pinned Crimson Desert catalog pages."""

from django.http import Http404, JsonResponse
from django.core.paginator import Paginator
from django.shortcuts import render
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_GET

from .helpers import add_web_user_context
from .crimson_desert_release import (
    CATEGORY_CLASSES,
    BUILDER_SLOTS,
    builder_search,
    catalog,
    category_counts,
    equipment_by_id,
    equip_types,
    release_status,
)


CRIMSON_DESERT_DATABASE_SECTIONS = (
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
        "description": "Encounter identities, combat profiles, rewards, and matchup planning.",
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
    counts = category_counts()
    catalog_is_ready = category in CATEGORY_CLASSES
    rows = catalog(
        category, query=query, equip_type=equip_type, source=source,
    ) if catalog_is_ready else ()
    page = Paginator(rows, 36).get_page(request.GET.get("page")) if catalog_is_ready else None
    sections = tuple({**row, "count": counts.get(row["key"])} for row in CRIMSON_DESERT_DATABASE_SECTIONS)
    return {
        "web_user": request.web_user,
        "active_page": "soulslike_crimson_desert",
        "database_mode": database,
        "database_category": category,
        "database_section": section_by_key.get(category),
        "database_sections": sections,
        "release": release_status(),
        "category_counts": counts,
        "catalog_is_ready": catalog_is_ready,
        "catalog_page": page,
        "catalog_total": len(rows),
        "catalog_query": query,
        "catalog_equip_type": equip_type,
        "catalog_source": source,
        "catalog_equip_types": equip_types(category) if catalog_is_ready else (),
        "equipment_category": category in {"weapons", "armor", "accessories", "companions", "mounts"},
    }


@ensure_csrf_cookie
@add_web_user_context
def crimson_desert_home(request):
    return render(
        request,
        "questlog_web/soulslike_crimson_desert.html",
        _preview_context(request),
    )


@ensure_csrf_cookie
@add_web_user_context
def crimson_desert_database(request, category="overview"):
    requested = str(request.GET.get("category") or category).strip().casefold()
    return render(
        request,
        "questlog_web/soulslike_crimson_desert.html",
        _preview_context(request, database=True, category=requested),
    )


@ensure_csrf_cookie
@add_web_user_context
def crimson_desert_builder(request):
    return render(request, "questlog_web/crimson_desert_builder.html", {
        "web_user": request.web_user,
        "active_page": "soulslike_builder",
        "builder_game": "crimson_desert",
        "release": release_status(),
        "builder_slots": tuple({
            "key": key, "label": label, "description": description,
        } for key, label, description in BUILDER_SLOTS),
    })


def _builder_item_payload(row):
    return {
        key: row.get(key) for key in (
            "id", "name", "description", "item_class", "equip_type", "tier",
            "slots", "slot_confidence", "slot_is_verified", "stats_by_tier",
            "default_tier_index",
            "passive_skills", "socket_enabled", "socket_count", "stores",
            "recipes", "important", "dyeable", "icon_url",
        )
    }


@require_GET
def crimson_desert_builder_catalog(request):
    item_id = str(request.GET.get("id") or "").strip()
    if item_id:
        if len(item_id) > 20 or not item_id.isdigit():
            return JsonResponse({"error": "Invalid equipment ID."}, status=400)
        row = equipment_by_id().get(item_id)
        if not row:
            return JsonResponse({"error": "Equipment not found."}, status=404)
        return JsonResponse({"item": _builder_item_payload(row), "build": release_status()["build"]})
    slot = str(request.GET.get("slot") or "").strip().casefold()[:40]
    allowed_slots = {key for key, _label, _description in BUILDER_SLOTS}
    if slot not in allowed_slots:
        return JsonResponse({"error": "Choose a supported loadout slot."}, status=400)
    query = str(request.GET.get("q") or "").strip()[:100]
    try:
        limit = int(request.GET.get("limit") or 24)
    except (TypeError, ValueError):
        limit = 24
    rows = builder_search(slot=slot, query=query, limit=limit)
    return JsonResponse({
        "items": [_builder_item_payload(row) for row in rows],
        "build": release_status()["build"],
        "has_more": len(rows) >= max(1, min(limit, 60)),
    })
