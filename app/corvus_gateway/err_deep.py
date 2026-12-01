"""Bounded, decoded ERR data and build-constrained weapon rankings.

This module exposes the active QuestLog builder release through explicit
player-facing domains. It never accepts table names, file paths, SQL, or raw
PARAM identifiers from the caller.
"""

from __future__ import annotations

from copy import deepcopy
import json
from urllib.parse import quote

from app.questlog_web.soulslike_database_release import (
    _BOSS_WEAPON_TYPE_LABELS,
    _equipped_stance_moves,
    _err_builder_regulation,
    _regulation_weapon_ar,
    _variant_scaling_at_level,
)

from .build_analysis import BuildAnalysisError, canonical_digest


ERR_DEEP_SCHEMA = "questlog.err.deep-data.v1"
WEAPON_RANKINGS_SCHEMA = "questlog.weapon-rankings.v1"
CATALYST_RANKINGS_SCHEMA = "questlog.catalyst-rankings.v1"
ERR_RELEASE_IDENTITY_KEYS = frozenset({
    "game", "regulation_version", "regulation_sha256",
    "regulation_sha256_scope", "regulation_release_id",
    "regulation_archive_sha256", "source_release",
    "source_archive_sha256", "source_archive_entries",
    "source_manifest_sha256", "source_manifest_entries",
    "release_audit_sha256", "release_audit_table_count",
    "combat_contract_manifest_sha256", "combat_contract_verified_entries",
    "combat_promotion_receipt_sha256",
})

# Server-owned aliases into the active decoded builder release. Callers cannot
# supply a release key or access an arbitrary regulation table.
ERR_REGULATION_DOMAINS = {
    "weapons": "weapons",
    "armor": "armor",
    "talismans": "talismans",
    "spells": "magic",
    "classes": "classes",
    "spirit-ashes": "spirit_ashes",
    "crystal-tears": "crystal_tears",
    "armor-combat-contract": "armor_combat_contract",
    "auxiliary-param-label-scope": "auxiliary_param_label_scope",
    "auxiliary-param-sources": "auxiliary_param_sources",
    "attack-element-corrections": "aec",
    "reinforcement": "reinforce",
    "scaling-curves": "curves",
    "derived-curves": "derived_curves",
    "status-model": "weapon_status_model",
    "status-buildup-model": "status_buildup_model",
    "enkindling-calculations": "enkindling_damage_proc_contract",
    "enkindling-sheet-effects": "enkindling",
    "runeforging-calculations": "binding_rune_calculation_contract",
    "fortune-calculations": "fortune_calculation_contract",
    "talisman-calculations": "talisman_calculation_contract",
    "scaling-tiers": "scaling_tiers",
    "weight-sources": "weight_sources",
    "release-audit-changed-tables": "release_audit_changed_tables",
    "source-row-counts": "source_row_counts",
    "source-coverage": "coverage",
    "black-cradle": "black_cradle",
}

# These use richer QuestLog catalog adapters rather than the thinner builder
# payload. The view resolves them through the existing normalized catalog.
ERR_CATALOG_DOMAINS = {
    "weapon-catalog": "weapons",
    "armor-catalog": "armor",
    "talisman-catalog": "talismans",
    "spell-catalog": "spells",
    "class-catalog": "classes",
    "spirit-ash-catalog": "spirits",
    "crystal-tear-catalog": "tears",
    "ashes-of-war": "ashes",
    "bosses": "bosses",
    "goods": "goods",
    "npcs": "npcs",
    "quests": "quests",
    "locations": "locations",
    "curios": "curios",
    "fortunes": "fortunes",
    "runeforging": "runeforging",
    "enkindling": "enkindling",
    "affinities": "affinities",
    "difficulty": "difficulty",
}


