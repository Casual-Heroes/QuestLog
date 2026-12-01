"""Deterministic, holistic ERR build audits for Alfador and QuestLog.

The model never decides which evidence domains are loaded.  This module
orchestrates every requested section and gives each one an explicit status.
It does not persist builds or infer values absent from the decoded release.
"""

from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
from itertools import combinations
from math import prod
import json
import re
from urllib.parse import quote

from app.questlog_web.soulslike_database_release import (
    _aow_regulation_entries,
    _err_builder_regulation,
)
from app.questlog_web.er_err_regulation_release import category_payload

from .build_analysis import BuildAnalysisError, canonical_digest
from .err_deep import catalyst_rankings, err_release_identity, weapon_rankings
from .spell_analysis import compare_spells


BUILD_AUDIT_SCHEMA = "questlog.build-audit.v1"
BUILD_AUDIT_SECTIONS = (
    "stats", "weapons", "affinities", "skills", "armor", "talismans", "runes",
    "crystal_tears", "enkindlings", "fortunes", "curios", "spells",
    "catalysts",
)
BUILD_AUDIT_OBJECTIVES = frozenset({
    "madness", "sheet_ar", "stance", "survivability", "lightweight",
    "status", "casting",
})
SECTION_STATUSES = frozenset({
    "complete", "unsupported", "insufficient_data", "not_applicable",
})
_STAT_KEYS = (
    "vigor", "mind", "endurance", "strength", "dexterity",
    "intelligence", "faith", "arcane",
)


def _db_url(category, name):
    try:
        row = next(
            item for item in _err_site_catalog(category)
            if _name_key(item.get("name")) == _name_key(name)
        )
    except Exception:
        row = None
    if row and row.get("route_key"):
        return (
            "https://questlog.casual-heroes.com/soulslike/database/"
            "elden-ring-reforged/"
            + quote(str(category), safe="") + "/"
            + quote(str(row["route_key"]), safe="") + "/"
        )
    return (
        "https://questlog.casual-heroes.com/soulslike/database/"
        + quote(str(category), safe="") + "/" + quote(str(name), safe="")
        + "/?game=err"
    )


def _section(status, recommendations=None, *, candidates=None, evidence=None,
             limitations=None, missing_evidence=None, **extra):
    if status not in SECTION_STATUSES:
        raise ValueError("Invalid build-audit section status")
    return {
        "status": status,
        "recommendations": recommendations or [],
        "candidates": candidates or [],
        "evidence": evidence or [],
        "limitations": limitations or [],
        "missing_evidence": missing_evidence or [],
        **extra,
    }


def _name_key(value):
    return " ".join(str(value or "").replace("’", "'").casefold().split())


@lru_cache(maxsize=16)
def _err_site_catalog(entity_type):
    """Return the same release-pinned ERR rows that power the public site."""
    from app.questlog_web.views_er_err_catalog import catalog_rows

    return tuple(deepcopy(row) for row in catalog_rows("err", entity_type))


@lru_cache(maxsize=1)
def _err_conditional_catalogs():
    """Load site-owned Curio and Runeforging contracts used by the builder."""
    from sqlalchemy import text

    from app.db import get_db_session

    with get_db_session() as db:
        curios = db.execute(text(
            "SELECT name, trigger_condition, effect_rank1, effect_rank2, "
            "effect_rank3, acquisition_detail FROM sl_err_curios "
            "WHERE section='curio' ORDER BY name"
        )).mappings().all()
        runes = db.execute(text(
            "SELECT name, rune_type, effect, max_forge_level, ng_plus_only "
            "FROM sl_err_binding_runes ORDER BY rune_type, name"
        )).mappings().all()
    return {
        "curios": [dict(row) for row in curios],
        "runes": [dict(row) for row in runes],
    }


@lru_cache(maxsize=1)
def _talisman_accessory_groups():
    """Return regulation-defined mutually exclusive talisman families."""
    result = {}
    for row in category_payload("err", "talisman").get("rows") or []:
        name = _name_key(row.get("name"))
        if not name:
            continue
        group = int((row.get("fields") or {}).get("accessoryGroup") or 0)
        result[name] = {
            "regulation_id": row.get("id"),
            "accessory_group": group,
        }
    return result


def _modifier_metrics(modifiers):
    modifiers = modifiers or {}
    stats = modifiers.get("statFlat") or {}
    attack = modifiers.get("attack") or {}
    return {
        "hp_multiplier": float(modifiers.get("hp") or 1),
        "fp_multiplier": float(modifiers.get("fp") or 1),
        "stamina_multiplier": float(modifiers.get("stamina") or 1),
        "equip_load_multiplier": float(
            modifiers.get("eqload") or modifiers.get("equip_load_mult") or 1
        ),
        "stat_delta": {key: int(value) for key, value in stats.items()},
        "attack_multipliers": deepcopy(attack),
        "conditional": any(
            key in modifiers for key in (
                "physicalEquipScaling", "elementalEquipScaling",
            )
        ),
    }


def _stats_section(analysis, constraints):
    calculated = analysis["calculated"]
    base = calculated.get("base_stats") or {}
    effective = calculated.get("effective_stats") or {}
    deltas = calculated.get("stat_modifiers") or {}
    observations = []
    for stat in _STAT_KEYS:
        if deltas.get(stat):
            observations.append({
                "stat": stat,
                "base": base.get(stat),
                "effective": effective.get(stat),
                "modifier": deltas[stat],
            })
    return _section(
        "complete",
        observations,
        evidence=[{
            "calculator": "QuestLog saved-build analysis",
            "canonical_rune_level": calculated.get("level"),
            "minimum_level_from_base_stats": calculated.get("minimum_level"),
        }],
        limitations=[
            "No respec is asserted without comparing a complete loadout and "
            "its requirements.",
        ],
        current={
            "canonical_rune_level": calculated.get("level"),
            "base_stats": deepcopy(base),
            "effective_stats": deepcopy(effective),
            "stat_modifiers": deepcopy(deltas),
            "resources": deepcopy(calculated.get("resources") or {}),
        },
        preserve_rune_level=bool(constraints.get("preserve_rune_level", True)),
    )


def _weapon_sections(analysis, objectives, affinity, wield_mode, constraints):
    lanes = []
    for objective in objectives:
        lane = {"survivability": "lightweight"}.get(objective, objective)
        if lane not in {"sheet_ar", "madness", "status", "lightweight", "casting", "stance"}:
            continue
        if lane not in lanes:
            lanes.append(lane)
    if not lanes:
        lanes = ["sheet_ar"]
    rankings = {}
    for lane in lanes:
        rankings[lane] = weapon_rankings(
            analysis,
            affinity=affinity,
            wield_mode=wield_mode,
            weapon_scope="casting" if lane == "casting" else "melee",
            objective=lane,
            include_unusable=not constraints.get("requirements_met", True),
            limit=5,
        )
    recommendations = []
    for lane, result in rankings.items():
        weapons = {row["candidate_id"]: row for row in result["weapons"]}
        for rank, pair in enumerate(result["results"], 1):
            left = weapons[pair["left_weapon_id"]]
            right = weapons.get(pair["right_weapon_id"])
            recommendations.append({
                "objective": lane,
                "rank": rank,
                "left": left,
                "right": right,
                "metrics": pair["metrics"],
                "compatibility": pair["compatibility"],
            })
    return _section(
        "complete", recommendations,
        evidence=[{
            "calculator": "QuestLog ERR weapon optimizer",
            "ranking_lanes": lanes,
            "affinity": affinity,
            "wield_mode": wield_mode,
        }],
        limitations=[
            "Stance is move-specific and requires an attack selection.",
            "Conditional effects remain separate from sheet AR.",
        ],
        objective_results={
            key: {
                "candidate_weapon_count": value["candidate_weapon_count"],
                "compatible_pairing_count": value["page"]["total"],
                "result_digest": value["result_digest"],
            }
            for key, value in rankings.items()
        },
    ), rankings


