"""Deterministic, holistic ERR build audits for Alfador and QuestLog.

The model never decides which evidence domains are loaded.  This module
orchestrates every requested section and gives each one an explicit status.
It does not persist builds or infer values absent from the decoded release.
"""

from __future__ import annotations

from copy import deepcopy
from itertools import combinations
from math import prod
from urllib.parse import quote

from app.questlog_web.soulslike_database_release import (
    _aow_regulation_entries,
    _err_builder_regulation,
)

from .build_analysis import BuildAnalysisError, canonical_digest
from .err_deep import err_release_identity, weapon_rankings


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


def _section(status, recommendations=None, *, evidence=None,
             limitations=None, missing_evidence=None, **extra):
    if status not in SECTION_STATUSES:
        raise ValueError("Invalid build-audit section status")
    return {
        "status": status,
        "recommendations": recommendations or [],
        "evidence": evidence or [],
        "limitations": limitations or [],
        "missing_evidence": missing_evidence or [],
        **extra,
    }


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
            "database_url": _db_url("ashes", name),
        })
    compatible.sort(key=lambda row: row["name"].casefold())
    return _section(
        "complete", compatible[:50],
        evidence=[{
            "source": "EquipParamGem and SwordArtsParam compatibility",
            "compatible_count": len(compatible),
        }],
        limitations=[
            "Compatibility is complete for the recommended weapon types; a "
            "damage or stance ranking requires a selected move and target.",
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
    rows = []
    for names in combinations(entries, 4):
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
            })
    return _section(
        "insufficient_data", recommendations,
        evidence=[{
            "calculation_ready_talismans": len(entries),
            "catalog_talismans": len(regulation.get("talismans") or {}),
            "evaluated_four_talisman_combinations": len(rows),
            "contract_version": contract.get("regulation_version"),
        }],
        missing_evidence=[
            "Deterministic calculation contracts for every catalog talisman.",
            "A regulation-backed talisman family/conflict contract for "
            "validating mutually exclusive variants.",
            "Target-state activation for conditional talisman effects.",
        ],
        limitations=[
            "Candidate combinations are sheet-metric comparisons only and "
            "must not be applied until family conflicts are validated.",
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


def _enkindling_section(regulation, skills_section, affinity):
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
    return _section(
        "complete", compatible,
        evidence=[{
            "sheet_effect_count": len(sheet_effects),
            "compatible_ash_variant_count": len(compatible),
            "resolved_damage_proc_count": len(procs.get("resolved_bonus_damage_procs") or []),
            "unresolved_damage_proc_count": len(procs.get("unresolved_bonus_damage_procs") or []),
            "proc_contract_version": procs.get("regulation_version"),
        }],
        limitations=[
            "Separate on-hit procs are not added to sheet AR.",
            "Conditional procs require their stated target state.",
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


def _spells_section(regulation, analysis, constraints):
    stats = analysis["calculated"].get("effective_stats") or {}
    aliases = {"int": "intelligence", "fai": "faith", "arc": "arcane"}
    usable = []
    for name, row in (regulation.get("magic") or {}).items():
        if not name:
            continue
        requirements = row.get("requirements") or {}
        unmet = {
            aliases[key]: value for key, value in requirements.items()
            if int(stats.get(aliases.get(key, key)) or 0) < int(value or 0)
        }
        if not unmet or not constraints.get("requirements_met", True):
            usable.append({
                "name": name, "requirements": requirements,
                "fp_cost": row.get("fp_cost"), "stamina_cost": row.get("stamina_cost"),
                "slots": row.get("slots"), "database_url": _db_url("spells", name),
                "requirements_met": not unmet,
                "unmet_requirements": unmet,
            })
    usable.sort(key=lambda row: (row.get("fp_cost") or 0, row["name"].casefold()))
    return _section(
        "insufficient_data", usable[:50],
        evidence=[{
            "catalog_spell_count": len(regulation.get("magic") or {}),
            "requirements_met_count": len(usable),
        }],
        missing_evidence=[
            "Complete spell attack motion values and category bonus application "
            "needed for damage-per-FP and damage-per-slot rankings.",
        ],
    )


def _catalysts_section(analysis, affinity):
    try:
        result = weapon_rankings(
            analysis, affinity=affinity, wield_mode="single",
            weapon_scope="casting", objective="casting", limit=25,
        )
    except BuildAnalysisError as error:
        return _section(
            "insufficient_data", missing_evidence=[error.message],
        )
    weapons = {row["candidate_id"]: row for row in result["weapons"]}
    return _section(
        "complete",
        [weapons[row["left_weapon_id"]] for row in result["results"]],
        evidence=[{
            "candidate_count": result["candidate_weapon_count"],
            "calculator": "QuestLog ERR catalyst scaling",
        }],
    )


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
            regulation, skills_section, affinity,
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
            regulation, analysis, constraints,
        )
    if "catalysts" in sections:
        result_sections["catalysts"] = _catalysts_section(analysis, affinity)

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
    return result
