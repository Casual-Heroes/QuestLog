"""Evidence-bounded Crimson Desert data and build calculations for Corvus."""

from __future__ import annotations

from collections import Counter, defaultdict
from functools import lru_cache
import json

from app.crimson_desert.builds import normalize_snapshot,read_snapshot
from app.crimson_desert.release import (
    BUILD,
    BUILDER_SLOTS,
    CATEGORY_CLASSES,
    DATA_ROOT,
    builder_candidates,
    catalog,
    equipment_by_id,
    release_status,
    wiki_equipment,
    _read_json,
    equipment_detail,
)
from app.crimson_desert import wiki_data
from app.crimson_desert.acquisition import status as acquisition_status
from app.crimson_desert.quests import status as quest_status
from app.crimson_desert import skills as player_skills
from app.crimson_desert.player_entities import ENTITY_DOMAINS, entity_rows, projection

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
    "packs": "equipment",
}
CD_DERIVED_DOMAINS = frozenset({
    "equipment", "consumables", "materials", "tools", "stores",
    "refinement", "sockets", "passive-skills", "stats", "slots",
    "rarities", "release", "calculation-contract",
})
CD_FUTURE_DOMAINS = frozenset({"loot", "world-rewards"})
CD_SOURCE_DOMAINS = {('source-'+k if k in {*CD_CATEGORY_DOMAINS,*CD_DERIVED_DOMAINS,*ENTITY_DOMAINS} else k):k
    for k in wiki_data.SOURCE_DOMAINS}
CD_DOMAINS = frozenset({
    *CD_CATEGORY_DOMAINS, *CD_DERIVED_DOMAINS, *CD_FUTURE_DOMAINS, *CD_SOURCE_DOMAINS, *ENTITY_DOMAINS,
})


def _load_json(name):
    return _read_json(name)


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
    notes=row.get('acquisition') if isinstance(row.get('acquisition'),(list,tuple)) else ()
    methods = []
    methods.extend(row.get('acquisition_routes') or ())
    if stores:
        methods.append({
            "type": "store",
            "status": "authored_conditional",
            "stores": stores,
        })
    if recipes:
        methods.append({
            "type": "refinement",
            "status": "authored_refinement_not_initial_acquisition",
            "steps": len(recipes),
            "details_field": "recipes",
        })
    return {
        **row,
        "category": category,
        "database_url": _item_url(category, row["id"]),
        "acquisition": {
            "status": "authored_conditional" if stores else ('reported_or_authored' if notes else 'insufficient_data'),
            "notes":notes,
            "methods": methods,
            "world_location": None,
            "world_location_status": "conditional_or_reported_evidence_is_not_confirmed_pickup",
        },
    }


def _catalog_rows(category):
    return tuple(_with_acquisition(row, category) for row in catalog(category,package='all'))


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
        for row in wiki_equipment()
    )


def crimson_desert_public_catalog_rows():
    return (*_all_equipment(),*_catalog_rows('items'),
            *(row for category in ENTITY_DOMAINS for row in entity_rows(category)))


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


