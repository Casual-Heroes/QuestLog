"""Evidence-bounded Crimson Desert data and build calculations for Corvus."""

from __future__ import annotations

from collections import Counter, defaultdict
from functools import lru_cache
import json

from app.crimson_desert.builds import normalize_snapshot
from app.crimson_desert.release import (
    BUILD,
    BUILDER_SLOTS,
    CATEGORY_CLASSES,
    DATA_ROOT,
    builder_candidates,
    catalog,
    equipment_by_id,
    release_status,
)

from .build_analysis import BuildAnalysisError


CD_MANIFEST_SCHEMA = "questlog.crimson-desert.manifest.v1"
CD_DOMAIN_SCHEMA = "questlog.crimson-desert.deep-data.v1"
CD_BUILD_ANALYSIS_SCHEMA = "questlog.crimson-desert.build-analysis.v1"
CD_BUILD_COMPARE_SCHEMA = "questlog.crimson-desert.build-compare.v1"
CD_ITEM_ANALYSIS_SCHEMA = "questlog.crimson-desert.item-analysis.v1"
CD_ITEM_COMPARE_SCHEMA = "questlog.crimson-desert.item-compare.v1"
CD_RELEASE = BUILD

CD_CATEGORY_DOMAINS = {
    "weapons": "weapons",
    "armor": "armor",
    "accessories": "accessories",
    "companions": "companions",
    "mounts": "mounts",
    "items": "items",
}
CD_DERIVED_DOMAINS = frozenset({
    "equipment", "consumables", "materials", "tools", "stores",
    "refinement", "sockets", "passive-skills", "stats", "slots",
    "rarities", "release", "calculation-contract",
})
CD_FUTURE_DOMAINS = frozenset({"locations", "loot", "world-rewards"})
CD_DOMAINS = frozenset({
    *CD_CATEGORY_DOMAINS, *CD_DERIVED_DOMAINS, *CD_FUTURE_DOMAINS,
})


def _load_json(name):
    with (DATA_ROOT / name).open(encoding="utf-8") as source:
        return json.load(source)


def _page(rows, query, limit, offset):
    terms = tuple(str(query or "").casefold().split())
    selected = []
    for row in rows:
        if terms:
            searchable = json.dumps(row, ensure_ascii=False, default=str).casefold()
            if not all(term in searchable for term in terms):
                continue
        selected.append(row)
    return selected[offset:offset + limit], len(selected)


def _item_url(category, item_id):
    return (
        "https://questlog.casual-heroes.com/soulslike/database/"
        f"crimson-desert/{category}/{item_id}/"
    )


def _with_acquisition(row, category):
    stores = row.get("stores") or ()
    recipes = row.get("recipes") or ()
    methods = []
    if stores:
        methods.append({
            "type": "store",
            "status": "verified",
            "stores": tuple({
                "id": store.get("id"), "name": store.get("name"),
            } for store in stores),
        })
    if recipes:
        methods.append({
            "type": "refinement",
            "status": "verified",
            "steps": len(recipes),
            "details_field": "recipes",
        })
    return {
        **row,
        "category": category,
        "database_url": _item_url(category, row["id"]),
        "acquisition": {
            "status": "verified" if methods else "insufficient_data",
            "methods": methods,
            "world_location": None,
            "world_location_status": "not_in_promoted_release",
        },
    }


def _catalog_rows(category):
    return tuple(_with_acquisition(row, category) for row in catalog(category))


@lru_cache(maxsize=1)
def _all_equipment():
    category_by_class = {
        item_class: category
        for category, classes in CATEGORY_CLASSES.items()
        if category != "items"
        for item_class in classes
    }
    return tuple(
        _with_acquisition(
            row, category_by_class.get(row["item_class"], "equipment"),
        )
        for row in builder_candidates()
    )