def _skills_section(weapon_section, affinity):
    weapon_types = {
        side["weapon_type"]
        for row in weapon_section["recommendations"]
        for side in (row.get("left"), row.get("right"))
        if side
    }
    compatible = []
    for _key, (name, values) in _aow_regulation_entries("err").items():
        if affinity not in values.get("allowed_affinities", []):
            continue
        overlap = sorted(
            weapon_types & set(values.get("compatible_weapon_types") or [])
        )
        if not overlap:
            continue
        compatible.append({
            "name": name,
            "native_affinity": values.get("affinity"),
            "allowed_affinities": values.get("allowed_affinities") or [],
            "compatible_recommended_weapon_types": overlap,
            "enkindling_variant_count": len(
                values.get("enkindling_variants") or []
            ),
            "fp_cost": values.get("fp_cost"),
            "fp_costs": deepcopy(values.get("fp_costs") or []),
            "stamina_cost": values.get("stamina_cost"),
            "stamina_costs": deepcopy(values.get("stamina_costs") or []),
            "database_url": _db_url("ashes", name),
        })
    compatible.sort(key=lambda row: row["name"].casefold())
    return _section(
        "complete", candidates=compatible,
        evidence=[{
            "source": "EquipParamGem and SwordArtsParam compatibility",
            "compatible_count": len(compatible),
        }],
        limitations=[
            "Compatibility is verified for the recommended weapon types. "
            "These are candidates, not objective-ranked recommendations.",
            "A selected skill move and target context are required for damage "
            "or stance ranking.",
        ],
        recommended_weapon_types=sorted(weapon_types),
    )


def _affinities_section(affinity, objectives):
    try:
        rows = list(_err_site_catalog("affinities"))
    except Exception as exc:
        return _section(
            "insufficient_data",
            missing_evidence=["The release-pinned affinity catalog could not be loaded."],
            limitations=[f"Catalog load failed: {type(exc).__name__}."],
        )
    selected_key = _name_key(affinity)
    selected = next(
        (deepcopy(row) for row in rows if _name_key(row.get("name")) == selected_key),
        None,
    )
    if selected is None:
        return _section(
            "insufficient_data", candidates=rows,
            missing_evidence=[f"Unknown ERR affinity: {affinity}."],
            evidence=[{"catalog_count": len(rows)}],
        )
    for row in rows:
        row["database_url"] = _db_url("affinities", row.get("name"))
    selected["database_url"] = _db_url("affinities", selected.get("name"))
    return _section(
        "complete", candidates=rows,
        evidence=[{
            "catalog_count": len(rows),
            "selected_affinity": selected.get("name"),
            "objectives": list(objectives),
        }],
        limitations=[
            "Affinity-wide effects remain separate from weapon-specific AR, "
            "status, and compatibility calculations.",
        ],
        selected=selected,
    )


def _armor_score(item, objective):
    defense = sum(float(value or 0) for value in (item.get("defense") or {}).values())
    resistance = sum(float(value or 0) for value in (item.get("resistances") or {}).values())
    poise = float(item.get("poise") or 0)
    weight = float(item.get("weight") or 0)
    if objective == "lightweight":
        return -weight
    if objective == "stance":
        return poise
    return defense + resistance / 100.0 + poise / 4.0


def _armor_combinations(regulation, analysis, objectives, constraints):
    armor = regulation.get("armor") or {}
    site_catalog_loaded = True
    try:
        site_armor = _err_site_catalog("armor")
    except Exception:
        site_catalog_loaded = False
        site_armor = ()
    if site_armor:
        armor = {
            row["name"]: {
                "regulation_id": row.get("regulation_id"),
                "type": row.get("type"),
                "weight": row.get("weight") or 0,
                "poise": row.get("poise") or 0,
                "poise_rate": row.get("poise_rate"),
                "defense": deepcopy(row.get("defense") or {}),
                "resistances": deepcopy(row.get("resistances") or {}),
                "passive": deepcopy(row.get("passive") or {}),
                "route_key": row.get("route_key"),
            }
            for row in site_armor if row.get("name") and row.get("type")
        }
    by_slot = {slot: [] for slot in ("helm", "chest", "gauntlet", "leg")}
    for name, item in armor.items():
        if item.get("type") in by_slot:
            by_slot[item["type"]].append((name, item))
    equip = analysis["calculated"].get("equip_load") or {}
    current_pieces = analysis["calculated"].get("defenses", {}).get("pieces") or []
    fixed_weight = max(
        0.0,
        float(equip.get("equipped_weight") or 0)
        - sum(float(row.get("weight") or 0) for row in current_pieces),
    )
    roll = constraints.get("roll_type") or "medium"
    ratio = {"light": 0.299, "medium": 0.699, "heavy": 0.999, "any": 10}.get(roll)
    maximum = float(equip.get("maximum") or 0)
    armor_capacity = max(0, int(((maximum * ratio) - fixed_weight) * 10))
    lanes = [lane for lane in objectives if lane in {"stance", "survivability", "lightweight"}]
    if not lanes:
        lanes = ["survivability"]
    recommendations = []
    for objective in lanes:
        states = {0: (0.0, [])}
        for slot in by_slot:
            updated = {}
            for used, (score, pieces) in states.items():
                for name, item in by_slot[slot]:
                    next_weight = used + int(round(float(item.get("weight") or 0) * 10))
                    if next_weight > armor_capacity:
                        continue
                    candidate = (score + _armor_score(item, objective), pieces + [(name, item)])
                    if next_weight not in updated or candidate[0] > updated[next_weight][0]:
                        updated[next_weight] = candidate
            states = updated
        ranked = sorted(states.items(), key=lambda row: (-row[1][0], row[0]))[:5]
        for rank, (weight_units, (score, pieces)) in enumerate(ranked, 1):
            recommendations.append({
                "objective": objective,
                "rank": rank,
                "score": round(score, 6),
                "armor_weight": weight_units / 10,
                "total_weight": round(fixed_weight + weight_units / 10, 3),
                "roll_type_constraint": roll,
                "pieces": [{
                    "slot": item["type"], "name": name,
                    "weight": item.get("weight"), "poise": item.get("poise"),
                    "defense": item.get("defense") or {},
                    "resistances": item.get("resistances") or {},
                    "passive": item.get("passive") or {},
                    "database_url": _db_url("armor", name),
                } for name, item in pieces],
            })
    return _section(
        "complete" if site_catalog_loaded else "insufficient_data",
        recommendations,
        evidence=[{
            "source": "all decoded ERR armor records",
            "record_count": len(armor),
            "site_catalog_reconciled": bool(site_armor),
            "fixed_non_armor_weight": round(fixed_weight, 3),
            "armor_weight_capacity": armor_capacity / 10,
        }],
        limitations=[
            "Objective scores are disclosed additive ordering metrics, not "
            "claims of universal combat superiority.",
            "Conditional armor passives are displayed but not activated.",
        ],
        missing_evidence=([] if site_catalog_loaded else [
            "The complete release-pinned armor catalog could not be loaded.",
        ]),
        score_contract={
            "survivability": "sum defenses + sum resistances/100 + poise/4",
            "stance": "poise",
            "lightweight": "lowest armor weight",
        },
    )