def err_release_identity(regulation=None):
    regulation = regulation or _err_builder_regulation()
    return {
        "game": "elden_ring_reforged",
        "game_key": "err",
        "regulation_version": regulation.get("regulation_version"),
        "regulation_sha256": regulation.get("regulation_sha256"),
        "regulation_sha256_scope": regulation.get("regulation_sha256_scope"),
        "regulation_release_id": regulation.get("regulation_release_id"),
        "regulation_archive_sha256": regulation.get(
            "regulation_archive_sha256"
        ),
        "source_release": regulation.get("source_release"),
        "source_archive_sha256": regulation.get("source_archive_sha256"),
        "source_archive_entries": regulation.get("source_archive_entries"),
        "source_manifest_sha256": regulation.get("source_manifest_sha256"),
        "source_manifest_entries": regulation.get("source_manifest_entries"),
        "release_audit_sha256": regulation.get("release_audit_sha256"),
        "release_audit_table_count": regulation.get("release_audit_table_count"),
        "combat_contract_manifest_sha256": regulation.get(
            "combat_contract_manifest_sha256"
        ),
        "combat_contract_verified_entries": regulation.get(
            "combat_contract_verified_entries"
        ),
        "combat_promotion_receipt_sha256": regulation.get("combat_promotion_receipt_sha256"),
    }


def err_deep_manifest():
    regulation = _err_builder_regulation()
    release_keys = set(regulation)
    exposed_release_keys = (
        set(ERR_REGULATION_DOMAINS.values()) | set(ERR_RELEASE_IDENTITY_KEYS)
    )
    return {
        "schema": ERR_DEEP_SCHEMA,
        "release": err_release_identity(regulation),
        "domains": [
            {
                "key": domain,
                "source": "decoded_builder_release",
                "url": f"/api/v1/corvus/err/{domain}/",
            }
            for domain in ERR_REGULATION_DOMAINS
        ] + [
            {
                "key": domain,
                "source": "questlog_catalog_adapter",
                "url": f"/api/v1/corvus/err/{domain}/",
            }
            for domain in ERR_CATALOG_DOMAINS
        ],
        "calculators": {
            "saved_build_analysis": "/api/v1/corvus/me/builds/err/{build_id}/analysis/",
            "snapshot_analysis": "/api/v1/corvus/build-analysis/",
            "build_compare": "/api/v1/corvus/build-compare/",
            "boss_matchup": "/api/v1/corvus/boss-matchup/",
            "boss_compare": "/api/v1/corvus/boss-compare/",
            "weapon_rankings": "/api/v1/corvus/weapon-rankings/",
            "weapon_compare": "/api/v1/corvus/weapon-compare/",
            "catalyst_rankings": "/api/v1/corvus/catalyst-rankings/",
            "spell_compare": "/api/v1/corvus/spell-compare/",
            "build_audit": "/api/v1/corvus/build-audit/",
            "build_audit_compare": "/api/v1/corvus/build-audit-compare/",
        },
        "boundaries": {
            "read_only": True,
            "arbitrary_tables": False,
            "arbitrary_files": False,
            "unknown_values_are_not_inferred": True,
            "maximum_page_size": 25,
        },
        "release_coverage": {
            "top_level_key_count": len(release_keys),
            "exposed_top_level_key_count": len(
                release_keys & exposed_release_keys
            ),
            "unexposed_top_level_keys": sorted(
                release_keys - exposed_release_keys
            ),
        },
    }


def _domain_entries(domain, value):
    if isinstance(value, dict):
        return [
            {
                "key": str(key),
                "name": str(key),
                "data": deepcopy(item),
            }
            for key, item in value.items()
        ]
    if isinstance(value, (list, tuple)):
        rows = []
        for index, item in enumerate(value):
            data = deepcopy(item)
            if isinstance(item, dict):
                name = str(
                    item.get("name") or item.get("label")
                    or item.get("id") or index
                )
            else:
                name = str(index)
            rows.append({"key": name, "name": name, "data": data})
        return rows
    return [{"key": domain, "name": domain, "data": deepcopy(value)}]


