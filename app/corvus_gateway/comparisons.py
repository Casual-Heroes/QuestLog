"""Explicit, non-persistent Corvus comparison contracts.

These functions reuse QuestLog's regulation calculators. They never select a
universal winner: every ranking lane is tied to a caller-supplied objective.
"""

from __future__ import annotations

from copy import deepcopy

from app.questlog_web.soulslike_database_release import _err_builder_regulation, _vanilla_builder_regulation

from .build_analysis import BuildAnalysisError, canonical_digest
from .err_deep import (
    _enrich_stance,
    _objective_key,
    _pair_metrics,
    _weapon_candidate,
    err_release_identity,
)


WEAPON_COMPARE_SCHEMA = "questlog.weapon-compare.v1"
BUILD_AUDIT_COMPARE_SCHEMA = "questlog.build-audit-compare.v1"
WEAPON_COMPARE_OBJECTIVES = frozenset({
    "sheet_ar", "madness", "status", "lightweight", "casting", "stance",
    "sorcery_scaling", "incantation_scaling",
})


def _canonical(mapping, requested, *, code, noun):
    requested = str(requested or "").strip()
    match = next((key for key in mapping if key.casefold() == requested.casefold()), None)
    if match is None:
        raise BuildAnalysisError(code, f"Unknown {noun}: {requested[:80]}.")
    return match


def compare_weapons(analysis, selections, objectives):
    """Compare one to four explicit, game-isolated weapon configurations."""
    game = analysis.get('game_key')
    if game not in ('err', 'elden_ring'):
        raise BuildAnalysisError(
            "unsupported_game", "Weapon comparison supports ER and ERR.",
        )
    if not isinstance(selections, list) or not 1 <= len(selections) <= 4:
        raise BuildAnalysisError(
            "invalid_weapons", "weapons must contain one to four selections.",
        )
    regulation = _err_builder_regulation() if game == 'err' else _vanilla_builder_regulation()
    stats = deepcopy(analysis["calculated"]["effective_stats"])
    candidates = []
    seen = set()
    for selection in selections:
        if not isinstance(selection, dict):
            raise BuildAnalysisError(
                "invalid_weapon", "Every weapon selection must be an object.",
            )
        unknown = sorted(set(selection) - {"name", "affinity", "upgrade_level"})
        if unknown:
            raise BuildAnalysisError(
                "unknown_weapon_fields",
                "Unsupported weapon fields: " + ", ".join(unknown),
            )
        name = _canonical(
            regulation.get("weapons") or {}, selection.get("name"),
            code="unknown_weapon", noun="weapon",
        )
        variants = regulation["weapons"][name]
        affinity = _canonical(
            variants, selection.get("affinity") or "Standard",
            code="unknown_affinity", noun="affinity",
        )
        upgrade_level = selection.get("upgrade_level")
        if upgrade_level is not None and (type(upgrade_level) is not int or not 0 <= upgrade_level <= int(variants[affinity].get('max_upgrade') or 0)):
            raise BuildAnalysisError('invalid_upgrade_level', 'upgrade_level must be a valid integer level for this weapon path.')
        key = (name.casefold(), affinity.casefold(), upgrade_level)
        if key in seen:
            raise BuildAnalysisError(
                "duplicate_weapon", "Duplicate weapon selections are not allowed.",
            )
        seen.add(key)
        candidate = _weapon_candidate(
            regulation, name, affinity, variants[affinity], stats,
            upgrade_level=upgrade_level, game=game,
        )
        candidate["candidate_id"] = (
            f"{candidate['candidate_id']}:+{candidate['upgrade_level']}"
        )
        candidates.append(candidate)
    stance_release = _enrich_stance(candidates, game=game)
    rows = []
    zero = {
        "ar": 0, "weight": 0, "status_buildup": {},
        "sorcery_scaling": None, "incantation_scaling": None,
        "requirements_met": True,
    }
    for candidate in candidates:
        rows.append({
            "candidate_id": candidate["candidate_id"],
            "metrics": _pair_metrics(candidate, zero),
        })
    objective_rankings = {}
    by_id = {row["candidate_id"]: row for row in candidates}
    metric_by_id = {row["candidate_id"]: row["metrics"] for row in rows}
    for objective in objectives:
        ranked = sorted(
            ({"left": by_id[key], "right": None, "metrics": value}
             for key, value in metric_by_id.items()),
            key=lambda row: (
                *_objective_key(row, objective), row["left"]["name"].casefold(),
            ),
        )
        objective_rankings[objective] = [
            {"rank": index, "candidate_id": row["left"]["candidate_id"]}
            for index, row in enumerate(ranked, 1)
        ]
    result = {
        "schema": WEAPON_COMPARE_SCHEMA,
        "release": err_release_identity(regulation) if game == 'err' else {
            'game': 'elden_ring', 'game_key': 'elden_ring',
            'regulation_version': regulation.get('regulation_version'),
            'regulation_sha256': regulation.get('regulation_sha256'),
        },
        "build": deepcopy(analysis.get("build") or {}),
        "stats": stats,
        "weapons": candidates,
        "metrics": rows,
        "objectives": list(objectives),
        "objective_rankings": objective_rankings,
        "overall_winner": None,
        "overall_winner_reason": (
            "A weapon may lead one objective and trail another; the API does "
            "not infer a universal winner."
        ),
        "stance_release": stance_release,
        "limitations": [
            "Sheet AR and buildup are not DPS.",
            "Stance values are move-specific and report only decoded moves.",
            "Inactive conditional effects are not folded into permanent values.",
        ],
    }
    result["result_digest"] = canonical_digest(result)
    return result


def compare_build_audits(left, right):
    """Compare two complete audit envelopes without discarding evidence."""
    if left.get("schema") != "questlog.build-audit.v1" or right.get("schema") != "questlog.build-audit.v1":
        raise BuildAnalysisError(
            "invalid_audit", "Both sides must be QuestLog build audits.",
        )
    requested = sorted(set(left.get("requested_sections") or []) | set(
        right.get("requested_sections") or []
    ))
    section_status = {
        section: {
            "left": (left.get("sections", {}).get(section) or {}).get("status", "not_requested"),
            "right": (right.get("sections", {}).get(section) or {}).get("status", "not_requested"),
        }
        for section in requested
    }
    result = {
        "schema": BUILD_AUDIT_COMPARE_SCHEMA,
        "release": deepcopy(left.get("release") or {}),
        "left": left,
        "right": right,
        "section_status": section_status,
        "objective_packages": {
            "left": deepcopy(left.get("packages") or []),
            "right": deepcopy(right.get("packages") or []),
        },
        "overall_winner": None,
        "overall_winner_reason": (
            "Complete builds are compared by explicit objective and tradeoff; "
            "damage alone does not establish an overall winner."
        ),
        "limitations": sorted(set(
            (left.get("limitations") or []) + (right.get("limitations") or [])
        )),
    }
    result["result_digest"] = canonical_digest(result)
    result["model_summary"] = {
        "schema": "questlog.build-audit-compare-model-summary.v1",
        "left": deepcopy(left.get("model_summary") or {}),
        "right": deepcopy(right.get("model_summary") or {}),
        "section_status": section_status,
        "overall_winner": None,
        "full_result_digest": result["result_digest"],
    }
    return result