def _talisman_sections(regulation, objectives):
    contract = regulation.get("talisman_calculation_contract") or {}
    entries = contract.get("talismans") or {}
    family_index = _talisman_accessory_groups()
    rows = []
    rejected_conflicts = 0
    for names in combinations(entries, 4):
        groups = [
            family_index.get(_name_key(name), {}).get("accessory_group", 0)
            for name in names
        ]
        nonzero_groups = [group for group in groups if group]
        if len(nonzero_groups) != len(set(nonzero_groups)):
            rejected_conflicts += 1
            continue
        metrics = [_modifier_metrics(entries[name]) for name in names]
        combined = {
            "hp_multiplier": prod(row["hp_multiplier"] for row in metrics),
            "fp_multiplier": prod(row["fp_multiplier"] for row in metrics),
            "stamina_multiplier": prod(row["stamina_multiplier"] for row in metrics),
            "equip_load_multiplier": prod(row["equip_load_multiplier"] for row in metrics),
            "stat_delta": {
                stat: sum(row["stat_delta"].get(stat, 0) for row in metrics)
                for stat in _STAT_KEYS
            },
            "conditional_count": sum(bool(row["conditional"]) for row in metrics),
        }
        rows.append((names, combined))
    recommendations = []
    for objective in objectives:
        def key(row):
            values = row[1]
            stats = values["stat_delta"]
            if objective == "survivability":
                return (-values["hp_multiplier"], -values["stamina_multiplier"], -stats["vigor"])
            if objective == "lightweight":
                return (-values["equip_load_multiplier"], -stats["endurance"])
            if objective == "madness":
                return (-stats["arcane"], -stats["faith"], -stats["strength"])
            if objective == "casting":
                return (-sum(stats[s] for s in ("mind", "intelligence", "faith", "arcane")), -values["fp_multiplier"])
            return (-sum(stats[s] for s in ("strength", "dexterity", "intelligence", "faith", "arcane")),)
        for rank, (names, metrics) in enumerate(sorted(rows, key=key)[:5], 1):
            recommendations.append({
                "objective": objective, "rank": rank,
                "talismans": [{"name": name, "database_url": _db_url("talismans", name)} for name in names],
                "calculated_sheet_metrics": metrics,
                "accessory_groups": [
                    family_index.get(_name_key(name), {}) for name in names
                ],
            })
    site_catalog_loaded = True
    try:
        catalog_rows = list(_err_site_catalog("talismans"))
    except Exception:
        site_catalog_loaded = False
        catalog_rows = []
    calculated_names = {_name_key(name) for name in entries}
    descriptive_only = [{
        "name": row.get("name"),
        "effect": row.get("effect") or row.get("description") or "",
        "regulation_id": row.get("regulation_id"),
        "database_url": _db_url("talismans", row.get("name")),
    } for row in catalog_rows if _name_key(row.get("name")) not in calculated_names]
    status = (
        "complete" if recommendations and site_catalog_loaded
        else "insufficient_data"
    )
    return _section(
        status, recommendations,
        evidence=[{
            "calculation_ready_talismans": len(entries),
            "catalog_talismans": len(regulation.get("talismans") or {}),
            "site_catalog_talismans": len(catalog_rows),
            "evaluated_four_talisman_combinations": len(rows),
            "rejected_family_conflicts": rejected_conflicts,
            "conflict_source": "EquipParamAccessory.accessoryGroup",
            "contract_version": contract.get("regulation_version"),
        }],
        missing_evidence=(
            ([] if recommendations else [
                "No conflict-valid four-talisman combination could be calculated.",
            ]) + ([] if site_catalog_loaded else [
                "The complete release-pinned talisman catalog could not be loaded.",
            ])
        ),
        limitations=[
            "Numeric rankings use calculation-ready talismans only. Conditional "
            "catalog effects remain visible but are not activated without their "
            "target state.",
        ],
        excluded_from_numeric_ranking=descriptive_only,
    )


def _rune_stat_delta(effect, copies):
    match = re.search(
        r"\+(\d+)\s+(?:\([^)]+\)\s+)?"
        r"(vigor|mind|endurance|strength|dexterity|intelligence|faith|arcane)\s*$",
        str(effect or ""), re.IGNORECASE,
    )
    if not match or copies <= 0:
        return {}
    return {match.group(2).casefold(): int(match.group(1)) * copies}


def _runeforging_metrics(effect):
    """Decode the exact maximum-forge value displayed by the ERR catalog."""
    text = str(effect or "")
    lower = text.casefold()
    metrics = {"verified": "unverified" not in lower}
    multiplier = re.search(r"\(x([0-9]+(?:\.[0-9]+)?)\)", text, re.I)
    flat = re.search(r"\(\+([0-9]+(?:\.[0-9]+)?)\)", text, re.I)
    value = float(multiplier.group(1)) if multiplier else None
    flat_value = float(flat.group(1)) if flat else None
    labels = {
        "attack power": "attack_multiplier",
        "damage taken": "incoming_damage_multiplier",
        "max hp": "hp_multiplier",
        "max fp": "fp_multiplier",
        "max stamina": "stamina_multiplier",
        "equip load": "equip_load_multiplier",
        "poise": "poise_multiplier",
        "fp cost of spells": "spell_fp_cost_multiplier",
        "fp cost of skills": "skill_fp_cost_multiplier",
        "stamina cost of blocks": "block_stamina_cost_multiplier",
        "stamina cost": "stamina_cost_multiplier",
        "status buildup received": "incoming_status_multiplier",
        "common buff duration": "buff_duration_multiplier",
        "rune gain": "rune_gain_multiplier",
        "movement speed": "movement_speed_multiplier",
    }
    if value is not None:
        for label, key in labels.items():
            if label in lower:
                metrics[key] = value
    flat_labels = {
        "immunity": "immunity_flat", "vitality": "vitality_flat",
        "concentration": "focus_flat", "robustness": "robustness_flat",
        "stamina regen": "stamina_regen_flat", "cast speed": "cast_speed_flat",
        "item discovery": "item_discovery_flat",
    }
    if flat_value is not None:
        for label, key in flat_labels.items():
            if label in lower:
                metrics[key] = flat_value
    return metrics


def _runeforging_score(metrics, stats, objective):
    if not metrics.get("verified", True):
        return 0.0
    if objective == "survivability":
        return (
            (1 - float(metrics.get("incoming_damage_multiplier", 1))) * 100
            + (float(metrics.get("hp_multiplier", 1)) - 1) * 100
            + (float(metrics.get("stamina_multiplier", 1)) - 1) * 50
            + float(metrics.get("immunity_flat", 0)) / 10
            + float(metrics.get("robustness_flat", 0)) / 10
            + stats.get("vigor", 0) + stats.get("endurance", 0)
        )
    if objective == "lightweight":
        return (
            (float(metrics.get("equip_load_multiplier", 1)) - 1) * 100
            + float(metrics.get("stamina_regen_flat", 0)) / 10
            + stats.get("endurance", 0)
        )
    if objective == "casting":
        return (
            (1 - float(metrics.get("spell_fp_cost_multiplier", 1))) * 100
            + (float(metrics.get("fp_multiplier", 1)) - 1) * 100
            + float(metrics.get("cast_speed_flat", 0)) / 10
            + sum(stats.get(key, 0) for key in (
                "mind", "intelligence", "faith", "arcane",
            ))
        )
    if objective in {"madness", "status"}:
        return (
            stats.get("arcane", 0) + stats.get("faith", 0)
            + (1 - float(metrics.get("incoming_status_multiplier", 1))) * 25
        )
    return (
        (float(metrics.get("attack_multiplier", 1)) - 1) * 100
        + sum(stats.get(key, 0) for key in (
            "strength", "dexterity", "intelligence", "faith", "arcane",
        ))
    )