@lru_cache(maxsize=1)
def _derived_rows():
    equipment = _all_equipment()
    stores = {}
    refinement = []
    sockets = []
    passive_skills = defaultdict(list)
    stats = {}
    for item in equipment:
        item_ref = {
            "id": item["id"], "name": item["name"],
            "category": item["category"],
            "database_url": item["database_url"],
        }
        for store in item.get("stores") or ():
            store_row = stores.setdefault(store["id"], {
                **store, "items": [], "item_count": 0,
            })
            store_row["items"].append(item_ref)
            store_row["item_count"] += 1
        for recipe in item.get("recipes") or ():
            refinement.append({
                "id": f'{item["id"]}:{recipe.get("from")}:{recipe.get("to")}',
                "item": item_ref,
                **recipe,
            })
        if item.get("socket_enabled") or item.get("socket_count"):
            sockets.append({
                "id": item["id"], "item": item_ref,
                "enabled": bool(item.get("socket_enabled")),
                "count": item.get("socket_count"),
                "defaults": item.get("socket_defaults") or (),
            })
        for skill in item.get("passive_skills") or ():
            passive_skills[str(skill.get("skill"))].append({
                **item_ref, "level": skill.get("level"),
            })
        for tier in item.get("stats_by_tier") or ():
            for stat in tier.get("stats") or ():
                key = str(stat.get("id") or stat.get("key") or "")
                if not key:
                    continue
                record = stats.setdefault(key, {
                    "id": key,
                    "key": stat.get("key"),
                    "name": stat.get("name"),
                    "kinds": set(),
                    "equipment_ids": set(),
                })
                record["kinds"].add(str(stat.get("kind") or ""))
                record["equipment_ids"].add(item["id"])
    return {
        "stores": tuple(sorted(stores.values(), key=lambda row: row["name"].casefold())),
        "refinement": tuple(refinement),
        "sockets": tuple(sockets),
        "passive-skills": tuple({
            "id": skill_id,
            "name": f"Passive skill {skill_id}",
            "items": tuple(items),
            "item_count": len(items),
            "evidence_status": "identity_only",
        } for skill_id, items in sorted(passive_skills.items())),
        "stats": tuple({
            **record,
            "kinds": tuple(sorted(record["kinds"])),
            "equipment_count": len(record["equipment_ids"]),
            "equipment_ids": tuple(sorted(record["equipment_ids"])),
        } for record in stats.values()),
    }


