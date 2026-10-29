"""Versioned, owner-bound read endpoints for Corvus."""

from __future__ import annotations

import json
from functools import lru_cache
import logging
from pathlib import Path

from django.http import JsonResponse
from sqlalchemy import bindparam, inspect, text
from sqlalchemy.exc import SQLAlchemyError

from app.db import get_db_session
from app.questlog_web.landing_context import build_landing_game_capabilities

from .auth import CORVUS_READ_SCOPE, corvus_read_required
from .registry import GAME_ALIASES, OWNED_RESOURCES


SCHEMA_VERSION = "questlog.corvus.v1"
DEFAULT_LIMIT = 100
MAX_LIMIT = 250
CATALOG_GAMES = frozenset({
    "crimson_desert", "dragons_dogma_2", "elden_ring", "enshrouded",
    "err", "ffxiv", "helldivers_2", "mortal_shell_2", "nrftw",
    "remnant_2",
})
logger = logging.getLogger(__name__)


def _limit(request):
    try:
        return max(1, min(int(request.GET.get("limit", DEFAULT_LIMIT)), MAX_LIMIT))
    except (TypeError, ValueError):
        return DEFAULT_LIMIT


def _offset(request):
    try:
        return max(0, min(int(request.GET.get("offset", 0)), 100_000))
    except (TypeError, ValueError):
        return 0


def _decode_json_fields(row):
    result = dict(row)
    explicit_json = {
        "spells", "weapon_upgrade_levels", "binding_runes",
        "curio_selections", "rune_inventory", "card_ids",
    }
    for key, value in tuple(result.items()):
        if (
            not key.endswith("_json") and key not in explicit_json
        ) or not isinstance(value, str):
            continue
        try:
            target = key[:-5] if key.endswith("_json") else key
            result[target] = json.loads(value)
        except (TypeError, ValueError):
            result[target] = None
        if key.endswith("_json"):
            result.pop(key, None)
    return result


def _json_safe(value, *, _active=None, _depth=0):
    if _depth > 6:
        return None
    if isinstance(value, (dict, list, tuple, set, frozenset)):
        active = _active if _active is not None else set()
        marker = id(value)
        if marker in active:
            return None
        active.add(marker)
        try:
            if isinstance(value, dict):
                return {
                    str(key): _json_safe(item, _active=active, _depth=_depth + 1)
                    for key, item in value.items()
                }
            return [
                _json_safe(item, _active=active, _depth=_depth + 1)
                for item in list(value)[:100]
            ]
        finally:
            active.remove(marker)
    if isinstance(value, Path):
        return str(value)
    return value


def _typed_rows(category, values):
    if isinstance(values, dict):
        values = (
            {"key": key, **value} if isinstance(value, dict)
            else {"key": key, "value": value}
            for key, value in values.items()
        )
    if not isinstance(values, (list, tuple)) and not hasattr(values, "__iter__"):
        return []
    return [
        {"type": category, **dict(row)}
        for row in values
        if isinstance(row, dict)
    ]