def err_regulation_domain(domain, *, query="", limit=25, offset=0):
    release_key = ERR_REGULATION_DOMAINS.get(domain)
    if not release_key:
        raise BuildAnalysisError(
            "unknown_err_domain", "Unknown ERR deep-data domain.", status=404,
        )
    regulation = _err_builder_regulation()
    entries = _domain_entries(domain, regulation.get(release_key))
    normalized_query = " ".join(str(query or "").casefold().split())
    if normalized_query:
        entries = [
            row for row in entries
            if normalized_query in (
                row["name"] + " "
                + json.dumps(row["data"], ensure_ascii=False, default=str)
            ).casefold()
        ]
    total = len(entries)
    page_rows = entries[offset:offset + limit]
    if domain == 'weapons':
        for row in page_rows:
            row['reference_profile'] = reference_weapon_profile('err', row['name'])
            row['comparison_endpoint'] = '/api/v1/corvus/weapon-compare/'
    result = {
        "schema": ERR_DEEP_SCHEMA,
        "release": err_release_identity(regulation),
        "domain": domain,
        "release_key": release_key,
        "query": query,
        "results": page_rows,
        "page": {
            "limit": limit,
            "offset": offset,
            "total": total,
            "next_offset": offset + limit if offset + limit < total else None,
        },
    }
    result["result_digest"] = canonical_digest(result)
    return result


def _weapon_type_label(identifier):
    try:
        value = int(identifier)
    except (TypeError, ValueError):
        return "Unknown weapon type"
    return _BOSS_WEAPON_TYPE_LABELS.get(value, f"Weapon type {value}")


def _weapon_candidate(regulation, name, affinity, variant, stats,
                      upgrade_level=None, game='err'):
    calculation = _regulation_weapon_ar(
        regulation, variant, stats, game,
        variant.get("max_upgrade") if upgrade_level is None else upgrade_level,
    )
    scaling = _variant_scaling_at_level(
        regulation, variant, game, calculation["upgrade_level"],
    )
    weapon_type_id = variant.get("weapon_type_id")
    from app.questlog_web.weapon_status_application import weapon_status_application
    from app.questlog_web.weapon_filtering import native_status_profile
    return {
        "candidate_id": f"{variant.get('regulation_id')}:{affinity}",
        "name": name,
        **native_status_profile(regulation, name),
        "affinity": affinity,
        "regulation_id": variant.get("regulation_id"),
        "weapon_role": variant.get("weapon_role") or "",
        "weapon_type_id": weapon_type_id,
        "weapon_type": _weapon_type_label(weapon_type_id),
        "weapon_category_id": variant.get("weapon_category_id"),
        "upgrade_level": calculation["upgrade_level"],
        "max_upgrade": calculation["max_upgrade"],
        "ar": calculation["ar"],
        "damage_breakdown": calculation["breakdown"],
        "attribute_damage_contributions": calculation.get("attribute_damage_contributions") or {},
        "casting_attribute_contributions": calculation.get("casting_attribute_contributions") or {},
        "spell_scaling": calculation.get("spell_scaling") or {},
        "status_buildup": calculation.get("status_buildup") or {},
        "status_application": weapon_status_application(game, name, affinity, calculation.get('status_buildup') or {}),
        "status_arcane_multiplier": calculation.get(
            "status_arcane_multiplier", 1.0,
        ),
        "sorcery_scaling": calculation.get("sorcery_scaling"),
        "incantation_scaling": calculation.get("incantation_scaling"),
        "requirements_met": calculation["requirements_met"],
        "unmet_requirements": calculation["unmet"],
        "requirements": deepcopy(variant.get("requirements") or {}),
        "scaling": deepcopy(scaling.get("grades") or {}),
        "weight": float(variant.get("weight") or 0),
        "physical_attack_types": deepcopy(
            variant.get("physical_attack_types") or []
        ),
        "skill": variant.get("skill_description") or None,
        "database_url": (
            "https://questlog.casual-heroes.com/soulslike/database/weapons/"
            + quote(name, safe="") + "/?game=" + game
        ),
        "evidence": {
            "source": "QuestLog immutable " + game + " builder regulation",
            "regulation_version": regulation.get("regulation_version"),
            "regulation_sha256": regulation.get("regulation_sha256"),
            "calculator": "_regulation_weapon_ar",
        },
    }