def _runes_section(regulation, snapshot, objectives):
    contract = regulation.get("binding_rune_calculation_contract") or {}
    definitions = {}
    for name, data in (contract.get("runes") or {}).items():
        definitions[name] = {
            "name": name,
            "resource": data.get("resource"),
            "multipliers_by_copies": data.get("multipliers_by_copies") or [],
            "maximum_copies": max(0, len(data.get("multipliers_by_copies") or []) - 1),
            "database_url": _db_url("runeforging", name),
        }
    catalog_loaded = True
    try:
        catalog = list(_err_site_catalog("runeforging"))
    except Exception:
        try:
            catalog = _err_conditional_catalogs()["runes"]
        except Exception:
            catalog_loaded = False
            catalog = []
    for row in catalog:
        name = str(row.get("name") or "")
        definitions[name] = {
            **definitions.get(name, {}),
            **deepcopy(row),
            "name": name,
            "maximum_copies": int(
                row.get("max_forge_level")
                or definitions.get(name, {}).get("maximum_copies") or 0
            ),
            "database_url": _db_url("runeforging", name),
            "rune_category": row.get("rune_category") or row.get("rune_type"),
            "great_rune": row.get("great_rune") or "",
            "cost_pieces": row.get("cost_pieces"),
        }

    inventory = snapshot.get("rune_inventory") or []
    if isinstance(inventory, str):
        try:
            inventory = json.loads(inventory)
        except (TypeError, ValueError, json.JSONDecodeError):
            inventory = []
    selected = []
    for item in inventory if isinstance(inventory, list) else []:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name") or "")
        definition = definitions.get(name, {})
        maximum = int(
            definition.get("maximum_copies") or item.get("max_copies") or 10
        )
        copies = max(0, min(int(item.get("copies") or 0), maximum))
        levels = definition.get("multipliers_by_copies") or []
        resource = definition.get("resource")
        selected.append({
            "name": name,
            "copies": copies,
            "maximum_copies": maximum,
            "effect": item.get("effect") or definition.get("effect") or "",
            "resource": resource,
            "resource_multiplier": (
                levels[min(copies, len(levels) - 1)] if resource and levels else None
            ),
            "stat_delta": _rune_stat_delta(
                item.get("effect") or definition.get("effect"), copies,
            ),
            "database_url": _db_url("goods", name),
        })

    candidates = []
    for objective in objectives:
        scored = []
        for row in definitions.values():
            effect = str(row.get("effect") or "")
            maximum = int(row.get("maximum_copies") or 0)
            stats = _rune_stat_delta(effect, maximum)
            metrics = _runeforging_metrics(effect)
            resource = row.get("resource")
            levels = row.get("multipliers_by_copies") or []
            multiplier = levels[-1] if levels else 1.0
            structured_score = _runeforging_score(metrics, stats, objective)
            if structured_score:
                score = structured_score
            elif objective == "survivability":
                score = (
                    (multiplier - 1) * 100
                    if resource in {"hp", "stamina"}
                    else stats.get("vigor", 0) + stats.get("endurance", 0)
                )
            elif objective == "lightweight":
                score = (
                    (multiplier - 1) * 100
                    if resource == "eqload" else stats.get("endurance", 0)
                )
            elif objective == "casting":
                score = (
                    (multiplier - 1) * 100
                    if resource == "fp"
                    else sum(stats.get(key, 0) for key in (
                        "mind", "intelligence", "faith", "arcane",
                    ))
                )
            elif objective in {"madness", "status"}:
                score = stats.get("arcane", 0) + stats.get("faith", 0)
            else:
                score = sum(stats.get(key, 0) for key in (
                    "strength", "dexterity", "intelligence", "faith", "arcane",
                ))
            if score > 0:
                scored.append((score, row, stats, multiplier))
        scored.sort(key=lambda value: (
            -value[0], str(value[1].get("name")).casefold(),
        ))
        for rank, (score, row, stats, multiplier) in enumerate(scored[:5], 1):
            candidates.append({
                "objective": objective, "rank": rank,
                "name": row.get("name"), "effect": row.get("effect") or "",
                "maximum_copies": row.get("maximum_copies"),
                "resource": row.get("resource"),
                "maximum_resource_multiplier": multiplier if row.get("resource") else None,
                "maximum_stat_delta": stats,
                "maximum_effect_metrics": metrics,
                "objective_score": round(score, 6),
                "database_url": row.get("database_url"),
            })
    return _section(
        "complete" if catalog_loaded else "insufficient_data", candidates,
        evidence=[{
            "binding_rune_contract_version": contract.get("regulation_version"),
            "stacking_rule": contract.get("stacking_rule"),
            "catalog_count": len(definitions),
            "verified_numeric_or_text_contract_count": sum(
                bool(row.get("effect")) for row in definitions.values()
            ),
        }],
        limitations=[
            "Only selected Binding Rune copies are folded into build-sheet values.",
            "Great Runes are a separate choice system and are not inferred "
            "from Binding Rune inventory.",
        ],
        missing_evidence=([] if catalog_loaded else [
            "The complete Runeforging catalog could not be loaded.",
        ]),
        selected=selected,
        deterministic_scope="binding_runes_and_runeforging",
    )


def _tear_pair_metrics(pair):
    modifier_rows = [row.get("modifiers") or {} for row in pair]
    metrics = [_modifier_metrics(modifiers) for modifiers in modifier_rows]
    stats = {
        stat: sum(value["stat_delta"].get(stat, 0) for value in metrics)
        for stat in _STAT_KEYS
    }
    attack = {}
    for modifiers in modifier_rows:
        for channel, multiplier in (modifiers.get("attackPve") or {}).items():
            attack[str(channel)] = attack.get(str(channel), 1.0) * float(multiplier)
    return {
        "stat_delta": stats,
        "hp_multiplier": prod(row["hp_multiplier"] for row in metrics),
        "fp_multiplier": prod(row["fp_multiplier"] for row in metrics),
        "stamina_multiplier": prod(row["stamina_multiplier"] for row in metrics),
        "equip_load_multiplier": prod(
            row["equip_load_multiplier"] for row in metrics
        ),
        "attack_pve_multipliers": attack,
        "incoming_damage_pve_multiplier": prod(
            float(row.get("incomingDamagePve") or 1.0)
            for row in modifier_rows
        ),
        "poise_damage_multiplier": prod(
            float(row.get("poiseMult") or 1.0) for row in modifier_rows
        ),
        "stamina_damage_multiplier": prod(
            float(row.get("staminaDamageMult") or 1.0)
            for row in modifier_rows
        ),
        "stamina_recovery_flat": sum(
            float(row.get("staminaRecoveryFlat") or 0)
            for row in modifier_rows
        ),
        "hp_regen_flat": sum(
            float(row.get("hpRegenFlat") or 0) for row in modifier_rows
        ),
        "hp_regen_percent": sum(
            float(row.get("hpRegenPercent") or 0) for row in modifier_rows
        ),
        "fp_consumption_rates": {
            action: prod(
                float((row.get("fpConsumptionRates") or {}).get(action, 1.0))
                for row in modifier_rows
            )
            for action in ("sorcery", "incantation", "skill", "item")
        },
    }


def _tear_objective_score(metrics, objective):
    stats = metrics["stat_delta"]
    if objective in {"madness", "status"}:
        return stats.get("arcane", 0) * 10 + stats.get("faith", 0)
    if objective == "stance":
        return (
            (metrics["poise_damage_multiplier"] - 1) * 100
            + (metrics["stamina_damage_multiplier"] - 1) * 100
        )
    if objective == "survivability":
        return (
            (1 - metrics["incoming_damage_pve_multiplier"]) * 100
            + (metrics["hp_multiplier"] - 1) * 100
            + (metrics["stamina_multiplier"] - 1) * 50
            + metrics["hp_regen_flat"]
            + metrics["hp_regen_percent"] * 100
            + stats.get("vigor", 0)
        )
    if objective == "lightweight":
        return (
            (metrics["equip_load_multiplier"] - 1) * 100
            + metrics["stamina_recovery_flat"]
            + (metrics["stamina_multiplier"] - 1) * 100
            + stats.get("endurance", 0)
        )
    if objective == "casting":
        consumption = min(
            metrics["fp_consumption_rates"]["sorcery"],
            metrics["fp_consumption_rates"]["incantation"],
        )
        return (
            (metrics["fp_multiplier"] - 1) * 100
            + (1 - consumption) * 100
            + sum(stats.get(key, 0) for key in (
                "mind", "intelligence", "faith", "arcane",
            ))
        )
    return (
        max(metrics["attack_pve_multipliers"].values(), default=1.0) - 1
    ) * 100 + sum(stats.get(key, 0) for key in (
        "strength", "dexterity", "intelligence", "faith", "arcane",
    ))