@lru_cache(maxsize=9)
def _custom_catalog_rows(game):
    """Return records from tracked, game-owned public catalog adapters."""
    if game in {"elden_ring", "err"}:
        from app.questlog_web.soulslike_database_release import (
            _err_builder_regulation,
            _vanilla_builder_regulation,
        )

        payload = (
            _err_builder_regulation() if game == "err"
            else _vanilla_builder_regulation()
        )
        rows = []
        for category, values in payload.items():
            if isinstance(values, (dict, list, tuple)):
                rows.extend(_typed_rows(category, values))
        return tuple(rows)
    if game == "mortal_shell_2":
        from app.mortal_shell_2.mortal_shell_2_reference import (
            item_reference_rows,
            shell_reference_rows,
            tarstone_reference_rows,
            weapon_reference_rows,
        )

        rows = []
        for category, loader in (
            ("weapons", weapon_reference_rows),
            ("shells", shell_reference_rows),
            ("tarstones", tarstone_reference_rows),
            ("items", item_reference_rows),
        ):
            rows.extend(_typed_rows(category, loader()))
        return tuple(rows)
    if game == "nrftw":
        from app.no_rest_for_the_wicked.releases import load_dataset

        rows = []
        for dataset in (
            "nrftw_items", "nrftw_entities", "nrftw_world",
            "nrftw_systems", "nrftw_gathering", "nrftw_quest_chains",
            "nrftw_elements", "nrftw_calculations",
        ):
            payload = load_dataset(dataset)
            if isinstance(payload, dict):
                dataset_type = dataset.removeprefix("nrftw_")
                for section, values in payload.items():
                    category = f"{dataset_type}.{section}"
                    if isinstance(values, (dict, list, tuple)):
                        rows.extend(_typed_rows(category, values))
                    else:
                        rows.append({
                            "type": f"{dataset_type}.metadata",
                            "key": section,
                            "value": values,
                        })
            else:
                rows.extend(_typed_rows(
                    dataset.removeprefix("nrftw_"), payload or [],
                ))
        return tuple(rows)
    if game == "remnant_2":
        from app.remnant_2.catalog import catalogs

        return tuple(
            row
            for category, values in catalogs().items()
            for row in _typed_rows(category, values)
        )
    if game == "enshrouded":
        from app.enshrouded.catalog import catalog

        return tuple(
            row
            for category, values in catalog()["by_category"].items()
            for row in _typed_rows(category, values)
        )
    if game == "crimson_desert":
        from app.crimson_desert.release import CATEGORY_CLASSES, catalog

        return tuple(
            {"type": category, **dict(row)}
            for category in CATEGORY_CLASSES
            for row in catalog(category)
        )
    if game == "helldivers_2":
        from app.helldivers_2.catalog import load_catalog

        payload = load_catalog()
        return tuple(
            {"type": category, **dict(row)}
            for category, values in payload.items()
            for row in values
            if isinstance(row, dict)
        )
    if game == "ffxiv":
        data_root = Path(__file__).resolve().parents[1] / "ffxiv" / "static" / "data"
        rows = []
        for category in ("duties", "gathering_nodes", "minions", "mounts"):
            path = data_root / f"ffxiv_{category}.json"
            with path.open(encoding="utf-8") as source:
                values = json.load(source)
            rows.extend(
                {"type": category, **dict(row)}
                for row in values
                if isinstance(row, dict)
            )
        return tuple(rows)
    return ()


def _dd2_catalog_page(query, limit, offset):
    """Page the active public DD2 release without loading its full catalog."""
    where = ""
    params = {"game": "dragons_dogma_2", "limit": limit, "offset": offset}
    if query:
        where = "AND (canonical_label LIKE :query OR search_text LIKE :query)"
        escaped_query = query.replace("%", "\\%").replace("_", "\\_")
        params["query"] = "%" + escaped_query + "%"
    with get_db_session() as db:
        release_id = db.execute(text("""
            SELECT id FROM sl_wiki_releases
            WHERE game_id=:game AND status='active'
            ORDER BY activated_at DESC, id DESC LIMIT 1
        """), params).scalar()
        if not release_id:
            return []
        params["release_id"] = release_id
        records = db.execute(text(f"""
            SELECT stable_id, route_key, entity_type, canonical_label,
                   safe_label, content_scope, icon_stable_id, payload_json
            FROM sl_wiki_entities
            WHERE release_row_id=:release_id AND is_public=1
              AND spoiler_hidden=0 {where}
            ORDER BY entity_type, canonical_label, stable_id
            LIMIT :limit OFFSET :offset
        """), params).mappings().all()
    return [_decode_json_fields(row) for row in records]


def _catalog_page(game, query, limit, offset):
    if game == "dragons_dogma_2":
        return _dd2_catalog_page(query, limit, offset)
    candidates = _filter_custom_rows(_custom_catalog_rows(game), query)
    return [_json_safe(row) for row in candidates[offset:offset + limit]]