def crimson_desert_manifest():
    status = release_status()
    counts = {key: len(catalog(key)) for key in CATEGORY_CLASSES}
    return {
        "schema": CD_MANIFEST_SCHEMA,
        "game": "crimson_desert",
        "release": {
            "build": BUILD,
            "candidate_sha256": status["candidate_sha256"],
            "catalog_ready": status["catalog_ready"],
            "icons_ready": status["icons_ready"],
            "calculation_profile": status["calculation_profile"],
        },
        "domains": [{
            "key": key,
            "url": f"/api/v1/corvus/crimson-desert/{key}/",
            "record_count": (
                counts.get(key)
                if key in counts else len(crimson_desert_domain_rows(key))
            ),
            "status": (
                "awaiting_promoted_evidence"
                if key in CD_FUTURE_DOMAINS else "available"
            ),
        } for key in sorted(CD_DOMAINS)],
        "calculations": {
            "saved_build_analysis": {
                "method": "GET",
                "url": "/api/v1/corvus/me/builds/crimson_desert/{build_id}/analysis/",
                "schema": CD_BUILD_ANALYSIS_SCHEMA,
                "persistent": False,
            },
            "snapshot_analysis": {
                "method": "POST",
                "url": "/api/v1/corvus/crimson-desert/build-analysis/",
                "schema": CD_BUILD_ANALYSIS_SCHEMA,
                "persistent": False,
            },
            "build_compare": {
                "method": "POST",
                "url": "/api/v1/corvus/crimson-desert/build-compare/",
                "schema": CD_BUILD_COMPARE_SCHEMA,
                "persistent": False,
            },
            "item_analysis": {
                "method": "POST",
                "url": "/api/v1/corvus/crimson-desert/item-analysis/",
                "schema": CD_ITEM_ANALYSIS_SCHEMA,
                "persistent": False,
            },
            "item_compare": {
                "method": "POST",
                "url": "/api/v1/corvus/crimson-desert/item-compare/",
                "schema": CD_ITEM_COMPARE_SCHEMA,
                "maximum_items": 4,
                "persistent": False,
            },
        },
        "private_resources": {
            "journeys": {
                "method": "GET",
                "url": "/api/v1/corvus/crimson-desert/journeys/",
                "owner_scoped": True,
            },
            "saved_builds": {
                "method": "GET",
                "url": "/api/v1/corvus/me/builds/",
                "source": "crimson_desert",
                "owner_scoped": True,
            },
        },
        "verified_operations": _load_json(
            "verified-builder-calculation-contract.json"
        )["verified_operations"],
        "boundaries": {
            "read_only": True,
            "arbitrary_tables": False,
            "community_estimates": False,
            "boss_matchups": False,
            "damage_after_defense": False,
            "dps": False,
            "status_proc_simulation": False,
            "unknown_values_are_zero": False,
        },
        "coverage": {
            "catalog_counts": counts,
            "builder_candidates": status["candidate_count"],
            "verified_stat_items": status["verified_stat_count"],
            "store_items": status["store_item_count"],
            "refinable_items": status["refinable_item_count"],
            "remaining_gates": _load_json("remaining-gates.json"),
            "dlc_contract": {
                "stable_api_paths": True,
                "release_id_required_on_every_response": True,
                "new_release_requires_adapter_validation": True,
                "cross_release_merging": False,
            },
        },
    }


def crimson_desert_domain_rows(domain):
    if domain in CD_CATEGORY_DOMAINS:
        return _catalog_rows(CD_CATEGORY_DOMAINS[domain])
    if domain == "equipment":
        return _all_equipment()
    if domain in {"consumables", "materials", "tools"}:
        return tuple(
            row for row in _catalog_rows("items")
            if row.get("item_class") == domain
        )
    if domain in {"stores", "refinement", "sockets", "passive-skills", "stats"}:
        return _derived_rows()[domain]
    if domain == "slots":
        counts = Counter(
            slot for row in _all_equipment() for slot in row.get("slots") or ()
        )
        return tuple({
            "id": key, "key": key, "group": group, "name": label,
            "description": description, "equipment_count": counts[key],
        } for group, key, label, description in BUILDER_SLOTS)
    if domain == "rarities":
        counts = Counter(row.get("rarity") for row in _all_equipment())
        return tuple({"id": name, "name": name, "equipment_count": count}
                     for name, count in sorted(counts.items()))
    if domain == "release":
        return (release_status(),)
    if domain == "calculation-contract":
        return ({
            "verified": _load_json("verified-builder-calculation-contract.json"),
            "calculator": _load_json("calculator-config.json"),
            "ingest": _load_json("ingest-contract.json"),
        },)
    if domain in CD_FUTURE_DOMAINS:
        return ()
    raise BuildAnalysisError(
        "unknown_crimson_desert_domain",
        "Unknown Crimson Desert deep-data domain.",
        status=404,
    )


def crimson_desert_domain(domain, *, query="", limit=25, offset=0):
    rows, total = _page(
        crimson_desert_domain_rows(domain), query, limit, offset,
    )
    return {
        "schema": CD_DOMAIN_SCHEMA,
        "game": "crimson_desert",
        "release": BUILD,
        "domain": domain,
        "query": query,
        "results": rows,
        "page": {
            "limit": limit,
            "offset": offset,
            "total": total,
            "next_offset": offset + limit if offset + limit < total else None,
        },
    }