def _tears_section(regulation, snapshot, objectives, active=False):
    tears = deepcopy(regulation.get("crystal_tears") or {})
    site_catalog_loaded = True
    try:
        site_tears = _err_site_catalog("tears")
    except Exception:
        site_catalog_loaded = False
        site_tears = ()
    by_id = {
        row.get("regulation_id"): name for name, row in tears.items()
        if row.get("regulation_id") is not None
    }
    for row in site_tears:
        name = row.get("name")
        if not name:
            continue
        stale_name = by_id.get(row.get("regulation_id"))
        current = deepcopy(tears.pop(stale_name, {})) if stale_name else {}
        tears[name] = {**current, **deepcopy(row)}
    ready = {name: row for name, row in tears.items() if row.get("calculation_ready")}
    recommendations = []
    for objective in objectives:
        ranked = []
        for left, right in combinations(ready, 2):
            pair = (ready[left], ready[right])
            metrics = _tear_pair_metrics(pair)
            score = _tear_objective_score(metrics, objective)
            ranked.append((score, left, right, metrics))
        ranked.sort(key=lambda row: (-row[0], row[1].casefold(), row[2].casefold()))
        for rank, (score, left, right, metrics) in enumerate(ranked[:5], 1):
            recommendations.append({
                "objective": objective, "rank": rank,
                "tears": [{
                    "name": name,
                    "duration_seconds": ready[name].get("duration_seconds"),
                    "effects": ready[name].get("regulation_effects") or [],
                    "database_url": _db_url("tears", name),
                } for name in (left, right)],
                "calculated_active_metrics": metrics,
                "objective_score": round(score, 6),
            })
    selected_names = [
        str(snapshot.get("tear_1_name") or ""),
        str(snapshot.get("tear_2_name") or ""),
    ]
    selected = [{
        "name": name,
        "calculation_ready": bool(ready.get(name)),
        "effects": deepcopy(
            (tears.get(name) or {}).get("regulation_effects") or []
        ),
        "modifiers": deepcopy((tears.get(name) or {}).get("modifiers") or {}),
        "duration_seconds": (tears.get(name) or {}).get("duration_seconds"),
        "activation": "active" if active else "prepared_not_active",
    } for name in selected_names if name]
    excluded = [{
        "name": name,
        "reason": (
            "No deterministic arithmetic is exposed; retained as descriptive "
            "evidence only."
        ),
    } for name, row in tears.items() if not row.get("calculation_ready")]
    return _section(
        "complete" if site_catalog_loaded else "insufficient_data",
        recommendations,
        evidence=[{
            "catalog_count": len(tears),
            "site_catalog_reconciled": bool(site_tears),
            "deterministic_candidate_count": len(ready),
            "descriptive_only_count": len(excluded),
        }],
        limitations=[
            "Recommendations contain only deterministic Tears; descriptive-only "
            "Tears are not scored.",
            "Prepared Tears affect calculated totals only when Physick activation "
            "is explicitly requested.",
        ],
        missing_evidence=([] if site_catalog_loaded else [
            "The complete release-pinned Crystal Tear catalog could not be loaded.",
        ]),
        selected=selected,
        excluded_from_calculation=excluded,
    )


def _enkindling_effect_score(effect, objective):
    effect = effect or {}
    effect_type = effect.get("type")
    stats = deepcopy(effect.get("stats") or {})
    if effect_type == "stat_flat" and effect.get("stat"):
        stats[effect["stat"]] = float(effect.get("value") or 0)
    if objective in {"madness", "status"}:
        return float(stats.get("arcane") or 0)
    if objective == "casting":
        score = sum(float(stats.get(key) or 0) for key in (
            "mind", "intelligence", "faith", "arcane",
        ))
        if effect_type == "fp_mult":
            score += max(0.0, float(effect.get("value") or 1) - 1) * 100
        if effect_type == "damage_mult" and effect.get("damage_type") == "spell_all":
            score += max(0.0, float(effect.get("value") or 1) - 1) * 200
        return score
    if objective in {"survivability", "lightweight"}:
        score = sum(float(stats.get(key) or 0) for key in ("vigor", "endurance"))
        if effect_type in {"hp_mult", "stamina_mult", "equip_load_mult"}:
            score += max(0.0, float(effect.get("value") or 1) - 1) * 100
        return score
    if objective == "sheet_ar":
        score = sum(float(stats.get(key) or 0) for key in (
            "strength", "dexterity", "intelligence", "faith", "arcane",
        ))
        if effect_type == "damage_mult":
            score += max(0.0, float(effect.get("value") or 1) - 1) * 100
        return score
    return 0.0


def _enkindling_section(regulation, skills_section, affinity, objectives):
    contract = regulation.get("enkindling") or {}
    procs = regulation.get("enkindling_damage_proc_contract") or {}
    sheet_effects = []
    for name, tiers in (contract.get("affixes") or {}).items():
        for star, effect in tiers.items():
            sheet_effects.append({
                "name": name, "star": int(star), "effect": deepcopy(effect),
                "database_url": _db_url("enkindling", name),
            })
    sheet_effects.sort(key=lambda row: (row["name"].casefold(), row["star"]))
    effect_index = {
        (row["name"].casefold(), row["star"]): row for row in sheet_effects
    }
    compatible_types = set(
        (skills_section or {}).get("recommended_weapon_types") or []
    )
    grouped = {}
    for _key, (ash_name, values) in _aow_regulation_entries("err").items():
        if affinity not in values.get("allowed_affinities", []):
            continue
        if not compatible_types.intersection(
            values.get("compatible_weapon_types") or []
        ):
            continue
        for variant in values.get("enkindling_variants") or []:
            key = (
                variant.get("affix"), variant.get("rarity_star"),
                variant.get("affinity"), variant.get("rarity"),
            )
            row = grouped.setdefault(key, {
                "affix": variant.get("affix"),
                "rarity": variant.get("rarity"),
                "rarity_star": variant.get("rarity_star"),
                "resulting_affinity": variant.get("affinity"),
                "compatible_ashes_of_war": set(),
                "compatible_weapon_types": set(),
                "regulation_ids": set(),
            })
            row["compatible_ashes_of_war"].add(ash_name)
            row["compatible_weapon_types"].update(
                compatible_types.intersection(
                    variant.get("compatible_weapon_types") or []
                )
            )
            if variant.get("regulation_id") is not None:
                row["regulation_ids"].add(variant["regulation_id"])
    compatible = []
    for key, row in grouped.items():
        effect = effect_index.get((
            str(row["affix"] or "").casefold(), int(row["rarity_star"] or 0),
        ))
        compatible.append({
            **row,
            "compatible_ashes_of_war": sorted(row["compatible_ashes_of_war"]),
            "compatible_weapon_types": sorted(row["compatible_weapon_types"]),
            "regulation_ids": sorted(row["regulation_ids"]),
            "sheet_effect": deepcopy((effect or {}).get("effect")),
        })
    compatible.sort(key=lambda row: (
        str(row["affix"]).casefold(), int(row["rarity_star"] or 0),
        str(row["resulting_affinity"]).casefold(),
    ))
    recommendations = []
    unsupported_objectives = []
    for objective in objectives:
        scored = [
            (_enkindling_effect_score(row.get("sheet_effect"), objective), row)
            for row in compatible
        ]
        scored = [row for row in scored if row[0] > 0]
        if not scored:
            unsupported_objectives.append(objective)
            continue
        scored.sort(key=lambda value: (
            -value[0], str(value[1]["affix"]).casefold(),
            -int(value[1]["rarity_star"] or 0),
        ))
        for rank, (score, row) in enumerate(scored[:5], 1):
            recommendations.append({
                **deepcopy(row), "objective": objective, "rank": rank,
                "objective_score": round(score, 6),
            })
    site_catalog_loaded = True
    try:
        catalog_affixes = list(_err_site_catalog("enkindling"))
    except Exception:
        site_catalog_loaded = False
        catalog_affixes = []
    contract_names = {_name_key(name) for name in (contract.get("affixes") or {})}
    conditional_only_affixes = [
        row.get("name") for row in catalog_affixes
        if _name_key(row.get("name")) not in contract_names
    ]
    return _section(
        "complete" if site_catalog_loaded else "insufficient_data",
        recommendations,
        evidence=[{
            "sheet_effect_count": len(sheet_effects),
            "compatible_ash_variant_count": len(compatible),
            "resolved_damage_proc_count": len(procs.get("resolved_bonus_damage_procs") or []),
            "unresolved_damage_proc_count": len(procs.get("unresolved_bonus_damage_procs") or []),
            "proc_contract_version": procs.get("regulation_version"),
            "compatible_variant_count": len(compatible),
            "site_catalog_affix_count": len(catalog_affixes),
            "calculation_contract_affix_count": len(contract_names),
        }],
        limitations=[
            "Separate on-hit procs are not added to sheet AR.",
            "Conditional procs require their stated target state.",
        ],
        missing_evidence=([] if site_catalog_loaded else [
            "The complete release-pinned Enkindling catalog could not be loaded.",
        ]),
        resolved_damage_procs=deepcopy(procs.get("resolved_bonus_damage_procs") or []),
        unresolved_damage_procs=deepcopy(procs.get("unresolved_bonus_damage_procs") or []),
        sheet_effects=sheet_effects,
        catalog=deepcopy(catalog_affixes),
        unranked_objectives=unsupported_objectives,
        conditional_only_affixes=conditional_only_affixes,
    )