def _filter_custom_rows(rows, query):
    terms = query.casefold().split()
    if not terms:
        return list(rows)
    selected = []
    for row in rows:
        values = [
            str(row.get(key) or "")
            for key in (
                "type", "key", "id", "stable_id", "route_key", "name",
                "label", "canonical_label", "display_name", "source_name",
                "category", "description", "summary", "location", "effect",
            )
        ]
        presentation = row.get("presentation")
        if isinstance(presentation, dict):
            values.append(str(presentation.get("internal_name") or ""))
            for key in ("name", "description"):
                localized = presentation.get(key)
                if isinstance(localized, dict):
                    values.append(str(localized.get("key") or ""))
                    locales = localized.get("locales")
                    if isinstance(locales, dict):
                        values.append(str(locales.get("en") or ""))
        weapon = row.get("weapon")
        if isinstance(weapon, dict):
            values.extend(str(value) for value in weapon.values())
        haystack = " ".join(values).casefold()
        if all(term in haystack for term in terms):
            selected.append(row)
    return selected


def _resource_rows(resource, owner_id, *, limit, offset):
    records = []
    unavailable = []
    source_counts = {}
    with get_db_session() as db:
        existing = set(inspect(db.bind).get_table_names())
        for spec in OWNED_RESOURCES[resource]:
            if spec.table not in existing:
                unavailable.append(spec.key)
                continue
            columns = ", ".join(f"`{name}`" for name in spec.columns)
            statement = text(
                f"SELECT {columns} FROM `{spec.table}` "
                f"WHERE `{spec.owner_column}`=:owner "
                f"ORDER BY {spec.order_by} LIMIT :limit OFFSET :offset"
            )
            try:
                rows = db.execute(statement, {
                    "owner": owner_id,
                    "limit": limit,
                    "offset": offset,
                }).mappings().all()
            except SQLAlchemyError:
                unavailable.append(spec.key)
                continue
            source_counts[spec.key] = len(rows)
            decoded = [
                {"source": spec.key, **_decode_json_fields(row)} for row in rows
            ]
            if spec.key == "remnant_2" and decoded:
                build_ids = tuple(row["id"] for row in decoded)
                attachments = {
                    "armor": ("r2_build_armor", ("id", "build_id", "slot", "armor_id")),
                    "rings": ("r2_build_rings", ("id", "build_id", "slot", "ring_id")),
                    "weapons": (
                        "r2_build_weapons",
                        ("id", "build_id", "slot", "weapon_id", "mod_id", "mutator_id"),
                    ),
                }
                by_id = {row["id"]: row for row in decoded}
                for key, (table, child_columns) in attachments.items():
                    if table not in existing:
                        unavailable.append(f"remnant_2_{key}")
                        continue
                    selected = ", ".join(f"`{name}`" for name in child_columns)
                    child_query = text(
                        f"SELECT {selected} FROM `{table}` "
                        "WHERE `build_id` IN :build_ids ORDER BY `id`"
                    ).bindparams(bindparam("build_ids", expanding=True))
                    children = db.execute(
                        child_query, {"build_ids": build_ids}
                    ).mappings().all()
                    for row in decoded:
                        row[key] = []
                    for child in children:
                        by_id[child["build_id"]][key].append(dict(child))
            records.extend(decoded)
    return records, unavailable, source_counts


@corvus_read_required
def manifest(request):
    games = build_landing_game_capabilities()
    return JsonResponse({
        "schema_version": SCHEMA_VERSION,
        "service": "QuestLog Corvus read gateway",
        "authority": {
            "scope": CORVUS_READ_SCOPE,
            "owner_user_id": request.corvus_principal.actor.id,
            "read_only": True,
            "actor_override": False,
        },
        "games": [
            {
                "id": key,
                "name": value["name"],
                "capabilities": value.get("capabilities", []),
                "searchable": GAME_ALIASES.get(key, key) in CATALOG_GAMES,
            }
            for key, value in games.items()
        ],
        "resources": {
            "public": ["games", "game-search"],
            "private": list(OWNED_RESOURCES),
        },
        "limits": {"default_page_size": DEFAULT_LIMIT, "maximum_page_size": MAX_LIMIT},
    })