def _selected_tier(item, index):
    tiers = item.get("stats_by_tier") or ()
    if not tiers:
        return None
    index = max(0, min(int(index or 0), len(tiers) - 1))
    return {"index": index, **tiers[index]}


def _resolve_item(item_id=None, name=""):
    if item_id not in (None, ""):
        item = equipment_by_id().get(str(item_id))
        if item:
            return item
        item = next((
            row for row in catalog("items") if row["id"] == str(item_id)
        ), None)
        if item:
            return item
    normalized = " ".join(str(name or "").casefold().split())
    if normalized:
        matches = [
            row for row in builder_candidates()
            if " ".join(row["name"].casefold().split()) == normalized
        ]
        matches.extend(
            row for row in catalog("items")
            if " ".join(row["name"].casefold().split()) == normalized
            and row["id"] not in {match["id"] for match in matches}
        )
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            raise BuildAnalysisError(
                "ambiguous_crimson_desert_item",
                "More than one Crimson Desert item has that name; use its item ID.",
            )
    raise BuildAnalysisError(
        "crimson_desert_item_not_found", "Crimson Desert item not found.",
        status=404,
    )


def analyze_crimson_desert_item(*, item_id=None, name="", enhancement_level=0):
    try:
        requested_level = int(enhancement_level or 0)
    except (TypeError, ValueError) as error:
        raise BuildAnalysisError(
            "invalid_enhancement_level", "enhancement_level must be an integer.",
        ) from error
    if requested_level < 0 or requested_level > 100:
        raise BuildAnalysisError(
            "invalid_enhancement_level", "enhancement_level is outside the supported range.",
        )
    item = _resolve_item(item_id, name)
    tiers = item.get("stats_by_tier") or ()
    tier_name = f"Enhance +{requested_level}"
    selected = next((tier for tier in tiers if tier.get("name") == tier_name), None)
    if selected is None and requested_level == 0:
        selected = next((
            tier for tier in tiers if tier.get("name") == "Enhance +0"
        ), None)
    category = next((
        category for category, classes in CATEGORY_CLASSES.items()
        if item["item_class"] in classes
    ), "items" if item.get("item_class") in {"consumables", "materials", "tools"}
       else "equipment")
    presented = _with_acquisition(item, category)
    return {
        "schema": CD_ITEM_ANALYSIS_SCHEMA,
        "game": "crimson_desert",
        "release": BUILD,
        "item": presented,
        "requested_enhancement_level": requested_level,
        "selected_tier": selected,
        "status": "complete" if selected is not None else "insufficient_data",
        "verified_values": (selected or {}).get("stats") or (),
        "interpretation": {
            "DDD": "Displayed Attack contribution; exact item component, not damage after defense.",
            "DPV": "Displayed Defense contribution; exact item component, not complete survivability.",
            "tier_values_are_selected_not_added": True,
            "unknown_values_are_zero": False,
        },
        "limitations": ([] if selected is not None else [
            f"The promoted release has no verified {tier_name} row for this item."
        ]),
    }


def compare_crimson_desert_items(items):
    if not isinstance(items, list) or not 2 <= len(items) <= 4:
        raise BuildAnalysisError(
            "invalid_item_comparison",
            "items must contain between two and four item selectors.",
        )
    analyses = []
    for selector in items:
        if not isinstance(selector, dict):
            raise BuildAnalysisError(
                "invalid_item_selector", "Each item selector must be an object.",
            )
        unknown = sorted(set(selector) - {"item_id", "name", "enhancement_level"})
        if unknown:
            raise BuildAnalysisError(
                "unknown_item_selector_fields",
                "Unsupported item selector fields: " + ", ".join(unknown),
            )
        analyses.append(analyze_crimson_desert_item(**selector))
    stat_keys = sorted({
        str(stat.get("key"))
        for analysis in analyses
        for stat in analysis.get("verified_values") or ()
        if stat.get("key")
    })
    return {
        "schema": CD_ITEM_COMPARE_SCHEMA,
        "game": "crimson_desert",
        "release": BUILD,
        "items": analyses,
        "verified_stat_matrix": [{
            "stat": key,
            "values": [{
                "item_id": analysis["item"]["id"],
                "item_name": analysis["item"]["name"],
                "value": next((
                    stat.get("value")
                    for stat in analysis.get("verified_values") or ()
                    if stat.get("key") == key
                ), None),
            } for analysis in analyses],
        } for key in stat_keys],
        "overall_winner": None,
        "winner_reason": "Select an objective; QuestLog does not infer a universal winner.",
    }