def _minor_fortune_numeric_effects(contract):
    source_ids = set(
        (contract.get("minor_fortune") or {}).get("source_speffect_ids") or []
    )
    wanted = {
        "physicsAttackPowerRate": "physical_attack_multiplier",
        "magicAttackPowerRate": "magic_attack_multiplier",
        "fireAttackPowerRate": "fire_attack_multiplier",
        "thunderAttackPowerRate": "lightning_attack_multiplier",
        "darkAttackPowerRate": "holy_attack_multiplier",
        "physicsDiffenceRate": "physical_defense_multiplier",
        "magicDiffenceRate": "magic_defense_multiplier",
        "fireDiffenceRate": "fire_defense_multiplier",
        "thunderDiffenceRate": "lightning_defense_multiplier",
        "darkDiffenceRate": "holy_defense_multiplier",
        "maxHpRate": "hp_multiplier",
        "maxStaminaRate": "stamina_multiplier",
        "haveSoulRate": "rune_gain_multiplier",
        "staminaAttackRate": "stamina_attack_multiplier",
        "saReceiveDamageRate": "stance_damage_received_multiplier",
        "registBloodChangeRate": "bleed_resistance_multiplier",
        "registFreezeChangeRate": "frost_resistance_multiplier",
        "registMadnessChangeRate": "madness_resistance_multiplier",
        "registPoizonChangeRate": "poison_resistance_multiplier",
        "registSleepChangeRate": "sleep_resistance_multiplier",
    }
    rows = []
    for row in category_payload("err", "sp_effect").get("rows") or []:
        if row.get("id") not in source_ids:
            continue
        fields = row.get("fields") or {}
        values = {
            public: float(fields[source])
            for source, public in wanted.items()
            if fields.get(source) is not None
        }
        rows.append({"sp_effect_id": row.get("id"), "values": values})
    unique_values = []
    for row in rows:
        if row["values"] not in unique_values:
            unique_values.append(row["values"])
    return {
        "calculation_scope": (
            (contract.get("minor_fortune") or {}).get("calculation_scope")
        ),
        "source_speffect_ids": [row["sp_effect_id"] for row in rows],
        "numeric_variants": unique_values,
    }


def _fortune_score(metrics, objective):
    stats = metrics["stat_delta"]
    if objective == "survivability":
        return (
            max(0.0, metrics["hp_multiplier"] - 1) * 100
            + max(0.0, metrics["stamina_multiplier"] - 1) * 100
            + stats.get("vigor", 0) + stats.get("endurance", 0)
        )
    if objective == "lightweight":
        return (
            max(0.0, metrics["equip_load_multiplier"] - 1) * 100
            + stats.get("endurance", 0)
        )
    if objective == "casting":
        return (
            max(0.0, metrics["fp_multiplier"] - 1) * 100
            + sum(stats.get(key, 0) for key in (
                "mind", "intelligence", "faith", "arcane",
            ))
        )
    if objective in {"madness", "status"}:
        return stats.get("arcane", 0) + stats.get("faith", 0)
    return sum(stats.get(key, 0) for key in (
        "strength", "dexterity", "intelligence", "faith", "arcane",
    ))


def _fortunes_section(regulation, snapshot, objectives):
    contract = regulation.get("fortune_calculation_contract") or {}
    rows = [{
        "name": name,
        "calculated_sheet_metrics": _modifier_metrics(modifiers),
        "database_url": _db_url("fortunes", name),
    } for name, modifiers in (contract.get("main_fortunes") or {}).items()]
    recommendations = []
    for objective in objectives:
        ranked = sorted(
            rows,
            key=lambda row: (
                -_fortune_score(row["calculated_sheet_metrics"], objective),
                row["name"].casefold(),
            ),
        )
        for rank, row in enumerate(ranked[:5], 1):
            recommendations.append({
                **deepcopy(row), "objective": objective, "rank": rank,
                "objective_score": round(
                    _fortune_score(row["calculated_sheet_metrics"], objective), 6,
                ),
            })
    minor_effects = _minor_fortune_numeric_effects(contract)
    site_catalog_loaded = True
    try:
        catalog = list(_err_site_catalog("fortunes"))
    except Exception:
        site_catalog_loaded = False
        catalog = []
    calculated_names = {_name_key(row["name"]) for row in rows}
    descriptive_only = [{
        **deepcopy(row),
        "database_url": _db_url("fortunes", row.get("name")),
    } for row in catalog if _name_key(row.get("name")) not in calculated_names]
    return _section(
        "complete" if site_catalog_loaded else "insufficient_data",
        recommendations,
        evidence=[{
            "main_fortune_count": len(rows),
            "site_catalog_count": len(catalog),
            "minor_fortune_speffect_count": len(
                minor_effects["source_speffect_ids"]
            ),
            "contract_version": contract.get("regulation_version"),
        }],
        limitations=[
            "Minor Fortune values are conditional and are not folded into "
            "permanent sheet totals.",
            "The selected Minor Fortune supplies the player-facing trigger; "
            "regulation rows supply the arithmetic.",
        ],
        missing_evidence=([] if site_catalog_loaded else [
            "The complete release-pinned Fortune catalog could not be loaded.",
        ]),
        current_major=snapshot.get("fortune_name") or None,
        current_minor=snapshot.get("minor_fortune_name") or None,
        conditional_minor_effects=minor_effects,
        conditional_or_descriptive_catalog_entries=descriptive_only,
    )