def reference_weapon_profile(game, name):
    """A bounded public reference calculation, never an owned build lookup."""
    if game not in ('err', 'elden_ring'):
        return None
    from app.questlog_web.soulslike_database_release import _vanilla_builder_regulation
    regulation = _err_builder_regulation() if game == 'err' else _vanilla_builder_regulation()
    variants = (regulation.get('weapons') or {}).get(name) or {}
    affinity = 'Standard' if 'Standard' in variants else next(iter(variants), None)
    if affinity is None:
        return None
    stats = {key: 10 for key in ('vigor','mind','endurance','strength','dexterity','intelligence','faith','arcane')}
    return {'stats': stats, 'mode': 'reference_stats_not_player_build',
            **_weapon_candidate(regulation, name, affinity, variants[affinity], stats, game=game)}


def _enrich_stance(candidates, game='err'):
    specs = [
        {
            "slot": f"candidate-{index}",
            "name": row["name"],
            "affinity": row["affinity"],
            "upgrade_level": row["upgrade_level"],
        }
        for index, row in enumerate(candidates)
    ]
    stance = _equipped_stance_moves(game, specs)
    by_slot = {
        row.get("slot"): row for row in stance.get("weapons") or []
    }
    skills_by_slot = {}
    for row in stance.get("skills") or []:
        skills_by_slot.setdefault(row.get("slot"), []).append(row)
    for index, candidate in enumerate(candidates):
        slot = f"candidate-{index}"
        candidate["stance"] = by_slot.get(slot) or {
            "status": "not_exposed_by_active_stance_release"
        }
        candidate["skills"] = skills_by_slot.get(slot, [])
        moves = [
            move
            for family in (candidate["stance"].get("families") or {}).values()
            for move in family
            if move.get("stance_damage") is not None
        ]
        best = max(moves, key=lambda row: row["stance_damage"], default=None)
        candidate["maximum_exposed_stance_move"] = deepcopy(best)
    return {
        "calculation_release": stance.get("calculation_release"),
        "stance_source_release": stance.get("stance_source_release"),
        "version_match": stance.get("version_match"),
    }


def _pair_metrics(left, right):
    statuses = sorted(
        set(left["status_buildup"]) | set(right["status_buildup"])
    )
    status = {
        key: int(left["status_buildup"].get(key) or 0)
        + int(right["status_buildup"].get(key) or 0)
        for key in statuses
    }
    stance_moves = [
        row for row in (
            left.get("maximum_exposed_stance_move"),
            right.get("maximum_exposed_stance_move"),
        ) if row
    ]
    best_stance = max(
        stance_moves, key=lambda row: row["stance_damage"], default=None,
    )
    return {
        "combined_ar": left["ar"] + right["ar"],
        "combined_weight": round(left["weight"] + right["weight"], 3),
        "combined_status_buildup": status,
        "combined_status_total": sum(status.values()),
        "combined_madness": status.get("madness", 0),
        "requirements_met": (
            left["requirements_met"] and right["requirements_met"]
        ),
        "sorcery_scaling": max(
            left.get("sorcery_scaling") or 0,
            right.get("sorcery_scaling") or 0,
        ) or None,
        "incantation_scaling": max(
            left.get("incantation_scaling") or 0,
            right.get("incantation_scaling") or 0,
        ) or None,
        "maximum_exposed_stance_damage": (
            best_stance.get("stance_damage") if best_stance else None
        ),
        "maximum_exposed_stance_move": deepcopy(best_stance),
    }