def analyze_crimson_desert_build(snapshot, *, build=None):
    try:
        normalized = normalize_snapshot(snapshot)
    except (TypeError, ValueError) as error:
        raise BuildAnalysisError(
            "invalid_crimson_desert_build", str(error), status=400,
        ) from error
    equipment = equipment_by_id()
    hydrated = {}
    components = defaultdict(list)
    for slot, selection in normalized["slots"].items():
        item = equipment[selection["id"]]
        category = next((
            category for category, classes in CATEGORY_CLASSES.items()
            if item["item_class"] in classes
        ), "equipment")
        selected_tier = _selected_tier(item, selection["tier"])
        for stat in (selected_tier or {}).get("stats") or ():
            components[str(stat["key"])].append({
                "slot": slot,
                "item_id": item["id"],
                "item_name": item["name"],
                "tier": selected_tier["name"],
                **stat,
            })
        hydrated[slot] = {
            "item": {
                **item,
                "category": category,
                "database_url": _item_url(category, item["id"]),
            },
            "selected_tier": selected_tier,
        }
    verified_component_sums = {}
    for stat, rows in components.items():
        values = [row.get("value") for row in rows]
        if values and all(isinstance(value, (int, float)) for value in values):
            verified_component_sums[stat] = {
                "value": sum(values),
                "component_count": len(values),
                "components": rows,
                "scope": "selected validated item components only",
                "is_complete_character_sheet_total": False,
            }
    return {
        "schema": CD_BUILD_ANALYSIS_SCHEMA,
        "game": "crimson_desert",
        "release": BUILD,
        "build": build or {
            "name": normalized["name"], "persistent": False,
        },
        "snapshot": normalized,
        "hydrated_equipment": hydrated,
        "calculated": {
            "equipped_count": len(hydrated),
            "verified_component_sums": verified_component_sums,
        },
        "calculation_contract": {
            "profile": release_status()["calculation_profile"],
            "tier_values_are_selected_not_added": True,
            "unknown_values_are_zero": False,
            "component_sums_are_character_sheet_totals": False,
        },
        "unsupported": [
            "critical combat simulation", "DPS", "damage after defense",
            "enemy matchup simulation", "status proc simulation",
            "conditional or percentage loadout stacking",
        ],
        "links": {
            "builder": "https://questlog.casual-heroes.com/soulslike/crimson-desert/builder/",
            "database": "https://questlog.casual-heroes.com/soulslike/database/crimson-desert/",
        },
    }


def compare_crimson_desert_builds(left, right):
    left_totals = left["calculated"]["verified_component_sums"]
    right_totals = right["calculated"]["verified_component_sums"]
    stats = sorted(set(left_totals) | set(right_totals))
    return {
        "schema": CD_BUILD_COMPARE_SCHEMA,
        "game": "crimson_desert",
        "release": BUILD,
        "left": left,
        "right": right,
        "verified_component_differences": [{
            "stat": stat,
            "left": (left_totals.get(stat) or {}).get("value"),
            "right": (right_totals.get(stat) or {}).get("value"),
            "delta": (
                (right_totals[stat]["value"] - left_totals[stat]["value"])
                if stat in left_totals and stat in right_totals else None
            ),
        } for stat in stats],
        "overall_winner": None,
        "winner_reason": (
            "No universal winner is inferred from partial verified components."
        ),
    }