def _curio_relevance(effect, objective):
    text = str(effect or "").casefold()
    terms = {
        "madness": ("status", "buildup", "attributes"),
        "status": ("status", "buildup", "attributes"),
        "sheet_ar": ("damage", "action speed", "attributes"),
        "stance": ("poise damage", "stamina damage", "stagger"),
        "survivability": (
            "damage taken", "negation", "barrier", "hp", "i-frame", "resistance",
        ),
        "lightweight": (
            "movement speed", "stamina cost", "dodging", "action speed",
        ),
        "casting": ("fp", "cast speed", "spell", "attributes"),
    }.get(objective, ())
    return sum(1 for term in terms if term in text)


def _curios_section(snapshot, objectives):
    try:
        catalog = _err_conditional_catalogs()["curios"]
    except Exception as exc:
        return _section(
            "insufficient_data",
            current_selections=deepcopy(snapshot.get("curio_selections") or {}),
            missing_evidence=["The site Curio catalog could not be loaded."],
            limitations=[f"Catalog load failed: {type(exc).__name__}."],
        )
    selections = snapshot.get("curio_selections") or {}
    if isinstance(selections, str):
        try:
            selections = json.loads(selections)
        except (TypeError, ValueError, json.JSONDecodeError):
            selections = {}
    candidates = []
    active = None
    for row in catalog:
        choices = []
        for index, value in enumerate((
            row.get("effect_rank1"), row.get("effect_rank2"),
            row.get("effect_rank3"),
        )):
            if not value:
                continue
            title, separator, description = str(value).partition(":")
            choices.append({
                "effect_index": index,
                "name": title.strip(),
                "deterministic_effect": (
                    description.strip() if separator else title.strip()
                ),
            })
        item = {
            "name": row.get("name"), "trigger": row.get("trigger_condition") or "",
            "choices": choices, "acquisition": row.get("acquisition_detail") or "",
            "database_url": _db_url("curios", row.get("name")),
        }
        candidates.append(item)
        state = (
            selections.get(row.get("name"))
            if isinstance(selections, dict) else None
        )
        if isinstance(state, dict) and state.get("active"):
            index = (
                max(0, min(
                    int(state.get("effectIndex") or 0), len(choices) - 1,
                )) if choices else 0
            )
            active = {
                **deepcopy(item),
                "selected_effect": deepcopy(choices[index]) if choices else None,
                "activation": "conditional_on_trigger",
            }
    recommendations = []
    for objective in objectives:
        ranked = []
        for item in candidates:
            for choice in item["choices"]:
                score = _curio_relevance(choice["deterministic_effect"], objective)
                if score:
                    ranked.append((score, item, choice))
        ranked.sort(key=lambda value: (
            -value[0], str(value[1]["name"]).casefold(),
            value[2]["effect_index"],
        ))
        for rank, (score, item, choice) in enumerate(ranked[:5], 1):
            recommendations.append({
                "objective": objective, "rank": rank,
                "objective_relevance": score,
                "name": item["name"], "trigger": item["trigger"],
                "choice": deepcopy(choice), "database_url": item["database_url"],
            })
    return _section(
        "complete", recommendations,
        evidence=[{
            "curio_count": len(candidates),
            "choice_count": sum(len(row["choices"]) for row in candidates),
        }],
        limitations=[
            "Curio values are reported exactly under their trigger and duration; "
            "they are not treated as permanent sheet stats.",
            "Objective relevance is a deterministic shortlist, not a universal winner.",
        ],
        current_selection=active,
        candidates=candidates,
    )


def _spells_section(regulation, analysis, snapshot, equipment, objectives):
    raw_spells = equipment.get("spells") or snapshot.get("spells") or []
    if isinstance(raw_spells, str):
        try:
            import json
            raw_spells = json.loads(raw_spells)
        except (TypeError, ValueError):
            raw_spells = []
    names = [
        str(value.get("name") if isinstance(value, dict) else value).strip()
        for value in raw_spells if value
    ][:4]
    if not names:
        return _section(
            "not_applicable",
            evidence=[{"equipped_spell_count": 0}],
            limitations=["The selected build has no equipped spells to audit."],
        )
    catalyst = None
    for row in (equipment.get("weapons") or {}).values():
        name = str((row or {}).get("name") or "")
        affinity = str((row or {}).get("affinity") or "Standard")
        variants = (regulation.get("weapons") or {}).get(name) or {}
        variant = variants.get(affinity) or variants.get("Standard") or {}
        if variant.get("sorcery_tool") or variant.get("incantation_tool"):
            catalyst = {
                "name": name, "affinity": affinity,
                "upgrade_level": (row or {}).get("upgrade_level"),
            }
            break
    lanes = []
    mapping = {
        "casting": "damage_per_fp", "sheet_ar": "relative_power",
        "stance": "stance", "lightweight": "damage_per_slot",
    }
    for objective in objectives:
        lane = mapping.get(objective)
        if lane and lane not in lanes:
            lanes.append(lane)
    comparison_objectives = lanes or ["relative_power", "damage_per_fp"]
    valid_names = []
    rejected_spells = []
    seen = set()
    for requested in names:
        key = _name_key(requested)
        if key in seen:
            rejected_spells.append({
                "requested_name": requested,
                "code": "duplicate_saved_spell",
                "message": f"Duplicate saved ERR spell: {requested[:80]}.",
            })
            continue
        seen.add(key)
        try:
            resolved = compare_spells(
                analysis, [requested], catalyst=catalyst,
                objectives=comparison_objectives,
            )
        except BuildAnalysisError as error:
            rejected_spells.append({
                "requested_name": requested,
                "code": error.code,
                "message": error.message,
            })
            continue
        valid_names.append(resolved["spells"][0]["name"])

    comparison = None
    if valid_names:
        try:
            comparison = compare_spells(
                analysis, valid_names, catalyst=catalyst,
                objectives=comparison_objectives,
            )
        except BuildAnalysisError as error:
            rejected_spells.append({
                "requested_names": valid_names,
                "code": error.code,
                "message": error.message,
            })
            comparison = None
    def calculation_ready(row):
        if row.get("calculation_mode") != "conditional_effect_contract":
            return row.get("catalyst_scaling") is not None
        coating = (
            row.get("conditional_effect_contract") or {}
        ).get("weapon_coating") or {}
        if coating.get("faith_only_incantation_coefficient") is not None:
            return row.get("catalyst_scaling") is not None
        return True

    complete = bool(comparison) and not rejected_spells
    missing_evidence = [
        f"{row['requested_name']}: {row['message']}"
        for row in rejected_spells if row.get("requested_name")
    ]
    limitations = []
    if not catalyst:
        limitations.append(
            "No compatible catalyst is equipped. Motion values, requirements, "
            "costs, slots, stance, and conditional effects remain verified, but "
            "catalyst-scaled damage is not asserted."
        )
    elif comparison and any(
        not calculation_ready(row) for row in comparison["spells"]
    ):
        missing_evidence.append(
            "The equipped catalyst does not expose scaling for every resolved spell."
        )
    return _section(
        "complete" if complete else "insufficient_data",
        recommendations=[
            {"objective": objective, **rows[0]}
            for objective, rows in (
                (comparison or {}).get("objective_rankings") or {}
            ).items()
            if rows
        ],
        evidence=[{
            "catalog_spell_count": len(regulation.get("magic") or {}),
            "equipped_spell_count": len(names),
            "resolved_spell_count": len(valid_names),
            "rejected_spell_count": len(rejected_spells),
            "decoded_reference_chain": "Magic -> Bullet -> AtkParam_Pc",
            "catalyst": catalyst,
            "comparison_digest": (
                comparison.get("result_digest") if comparison else None
            ),
        }],
        missing_evidence=missing_evidence,
        limitations=limitations + ([
            (comparison.get("calculation_contract") or {}).get("reason")
        ] if comparison else []),
        rejected_spells=rejected_spells,
        comparison=comparison,
        build_relative_catalyst_scaling=bool(catalyst),
    )