def crimson_desert_manifest(*,include_source=False):
    status = release_status()
    counts = {key: len(catalog(key,package='all')) for key in CATEGORY_CLASSES}
    counts['equipment']=len(wiki_equipment())
    counts['packs']=len(catalog('equipment',package='all'))
    counts.update(projection()['counts'])
    counts.update(quest_status()['counts'])
    counts['skills'] = player_skills.status()['family_pages']
    return {
        "schema": CD_MANIFEST_SCHEMA,
        "game": "crimson_desert",
        "release": {
            "build": BUILD,
            "revision":'r11',
            "patch":'2.04.04',
            "source_manifest_sha256":wiki_data.MANIFEST_SHA256,
            "candidate_sha256": status["candidate_sha256"],
            "catalog_ready": status["catalog_ready"],
            "icons_ready": status["icons_ready"],
            "calculation_profile": status["calculation_profile"],
        },
        "domains": [{
            "key": key,
            "url": f"/api/v1/corvus/crimson-desert/{key}/",
            "record_count": (
                wiki_data.metadata()['domains'][CD_SOURCE_DOMAINS[key]] if key in CD_SOURCE_DOMAINS else counts.get(key)
                if key in counts else len(crimson_desert_domain_rows(key))
            ),
            "status": (
                "awaiting_promoted_evidence"
                if key in CD_FUTURE_DOMAINS else 'not_exposed_in_player_projection'
                if key in {'sockets','passive-skills'} else "available"
            ),
        } for key in sorted(CD_DOMAINS) if include_source or key not in CD_SOURCE_DOMAINS],
        "catalog_role":"player_equipment",
        "player_entities": {
            "projection_version": projection()['projection_version'],
            "source_manifest_sha256":wiki_data.MANIFEST_SHA256,
            "boss_classification":"authored_boss_mission_not_verified_combat_profile",
            "skills":"Localized Knowledge text linked by explicit skill references.",
            "excluded":"Blocked, unnamed and editor-only records; raw archive remains admin-only.",
        },
        "acquisition_additions": acquisition_status(),
        "player_quests": quest_status(),
        "player_skills": player_skills.status(),
        "source_archive":{"separate":True,"admin_only":True,"explicit_discovery_parameter":"include_source=1"},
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
            "automatic_dlc_precedence":False,
            "conditional_geometry_is_confirmed_pickup":False,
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
    if domain in ENTITY_DOMAINS:
        return entity_rows(domain)
    if domain in CD_SOURCE_DOMAINS:
        key=CD_SOURCE_DOMAINS[domain]
        # Legacy callers must not materialize the large corpus accidentally.
        if wiki_data.metadata()['domains'][key]>100:
            raise BuildAnalysisError('paged_domain_required','Use the paginated domain endpoint.',status=400)
        rows,_=wiki_data.source_page(key,limit=100)
        return tuple(rows)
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


def crimson_desert_domain(domain, *, query="", limit=25, offset=0,record_index=None,part=0,package='all',character='',identity=None):
    if domain=='skills':
        package='all'
        character=player_skills.normalize_character(character)
    if package not in ('base','dlc/dlc_01','all'):raise BuildAnalysisError('invalid_source_package','Choose base, dlc/dlc_01 or all.',status=400)
    if record_index is not None:
        if domain not in CD_SOURCE_DOMAINS:raise BuildAnalysisError('invalid_source_domain','Select a source-data domain.',status=400)
        try:return wiki_data.source_part(CD_SOURCE_DOMAINS[domain],int(record_index),int(part))
        except (TypeError,ValueError):raise BuildAnalysisError('source_part_not_found','Source record part not found.',status=404) from None
    if domain == 'skills':
        candidates = player_skills.catalog(query=query, package=package, character=character)
        if identity is not None:
            selected = player_skills.skill(identity, package=package, character=character)
            candidates = (selected,) if selected and (not query or any(row['id']==selected['id'] for row in player_skills.catalog(query=query))) else ()
            character=(selected['selected_character'] or '') if selected else ''
        rows, total = list(candidates[offset:offset+limit]), len(candidates)
    elif domain in CD_SOURCE_DOMAINS:
        rows,total=wiki_data.source_page(CD_SOURCE_DOMAINS[domain],query,limit,offset,package=package)
        for row in rows:
            position=row['_questlog_record_index']
            row['record_parts_url']=f'https://questlog.casual-heroes.com/api/v1/corvus/crimson-desert/{domain}/?record_index={position}&part=0'
    else:
        candidates=crimson_desert_domain_rows(domain)
        if package!='all':candidates=tuple(r for r in candidates if r.get('package')==package)
        rows, total = _page(candidates, query, limit, offset)
    return {
        "schema": CD_DOMAIN_SCHEMA,
        "game": "crimson_desert",
        "release": BUILD,
        "release_revision":'r11',
        "player_projection_version":projection()['projection_version'],
        "acquisition_revision":acquisition_status()['revision'],
        "quest_revision":quest_status()['revision'],
        "skill_revision":player_skills.REVISION,
        "character":character if domain == 'skills' else None,
        "evidence_policy":'Source data is not runtime proof; locations are conditional geometry, not confirmed pickups.',
        "domain": domain,
        "source_package":package,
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
            return equipment_detail(str(item_id))
        item = next((
            row for row in catalog("items") if row["id"] == str(item_id)
        ), None)
        if item:
            return item
    normalized = " ".join(str(name or "").casefold().split())
    if normalized:
        matches = [
            row for row in wiki_equipment()
            if " ".join(row["name"].casefold().split()) == normalized
        ]
        matches.extend(
            row for row in catalog("items")
            if " ".join(row["name"].casefold().split()) == normalized
            and row["id"] not in {match["id"] for match in matches}
        )
        if len(matches) == 1:
            return equipment_detail(matches[0]['id']) if matches[0]['id'] in equipment_by_id() else matches[0]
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
    status='complete' if selected is not None and selected.get('stats') else (
        'not_applicable' if item.get('can_use_in_builder') and not item.get('show_enhancement_section') else 'insufficient_data')
    return {
        "schema": CD_ITEM_ANALYSIS_SCHEMA,
        "game": "crimson_desert",
        "release": BUILD,
        "release_revision":'r11',
        "item": presented,
        "requested_enhancement_level": requested_level,
        "selected_tier": selected,
        "status":status,
        "verified_values": (selected or {}).get("stats") or (),
        "interpretation": {
            "DDD": "Displayed Attack contribution; exact item component, not damage after defense.",
            "DPV": "Displayed Defense contribution; exact item component, not complete survivability.",
            "tier_values_are_selected_not_added": True,
            "unknown_values_are_zero": False,
        },
        "limitations": (['This utility item has no displayed combat-stat enhancement section.'] if status=='not_applicable' else [] if selected is not None and selected.get('stats') else [
            f"The promoted release has no verified display values for {tier_name} for this item."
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
        "release_revision":'r11',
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
        normalized,unavailable = read_snapshot(snapshot)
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
    # R10 revalidates per-item tiers, not historical loadout/socket aggregation.
    verified_component_sums = {}
    return {
        "schema": CD_BUILD_ANALYSIS_SCHEMA,
        "status":"partial" if unavailable else "complete",
        "unavailable_equipment":unavailable,
        "game": "crimson_desert",
        "release": BUILD,
        "release_revision":'r11',
        "build": build or {
            "name": normalized["name"], "persistent": False,
        },
        "snapshot": normalized,
        "hydrated_equipment": hydrated,
        "calculated": {
            "equipped_count": len(hydrated),
            "verified_component_sums": verified_component_sums,
            "selected_item_components":dict(components),
            "loadout_aggregation_status":"not_revalidated_for_3479",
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
        "release_revision":'r11',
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