@corvus_read_required
def games(request):
    rows = []
    for key, value in build_landing_game_capabilities().items():
        rows.append({
            "id": key,
            "name": value["name"],
            "description": value.get("copy", ""),
            "capabilities": value.get("capabilities", []),
            "hub_url": value.get("hub_href", ""),
            "searchable": GAME_ALIASES.get(key, key) in CATALOG_GAMES,
        })
    return JsonResponse({"schema_version": SCHEMA_VERSION, "games": rows})


@corvus_read_required
def game_search(request, game):
    canonical = GAME_ALIASES.get(game)
    if not canonical or canonical not in CATALOG_GAMES:
        return JsonResponse(
            {"error": {"code": "unsupported_game_search", "message": "This game does not have a registered search adapter."}},
            status=404,
        )
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    if len(query) < 2:
        return JsonResponse(
            {"error": {"code": "query_required", "message": "Enter at least two characters."}},
            status=400,
        )
    try:
        rows = _catalog_page(canonical, query, min(_limit(request), 200), 0)
    except Exception as error:
        logger.warning(
            "Corvus game catalog unavailable: %s (%s)",
            canonical, error.__class__.__name__,
        )
        return JsonResponse(
            {"error": {"code": "catalog_unavailable", "message": "The game catalog is temporarily unavailable."}},
            status=503,
        )
    return JsonResponse({
        "schema_version": SCHEMA_VERSION,
        "game": game,
        "query": query,
        "results": rows,
        "partial": False,
        "failed_sources": [],
    })


@corvus_read_required
def game_records(request, game):
    """Browse the complete player-facing index for a registered game adapter."""
    canonical = GAME_ALIASES.get(game)
    if not canonical or canonical not in CATALOG_GAMES:
        return JsonResponse(
            {"error": {"code": "unsupported_game_catalog", "message": "This game does not have a registered catalog adapter."}},
            status=404,
        )
    query = " ".join(str(request.GET.get("q") or "").split())[:100]
    limit = _limit(request)
    offset = _offset(request)
    try:
        rows = _catalog_page(canonical, query, limit, offset)
    except Exception as error:
        logger.warning(
            "Corvus game catalog unavailable: %s (%s)",
            canonical, error.__class__.__name__,
        )
        return JsonResponse(
            {"error": {"code": "catalog_unavailable", "message": "The game catalog is temporarily unavailable."}},
            status=503,
        )
    return JsonResponse({
        "schema_version": SCHEMA_VERSION,
        "game": game,
        "query": query,
        "results": rows,
        "page": {
            "limit": limit,
            "offset": offset,
            "next_offset": offset + limit if len(rows) == limit else None,
        },
    })


@corvus_read_required
def me(request):
    actor = request.corvus_principal.actor
    return JsonResponse({
        "schema_version": SCHEMA_VERSION,
        "account": {
            "id": actor.id,
            "username": actor.username,
            "display_name": getattr(actor, "display_name", None),
        },
        "resources": {key: f"/api/v1/corvus/me/{key}/" for key in OWNED_RESOURCES},
    })


@corvus_read_required
def owned_resource(request, resource):
    if resource not in OWNED_RESOURCES:
        return JsonResponse(
            {"error": {"code": "resource_not_found", "message": "Unknown Corvus resource."}},
            status=404,
        )
    limit = _limit(request)
    offset = _offset(request)
    rows, unavailable, source_counts = _resource_rows(
        resource,
        request.corvus_principal.actor.id,
        limit=limit,
        offset=offset,
    )
    return JsonResponse({
        "schema_version": SCHEMA_VERSION,
        "resource": resource,
        "owner_user_id": request.corvus_principal.actor.id,
        "results": rows,
        "page": {
            "limit_per_source": limit,
            "offset_per_source": offset,
            "next_offset": (
                offset + limit
                if any(count >= limit for count in source_counts.values())
                else None
            ),
        },
        "source_counts": source_counts,
        "unavailable_sources": unavailable,
    })