def _catalysts_section(analysis):
    try:
        result = catalyst_rankings(analysis, limit=25)
    except BuildAnalysisError as error:
        return _section(
            "insufficient_data", missing_evidence=[error.message],
        )
    recommendations = result["results"]
    if not recommendations:
        return _section(
            "not_applicable",
            evidence=[{
                "candidate_count": result["candidate_count"],
                "calculator": "QuestLog ERR catalyst scaling",
            }],
            limitations=[
                "No compatible catalyst result exists for the current stats."
            ],
        )
    return _section(
        "complete", recommendations,
        evidence=[{
            "candidate_count": result["candidate_count"],
            "calculator": "QuestLog ERR catalyst scaling",
        }],
    )


def _compact_named_item(value):
    if not isinstance(value, dict):
        return value
    keys = (
        "name", "affinity", "weapon_type", "upgrade_level", "ar",
        "damage_breakdown", "status_buildup", "sorcery_scaling",
        "incantation_scaling", "requirements_met", "weight", "database_url",
        "slot", "poise", "duration_seconds",
    )
    return {key: deepcopy(value[key]) for key in keys if key in value}


def _compact_result(row):
    if not isinstance(row, dict):
        return row
    compact = {
        key: deepcopy(row[key]) for key in (
            "objective", "rank", "name", "score", "status", "metrics",
            "calculated_sheet_metrics", "stat_delta", "armor_weight",
            "total_weight", "roll_type_constraint",
        ) if key in row
    }
    for side in ("left", "right"):
        if row.get(side):
            compact[side] = _compact_named_item(row[side])
    for key in ("pieces", "talismans", "tears"):
        if row.get(key):
            compact[key] = [_compact_named_item(value) for value in row[key]]
    return compact


def _model_summary(result):
    """Compact, deterministic context for an AI turn; full evidence stays intact."""
    sections = {}
    for name, section in result["sections"].items():
        rows = section.get("recommendations") or section.get("candidates") or []
        sections[name] = {
            "status": section.get("status"),
            "top_results": [_compact_result(row) for row in rows[:3]],
            "missing_evidence": deepcopy(section.get("missing_evidence") or []),
            "limitations": deepcopy((section.get("limitations") or [])[:3]),
        }
    return {
        "schema": "questlog.build-audit-model-summary.v1",
        "build": deepcopy(result.get("build") or {}),
        "canonical_rune_level": result.get("canonical_rune_level"),
        "objectives": list(result.get("objectives") or []),
        "packages": [{
            "name": package.get("name"),
            "objective": package.get("objective"),
            "status": package.get("status"),
            "incomplete_sections": deepcopy(package.get("incomplete_sections") or []),
            "tradeoffs": deepcopy(package.get("tradeoffs") or []),
            "weapon_metrics": deepcopy(
                ((package.get("loadout") or {}).get("weapons") or {}).get("metrics")
            ),
        } for package in (result.get("packages") or [])[:5]],
        "sections": sections,
        "overall_winner": None,
    }


def build_audit(analysis, snapshot, equipment, *, objectives, affinity,
                wield_mode, sections, constraints):
    """Return one complete-status audit envelope without persisting changes."""
    if analysis.get("game_key") != "err":
        raise BuildAnalysisError(
            "unsupported_game", "Build audits currently support ERR only.",
        )
    regulation = _err_builder_regulation()
    result_sections = {}
    weapon_section = None
    skills_section = None
    rankings = {}
    if "stats" in sections:
        result_sections["stats"] = _stats_section(analysis, constraints)
    if {"weapons", "skills", "enkindlings"} & set(sections):
        weapon_section, rankings = _weapon_sections(
            analysis, objectives, affinity, wield_mode, constraints,
        )
        if "weapons" in sections:
            result_sections["weapons"] = weapon_section
    if "affinities" in sections:
        result_sections["affinities"] = _affinities_section(
            affinity, objectives,
        )
    if "skills" in sections:
        skills_section = _skills_section(weapon_section, affinity)
        result_sections["skills"] = skills_section
    if "armor" in sections:
        result_sections["armor"] = _armor_combinations(
            regulation, analysis, objectives, constraints,
        )
    if "talismans" in sections:
        result_sections["talismans"] = _talisman_sections(regulation, objectives)
    if "runes" in sections:
        result_sections["runes"] = _runes_section(regulation, snapshot, objectives)
    if "crystal_tears" in sections:
        result_sections["crystal_tears"] = _tears_section(
            regulation, snapshot, objectives,
            active=bool(constraints.get("physick_active", False)),
        )
    if "enkindlings" in sections:
        if skills_section is None:
            skills_section = _skills_section(weapon_section, affinity)
        result_sections["enkindlings"] = _enkindling_section(
            regulation, skills_section, affinity, objectives,
        )
    if "fortunes" in sections:
        result_sections["fortunes"] = _fortunes_section(
            regulation, snapshot, objectives,
        )
    if "curios" in sections:
        result_sections["curios"] = _curios_section(snapshot, objectives)
    if "spells" in sections:
        result_sections["spells"] = _spells_section(
            regulation, analysis, snapshot, equipment, objectives,
        )
    if "catalysts" in sections:
        result_sections["catalysts"] = _catalysts_section(analysis)

    packages = []
    for objective in objectives:
        lane = {"survivability": "lightweight"}.get(objective, objective)
        ranking = rankings.get(lane)
        weapon = None
        if ranking and ranking["results"]:
            index = {row["candidate_id"]: row for row in ranking["weapons"]}
            pair = ranking["results"][0]
            weapon = {
                "left": index[pair["left_weapon_id"]],
                "right": index.get(pair["right_weapon_id"]),
                "metrics": pair["metrics"],
            }
        selected = {}
        for key in ("armor", "talismans", "crystal_tears"):
            section = result_sections.get(key, {})
            rows = section.get("recommendations") or []
            selected[key] = (
                next((row for row in rows if row.get("objective") == objective), None)
                if section.get("status") == "complete" else None
            )
        incomplete = sorted(
            key for key, value in result_sections.items()
            if value.get("status") != "complete"
        )
        packages.append({
            "name": objective.replace("_", " ").title(),
            "objective": objective,
            "status": "partial" if any(
                result_sections.get(key, {}).get("status") == "insufficient_data"
                for key in result_sections
            ) else "complete",
            "loadout": {"weapons": weapon, **selected},
            "assumptions": [
                "Only explicitly calculated effects are active.",
                "No ownership or progression restriction was inferred.",
            ],
            "incomplete_sections": incomplete,
            "tradeoffs": [
                "This package is ranked for one named objective and is not a "
                "universal winner.",
            ],
        })

    result = {
        "schema": BUILD_AUDIT_SCHEMA,
        "release": err_release_identity(regulation),
        "build": deepcopy(analysis.get("build") or {}),
        "canonical_rune_level": analysis["calculated"].get("level"),
        "objectives": list(objectives),
        "constraints": deepcopy(constraints),
        "requested_sections": list(sections),
        "sections": result_sections,
        "all_requested_sections_resolved": (
            set(result_sections) == set(sections)
            and all(row.get("status") in SECTION_STATUSES for row in result_sections.values())
        ),
        "overall_winner": None,
        "packages": packages,
        "limitations": [
            "Insufficient-data sections are not silently converted into negative evidence.",
            "The endpoint is read-only and does not apply recommendations.",
        ],
    }
    result["result_digest"] = canonical_digest(result)
    result["model_summary"] = _model_summary(result)
    result["model_summary"]["full_result_digest"] = result["result_digest"]
    return result