def _objective_key(row, objective):
    metrics = row["metrics"]
    usable = 0 if metrics["requirements_met"] else 1
    if objective == "madness":
        return (usable, -metrics["combined_madness"], -metrics["combined_ar"])
    if objective == "status":
        return (usable, -metrics["combined_status_total"], -metrics["combined_ar"])
    if objective == "lightweight":
        return (usable, metrics["combined_weight"], -metrics["combined_ar"])
    if objective == "casting":
        casting = max(
            metrics.get("sorcery_scaling") or 0,
            metrics.get("incantation_scaling") or 0,
        )
        return (usable, -casting, -metrics["combined_ar"])
    if objective in ('sorcery_scaling', 'incantation_scaling'):
        return (usable, -(metrics.get(objective) or 0), -metrics['combined_ar'])
    if objective == "stance":
        return (
            usable,
            -(metrics.get("maximum_exposed_stance_damage") or 0),
            -metrics["combined_ar"],
        )
    return (usable, -metrics["combined_ar"], -metrics["combined_madness"])


def weapon_rankings(analysis, *, affinity, wield_mode="dual_wield",
                    weapon_scope="melee", objective="sheet_ar", limit=25,
                    offset=0, include_unusable=False, innate_status=''):
    from app.questlog_web.weapon_filtering import validate_innate_status, matches_innate_status
    try:
        innate_status=validate_innate_status(innate_status)
    except ValueError as error:
        raise BuildAnalysisError('invalid_innate_status',str(error)) from None
    if analysis.get("game_key") != "err":
        raise BuildAnalysisError(
            "unsupported_game", "Weapon rankings currently support ERR.",
        )
    if wield_mode not in {"single", "dual_wield"}:
        raise BuildAnalysisError(
            "unsupported_wield_mode", "Use single or dual_wield.",
        )
    if weapon_scope not in {"melee", "casting", "ranged", "shields", "all"}:
        raise BuildAnalysisError(
            "unsupported_weapon_scope", "Unsupported weapon scope.",
        )
    objectives = {
        "sheet_ar", "madness", "status", "lightweight", "casting", "stance",
    }
    if objective not in objectives:
        raise BuildAnalysisError(
            "unsupported_objective",
            "Use sheet_ar, madness, status, lightweight, casting, or stance.",
        )
    regulation = _err_builder_regulation()
    stats = deepcopy(analysis["calculated"]["effective_stats"])
    requested = str(affinity or "").strip()
    canonical_affinity = next((
        variant_name
        for variants in regulation.get("weapons", {}).values()
        for variant_name in variants
        if variant_name.casefold() == requested.casefold()
    ), None)
    if not canonical_affinity:
        raise BuildAnalysisError(
            "unknown_affinity", "The requested ERR affinity is not available.",
        )
    candidates = []
    for name, variants in regulation.get("weapons", {}).items():
        variant = variants.get(canonical_affinity)
        if not variant:
            continue
        role = variant.get("weapon_role") or ""
        if weapon_scope != "all" and role != weapon_scope:
            continue
        candidate = _weapon_candidate(
            regulation, name, canonical_affinity, variant, stats,
        )
        if matches_innate_status(candidate,innate_status) and (include_unusable or candidate["requirements_met"]):
            candidates.append(candidate)
    stance_release = None
    if objective == "stance":
        stance_release = _enrich_stance(candidates)
    if wield_mode == "single":
        zero = {
            "ar": 0, "weight": 0, "status_buildup": {},
            "sorcery_scaling": None, "incantation_scaling": None,
            "requirements_met": True,
        }
        rows = [{
            "left": candidate,
            "right": None,
            "compatibility": {
                "status": "single_weapon", "basis": "not_applicable",
            },
            "metrics": _pair_metrics(candidate, zero),
        } for candidate in candidates]
    else:
        rows = []
        by_type = {}
        for candidate in candidates:
            identifier = candidate.get("weapon_type_id")
            if identifier is not None:
                by_type.setdefault(identifier, []).append(candidate)
        for identifier, group in by_type.items():
            for left_index, left in enumerate(group):
                for right in group[left_index:]:
                    rows.append({
                        "left": left,
                        "right": right,
                        "compatibility": {
                            "status": "verified_same_weapon_type",
                            "basis": "matching EquipParamWeapon weapon_type_id",
                            "weapon_type_id": identifier,
                            "weapon_type": _weapon_type_label(identifier),
                            "caveat": (
                                "Special cross-class pairing exceptions are not "
                                "asserted unless the active release exposes them."
                            ),
                        },
                        "metrics": _pair_metrics(left, right),
                    })
    rows.sort(key=lambda row: (
        *_objective_key(row, objective),
        row["left"]["name"].casefold(),
        (row["right"] or {}).get("name", "").casefold(),
    ))
    total = len(rows)
    page = rows[offset:offset + limit]
    unique = {}
    for row in page:
        for weapon in (row["left"], row["right"]):
            if weapon:
                unique[(weapon["name"], weapon["affinity"])] = weapon
    weapons = list(unique.values())
    if stance_release is None:
        stance_release = _enrich_stance(weapons)
    pair_rows = [{
        "left_weapon_id": row["left"]["candidate_id"],
        "right_weapon_id": (
            row["right"]["candidate_id"] if row["right"] else None
        ),
        "compatibility": row["compatibility"],
        "metrics": row["metrics"],
    } for row in page]
    result = {
        "schema": WEAPON_RANKINGS_SCHEMA,
        "release": err_release_identity(regulation),
        "build": deepcopy(analysis.get("build") or {}),
        "stats": stats,
        "affinity": canonical_affinity,
        "wield_mode": wield_mode,
        "weapon_scope": weapon_scope,
        "objective": objective,
        "ranking_basis": {
            "sheet_ar": "Combined regulation-calculated sheet AR",
            "madness": "Combined Madness buildup, then combined sheet AR",
            "status": "Combined total status buildup, then combined sheet AR",
            "lightweight": "Lowest combined weight, then combined sheet AR",
            "casting": "Highest catalyst scaling, then combined sheet AR",
            "stance": (
                "Highest exposed move-specific stance damage, then combined "
                "sheet AR"
            ),
        }[objective],
        "overall_winner": None,
        "overall_winner_reason": (
            "The API ranks one explicit objective and does not claim a "
            "universal best build pairing."
        ),
        "candidate_weapon_count": len(candidates),
        "weapons": weapons,
        "results": pair_rows,
        "page": {
            "limit": limit,
            "offset": offset,
            "total": total,
            "next_offset": offset + limit if offset + limit < total else None,
        },
        "stance_release": stance_release,
        "limitations": [
            "Pair compatibility is verified by matching weapon type IDs.",
            "Move-specific DPS requires a selected move and is not inferred.",
            "Inactive conditional effects are not folded into sheet AR.",
        ],
    }
    result["result_digest"] = canonical_digest(result)
    return result


