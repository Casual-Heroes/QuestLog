"""Source-backed Items & Goods, NPC, and quest-route pages for ER/ERR."""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
from urllib.parse import urlencode

from django.http import Http404, JsonResponse
from django.shortcuts import render
from django.views.decorators.http import require_GET
from django_ratelimit.decorators import ratelimit

from .er_err_site_release import item_icon_url, map_item_acquisitions
from .helpers import add_web_user_context


_DATA_ROOT = Path(__file__).resolve().parent / "data" / "er_err_catalogs"
_GAME_SLUGS = {"elden-ring": "elden_ring", "elden-ring-reforged": "err"}
_ENTITY_FILES = {"goods": "goods", "npcs": "npcs", "quests": "quests"}
_ENTITY_LABELS = {"goods": "Items & Goods", "npcs": "NPCs", "quests": "Quests"}


@lru_cache(maxsize=6)
def catalog_rows(game, entity_type):
    if game not in _GAME_SLUGS.values() or entity_type not in _ENTITY_FILES:
        return ()
    try:
        rows = json.loads((_DATA_ROOT / f"{game}_{_ENTITY_FILES[entity_type]}.json").read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return ()
    return tuple(row for row in rows if isinstance(row, dict) and row.get("route_key"))


@lru_cache(maxsize=6)
def _route_index(game, entity_type):
    return {row["route_key"]: row for row in catalog_rows(game, entity_type)}


@lru_cache(maxsize=6)
def _name_index(game, entity_type):
    result = {}
    for row in catalog_rows(game, entity_type):
        candidate = row.get("npc_name") if entity_type == "quests" else row.get("name")
        key = " ".join(str(candidate or "").casefold().replace("’", "'").split())
        if key and key not in result:
            result[key] = row
    return result


def catalog_detail_url(game, entity_type, route_key):
    slug = "elden-ring-reforged" if game == "err" else "elden-ring"
    return f"/soulslike/database/{slug}/{entity_type}/{route_key}/"


def catalog_url_for_name(game, entity_type, name):
    needle = " ".join(str(name or "").casefold().replace("’", "'").split())
    if not needle:
        return ""
    row = _name_index(game, entity_type).get(needle)
    return catalog_detail_url(game, entity_type, row["route_key"]) if row else ""


@ratelimit(key="ip", rate="120/m", block=True)
@require_GET
def api_er_err_reference_catalog(request, game, entity_type):
    if game not in _GAME_SLUGS.values() or entity_type not in _ENTITY_FILES:
        raise Http404("Catalog not found")
    rows = []
    for source in catalog_rows(game, entity_type):
        row = {
            "route_key": source["route_key"], "name": source["name"],
            "kind": source.get("kind") or _ENTITY_LABELS[entity_type],
            "description": source.get("description") or "",
            "detail_url": catalog_detail_url(game, entity_type, source["route_key"]),
        }
        if entity_type == "goods":
            row.update({
                "image_url": item_icon_url(game, source.get("icon_category", "item"), source["name"]),
                "max_quantity": source.get("max_quantity", 0),
                "price": source.get("price", 0), "weight": source.get("weight", 0),
                "fp_cost": source.get("fp_cost", 0), "hp_cost": source.get("hp_cost", 0),
                "base_spirit_hp": source.get("base_spirit_hp"),
            })
        else:
            row["location_count"] = len(source.get("locations") or [])
        rows.append(row)
    return JsonResponse({entity_type: rows, "count": len(rows)})


@add_web_user_context
def er_err_catalog_detail(request, game_slug, entity_type, route_key):
    game = _GAME_SLUGS.get(str(game_slug or "").casefold())
    if not game or entity_type not in _ENTITY_FILES:
        raise Http404("Catalog entry not found")
    source = _route_index(game, entity_type).get(route_key)
    if not source:
        raise Http404("Catalog entry not found")
    item = dict(source)
    item.setdefault("caption", "")
    item["image_url"] = item_icon_url(
        game, item.get("icon_category", "item"), item.get("name")
    ) if entity_type == "goods" else ""
    item["map_locations"] = []
    if entity_type == "goods":
        seen_locations = set()
        for row in map_item_acquisitions(game, "item", item["name"]):
            entry = dict(row)
            entry["display_label"] = entry.get("label") or "Map location"
            entry["map_url"] = _map_url(game_slug, entry)
            item["map_locations"].append(entry)
            seen_locations.add((entry.get("map_layer"), round(float(entry.get("map_x") or 0)), round(float(entry.get("map_y") or 0))))
        for row in item.get("event_locations") or []:
            identity = (row.get("layer"), round(float(row.get("x") or 0)), round(float(row.get("y") or 0)))
            if identity in seen_locations:
                continue
            entry = dict(row)
            entry["display_label"] = f"{entry.get('label', 'Acquisition area')} · {entry.get('world', '')}".strip(" ·")
            entry["map_url"] = _map_url(game_slug, entry)
            item["map_locations"].append(entry)
    else:
        for row in item.get("locations") or []:
            entry = dict(row)
            entry["display_label"] = entry.get("world") or "Map location"
            entry["map_url"] = _map_url(game_slug, entry)
            item["map_locations"].append(entry)
    if entity_type == "quests":
        item["related_url"] = catalog_detail_url(game, "npcs", item["npc_route_key"])
        item["related_label"] = "Open NPC page"
    return render(request, "questlog_web/er_err_catalog_detail.html", {
        "web_user": request.web_user, "active_page": "soulslike_database",
        "database_game": game,
        "database_game_label": "Elden Ring Reforged" if game == "err" else "Elden Ring",
        "database_slug": game_slug, "entity_type": entity_type,
        "entity_label": _ENTITY_LABELS[entity_type], "item": item,
    })


def _map_url(game_slug, row):
    return f"/soulslike/database/{game_slug}/map/?" + urlencode({
        "layer": row.get("map_layer") or row.get("layer") or "lands_between",
        "x": round(float(row.get("map_x", row.get("x", 0)))),
        "y": round(float(row.get("map_y", row.get("y", 0)))),
        "zoom": 6,
    })
