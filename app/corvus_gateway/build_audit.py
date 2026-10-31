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
    "stats", "weapons", "skills", "armor", "talismans", "runes",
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
    return (
        "https://questlog.casual-heroes.com/soulslike/database/"
        + category + "/" + quote(str(name), safe="") + "/?game=err"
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
        "insufficient_data", candidates=compatible[:15],
        evidence=[{
            "source": "EquipParamGem and SwordArtsParam compatibility",
            "compatible_count": len(compatible),
        }],
        limitations=[
            "Compatibility is verified for the recommended weapon types. "
            "These are candidates, not objective-ranked recommendations.",
        ],
        missing_evidence=[
            "A selected skill move and target context are required for damage "
            "or stance ranking.",
        ],
        recommended_weapon_types=sorted(weapon_types),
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
        "complete", recommendations,
        evidence=[{
            "source": "all decoded ERR armor records",
            "record_count": len(armor),
            "fixed_non_armor_weight": round(fixed_weight, 3),
            "armor_weight_capacity": armor_capacity / 10,
        }],
        limitations=[
            "Objective scores are disclosed additive ordering metrics, not "
            "claims of universal combat superiority.",
            "Conditional armor passives are displayed but not activated.",
        ],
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
    return _section(
        "insufficient_data", candidates=recommendations,
        evidence=[{
            "calculation_ready_talismans": len(entries),
            "catalog_talismans": len(regulation.get("talismans") or {}),
            "evaluated_four_talisman_combinations": len(rows),
            "rejected_family_conflicts": rejected_conflicts,
            "conflict_source": "EquipParamAccessory.accessoryGroup",
            "contract_version": contract.get("regulation_version"),
        }],
        missing_evidence=[
            "Deterministic calculation contracts for every catalog talisman.",
            "Target-state activation for conditional talisman effects.",
        ],
        limitations=[
            "Valid family combinations remain candidates until every chosen "
            "effect and condition has a calculation contract.",
        ],
    )


def _runes_section(regulation):
    contract = regulation.get("binding_rune_calculation_contract") or {}
    rows = []
    for name, data in (contract.get("runes") or {}).items():
        rows.append({
            "name": name,
            "resource": data.get("resource"),
            "multipliers_by_copies": data.get("multipliers_by_copies") or [],
            "maximum_copies": max(0, len(data.get("multipliers_by_copies") or []) - 1),
            "database_url": _db_url("goods", name),
        })
    return _section(
        "insufficient_data", rows,
        evidence=[{
            "binding_rune_contract_version": contract.get("regulation_version"),
            "stacking_rule": contract.get("stacking_rule"),
        }],
        missing_evidence=[
            "A calculation-ready Great Rune choice contract.",
            "A unified unlock/conflict contract covering Great Runes, Binding "
            "Runes, and all Runeforging choices.",
        ],
    )


def _tears_section(regulation, objectives):
    tears = regulation.get("crystal_tears") or {}
    ready = {name: row for name, row in tears.items() if row.get("calculation_ready")}
    recommendations = []
    for objective in objectives:
        ranked = []
        for left, right in combinations(ready, 2):
            pair = (ready[left], ready[right])
            metrics = [_modifier_metrics(row.get("modifiers")) for row in pair]
            stats = {stat: sum(value["stat_delta"].get(stat, 0) for value in metrics) for stat in _STAT_KEYS}
            if objective == "survivability":
                score = (prod(row["hp_multiplier"] for row in metrics), stats["vigor"], stats["endurance"])
            elif objective == "madness":
                score = (stats["arcane"], stats["faith"], stats["strength"])
            elif objective == "casting":
                score = (sum(stats[s] for s in ("intelligence", "faith", "arcane", "mind")), prod(row["fp_multiplier"] for row in metrics))
            else:
                score = (sum(stats.values()),)
            ranked.append((score, left, right, stats))
        ranked.sort(key=lambda row: tuple(-value for value in row[0]))
        for rank, (score, left, right, stats) in enumerate(ranked[:5], 1):
            recommendations.append({
                "objective": objective, "rank": rank,
                "tears": [{
                    "name": name,
                    "duration_seconds": ready[name].get("duration_seconds"),
                    "effects": ready[name].get("regulation_effects") or [],
                    "database_url": _db_url("tears", name),
                } for name in (left, right)],
                "stat_delta": stats,
            })
    status = "complete" if len(ready) == len(tears) else "insufficient_data"
    return _section(
        status, recommendations,
        evidence=[{"catalog_count": len(tears), "calculation_ready_count": len(ready)}],
        missing_evidence=[] if status == "complete" else [
            "Calculation contracts for the remaining Crystal Tears.",
        ],
        limitations=["Effects are ranked as an active Physick; uptime is shown separately."],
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
    return _section(
        "complete" if recommendations and not unsupported_objectives else "insufficient_data",
        recommendations,
        evidence=[{
            "sheet_effect_count": len(sheet_effects),
            "compatible_ash_variant_count": len(compatible),
            "resolved_damage_proc_count": len(procs.get("resolved_bonus_damage_procs") or []),
            "unresolved_damage_proc_count": len(procs.get("unresolved_bonus_damage_procs") or []),
            "proc_contract_version": procs.get("regulation_version"),
            "compatible_variant_count": len(compatible),
        }],
        limitations=[
            "Separate on-hit procs are not added to sheet AR.",
            "Conditional procs require their stated target state.",
        ],
        missing_evidence=[
            f"No deterministic Enkindling objective score for {objective}."
            for objective in unsupported_objectives
        ],
        resolved_damage_procs=deepcopy(procs.get("resolved_bonus_damage_procs") or []),
        unresolved_damage_procs=deepcopy(procs.get("unresolved_bonus_damage_procs") or []),
        sheet_effects=sheet_effects,
    )


def _fortunes_section(regulation):
    contract = regulation.get("fortune_calculation_contract") or {}
    rows = [{
        "name": name,
        "calculated_sheet_metrics": _modifier_metrics(modifiers),
        "database_url": _db_url("fortunes", name),
    } for name, modifiers in (contract.get("main_fortunes") or {}).items()]
    return _section(
        "insufficient_data", rows,
        evidence=[{
            "main_fortune_count": len(rows),
            "contract_version": contract.get("regulation_version"),
        }],
        missing_evidence=[
            "Deterministic activation and scoring for conditional Minor Fortunes.",
        ],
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
    comparison = compare_spells(
        analysis, names, catalyst=catalyst,
        objectives=lanes or ["relative_power", "damage_per_fp"],
    )
    complete = bool(catalyst) and all(
        row.get("catalyst_scaling") is not None
        for row in comparison["spells"]
    )
    return _section(
        "complete" if complete else "insufficient_data",
        recommendations=[
            {"objective": objective, **rows[0]}
            for objective, rows in comparison["objective_rankings"].items()
            if rows
        ],
        evidence=[{
            "catalog_spell_count": len(regulation.get("magic") or {}),
            "equipped_spell_count": len(names),
            "decoded_reference_chain": "Magic -> Bullet -> AtkParam_Pc",
            "catalyst": catalyst,
            "comparison_digest": comparison["result_digest"],
        }],
        missing_evidence=[] if complete else [
            "A compatible equipped catalyst is required to turn decoded motion "
            "values into a build-relative spell comparison index.",
        ],
        limitations=[comparison["calculation_contract"]["reason"]],
        comparison=comparison,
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
        result_sections["runes"] = _runes_section(regulation)
    if "crystal_tears" in sections:
        result_sections["crystal_tears"] = _tears_section(regulation, objectives)
    if "enkindlings" in sections:
        if skills_section is None:
            skills_section = _skills_section(weapon_section, affinity)
        result_sections["enkindlings"] = _enkindling_section(
            regulation, skills_section, affinity, objectives,
        )
    if "fortunes" in sections:
        result_sections["fortunes"] = _fortunes_section(regulation)
    if "curios" in sections:
        result_sections["curios"] = _section(
            "insufficient_data",
            current_selections=deepcopy(snapshot.get("curio_selections") or []),
            missing_evidence=[
                "The active ERR release exposes Curio catalog records but no "
                "complete deterministic Curio calculation contract.",
            ],
        )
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