def catalyst_rankings(analysis, *, limit=25):
    """Rank all regulation-valid catalyst variants for one ERR stat line."""
    if analysis.get("game_key") != "err":
        raise BuildAnalysisError(
            "unsupported_game", "Catalyst rankings currently support ERR.",
        )
    regulation = _err_builder_regulation()
    stats = deepcopy(analysis["calculated"]["effective_stats"])
    rows = []
    for name, variants in regulation.get("weapons", {}).items():
        for affinity, variant in variants.items():
            if not (variant.get("sorcery_tool") or variant.get("incantation_tool")):
                continue
            row = _weapon_candidate(regulation, name, affinity, variant, stats)
            row["best_spell_scaling"] = max(
                row.get("sorcery_scaling") or 0,
                row.get("incantation_scaling") or 0,
            ) or None
            rows.append(row)
    rows.sort(key=lambda row: (
        0 if row["requirements_met"] else 1,
        -(row.get("best_spell_scaling") or 0),
        row["weight"], row["name"].casefold(), row["affinity"].casefold(),
    ))
    result = {
        "schema": CATALYST_RANKINGS_SCHEMA,
        "release": err_release_identity(regulation),
        "build": deepcopy(analysis.get("build") or {}),
        "stats": stats,
        "results": rows[:max(1, min(int(limit), 100))],
        "candidate_count": len(rows),
        "overall_winner": None,
        "limitations": [
            "School-specific held bonuses are reported separately and require "
            "the selected spell category before ranking a final casting setup.",
        ],
    }
    result["result_digest"] = canonical_digest(result)
    return result
