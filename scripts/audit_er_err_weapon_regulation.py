#!/usr/bin/env python3
"""Audit ER and ERR weapon calculator bundles against separate raw params.

The raw ``.param`` files must first be converted to WitchyBND XML.  This tool
deliberately accepts a different source directory and archive for each game so
an Elden Ring row can never silently satisfy an Elden Ring Reforged check (or
vice versa).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import unicodedata
import xml.etree.ElementTree as ET
from pathlib import Path


AFFINITY_IDS = {
    "Standard": 0, "Heavy": 1, "Keen": 2, "Quality": 3,
    "Fire": 4, "Flame Art": 5, "Fell": 5,
    "Lightning": 6, "Sacred": 7,
    "Magic": 8, "Cold": 9, "Poison": 10, "Blood": 11,
    "Occult": 12, "Bolt": 13, "Soporific": 14, "Frenzied": 15,
    "Magma": 16, "Rotten": 17, "Cursed": 18, "Night": 19,
    "Gravitational": 20, "Blessed": 21, "Bestial": 22,
    "Fated": 23,
}
DAMAGE_FIELDS = {
    "0": "attackBasePhysics", "1": "attackBaseMagic",
    "2": "attackBaseFire", "3": "attackBaseThunder",
    "4": "attackBaseDark",
}
GRAPH_FIELDS = {
    "0": "correctType_Physics", "1": "correctType_Magic",
    "2": "correctType_Fire", "3": "correctType_Thunder",
    "4": "correctType_Dark",
}
REQUIREMENT_FIELDS = {
    "str": "properStrength", "dex": "properAgility",
    "int": "properMagic", "fai": "properFaith", "arc": "properLuck",
}
SCALING_FIELDS = {
    "str": "correctStrength", "dex": "correctAgility",
    "int": "correctMagic", "fai": "correctFaith", "arc": "correctLuck",
}
REINFORCE_ATTACK_FIELDS = {
    "0": "physicsAtkRate", "1": "magicAtkRate", "2": "fireAtkRate",
    "3": "thunderAtkRate", "4": "darkAtkRate",
}
REINFORCE_SCALING_FIELDS = {
    "str": "correctStrengthRate", "dex": "correctAgilityRate",
    "int": "correctMagicRate", "fai": "correctFaithRate",
    "arc": "correctLuckRate",
}
AEC_DAMAGE_NAMES = {
    "0": "Physics", "1": "Magic", "2": "Fire",
    "3": "Thunder", "4": "Dark",
}
AEC_STAT_NAMES = {
    "str": "Strength", "dex": "Dexterity", "int": "Magic",
    "fai": "Faith", "arc": "Luck",
}


def _rows(path: Path) -> dict[int, dict[str, str]]:
    return {
        int(row.attrib["id"]): row.attrib
        for row in ET.parse(path).getroot().iter("row")
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _number(value: object) -> float:
    return float(value or 0)


def _same(left: object, right: object) -> bool:
    return math.isclose(_number(left), _number(right), rel_tol=0, abs_tol=1e-6)


def _name_key(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "")
    return "".join(
        character for character in value
        if not unicodedata.combining(character)
    ).casefold().replace("’", "'").strip()


def _curve(fields: dict[str, str]) -> list[float]:
    stages = [
        {
            "max": _number(fields.get(f"stageMaxVal{index}")),
            "grow": _number(fields.get(f"stageMaxGrowVal{index}")) / 100,
            "adjust": _number(fields.get(f"adjPt_maxGrowVal{index}")),
        }
        for index in range(5)
    ]
    values = [0.0] * 150
    for index in range(1, len(stages)):
        previous, stage = stages[index - 1], stages[index]
        minimum = 1 if index == 1 else math.floor(previous["max"]) + 1
        maximum = min(
            149, 149 if index == len(stages) - 1 else math.floor(stage["max"]),
        )
        for attribute in range(minimum, maximum + 1):
            denominator = stage["max"] - previous["max"]
            ratio = 1 if denominator == 0 else (
                attribute - previous["max"]
            ) / denominator
            ratio = max(0.0, min(1.0, ratio))
            if previous["adjust"] > 0:
                ratio **= previous["adjust"]
            elif previous["adjust"] < 0:
                ratio = 1 - (1 - ratio) ** -previous["adjust"]
            values[attribute] = previous["grow"] + (
                stage["grow"] - previous["grow"]
            ) * ratio
    return values


def _audit_game(
    label: str, dataset_path: Path, param_dir: Path, archive_path: Path,
    weapon_rules: dict[str, dict[str, object]],
) -> dict[str, object]:
    dataset = json.loads(dataset_path.read_text(encoding="utf-8"))
    failures: list[str] = []
    expected_game = "err" if label == "ERR" else "elden_ring"
    if dataset.get("game") != expected_game:
        failures.append(
            f"bundle game is {dataset.get('game')!r}, expected {expected_game!r}"
        )
    archive_hash = _sha256(archive_path)
    if archive_hash != dataset.get("source_archive_sha256"):
        failures.append(
            "source archive fingerprint differs from the bundle provenance"
        )

    weapon_rows = _rows(param_dir / "EquipParamWeapon.param.xml")
    reinforce_rows = _rows(param_dir / "ReinforceParamWeapon.param.xml")
    aec_rows = _rows(param_dir / "AttackElementCorrectParam.param.xml")
    curve_rows = _rows(param_dir / "CalcCorrectGraph.param.xml")
    seen_rows: dict[int, str] = {}
    variants_checked = 0
    fixed_weapons = 0

    def fail(message: str) -> None:
        failures.append(message)

    def compare_map(
        subject: str, actual: dict[str, object], fields: dict[str, str],
        mapping: dict[str, str], divisor: float = 1,
        include_zero: bool = False,
    ) -> None:
        expected = {
            key: _number(fields.get(field)) / divisor
            for key, field in mapping.items()
            if include_zero or _number(fields.get(field)) != 0
        }
        if set(actual) != set(expected) or any(
            not _same(actual[key], expected[key]) for key in set(actual) & set(expected)
        ):
            fail(f"{subject}: bundle {actual!r} != source {expected!r}")

    for name, variants in dataset.get("weapons", {}).items():
        standard = variants.get("Standard")
        if not standard:
            fail(f"{name}: Standard/base row is missing")
            continue
        base_id = int(standard["regulation_id"])
        rule = weapon_rules.get(_name_key(name))
        if rule is None:
            fail(f"{name}: affinity/mounting rule is missing")
        else:
            if int(rule.get("regulation_id", -1)) != base_id:
                fail(f"{name}: affinity rule points at a different weapon row")
            fields = weapon_rows.get(base_id, {})
            source_fixed = bool(_number(fields.get("disableGemAttr")))
            if bool(rule.get("disable_gem_attr")) != source_fixed:
                fail(f"{name}: fixed-affinity flag differs from the source row")
            if source_fixed:
                fixed_weapons += 1
                if len(variants) != 1:
                    fail(f"{name}: fixed weapon exposes selectable affinities")
        for affinity, variant in variants.items():
            variants_checked += 1
            affinity_id = AFFINITY_IDS.get(affinity)
            if affinity_id is None:
                fail(f"{name}: unknown affinity label {affinity!r}")
                continue
            expected_id = base_id if affinity_id == 0 else base_id + affinity_id * 100
            row_id = int(variant.get("regulation_id", -1))
            subject = f"{name} / {affinity} / row {row_id}"
            if row_id != expected_id:
                fail(f"{subject}: expected affinity row {expected_id}")
            previous = seen_rows.get(row_id)
            if previous and previous != subject:
                fail(f"{subject}: row is also assigned to {previous}")
            seen_rows[row_id] = subject
            fields = weapon_rows.get(row_id)
            if fields is None:
                fail(f"{subject}: source row is absent")
                continue
            compare_map(subject + " requirements", variant.get("requirements", {}), fields, REQUIREMENT_FIELDS)
            compare_map(subject + " attack", variant.get("attack", {}), fields, DAMAGE_FIELDS)
            compare_map(subject + " scaling", variant.get("scaling", {}), fields, SCALING_FIELDS, 100)
            compare_map(subject + " correction graphs", variant.get("calc_correct_graph_ids", {}), fields, GRAPH_FIELDS)
            scalar_fields = {
                "aec_id": "attackElementCorrectId",
                "reinforce_type_id": "reinforceTypeId",
                "weight": "weight",
                "weapon_category_id": "weaponCategory",
                "weapon_type_id": "wepType",
            }
            for key, field in scalar_fields.items():
                if key in variant and not _same(variant[key], fields.get(field)):
                    fail(
                        f"{subject}: {key} {variant[key]!r} != source {fields.get(field)!r}"
                    )
            expected_sorcery = bool(
                _number(fields.get("enableMagic"))
                or _number(fields.get("enableSorcery"))
            )
            expected_incantation = bool(_number(fields.get("enableMiracle")))
            if bool(variant.get("sorcery_tool")) != expected_sorcery:
                fail(f"{subject}: sorcery-tool flag differs")
            if bool(variant.get("incantation_tool")) != expected_incantation:
                fail(f"{subject}: incantation-tool flag differs")

    reinforcement_levels = 0
    for profile_id_text, profile in dataset.get("reinforce", {}).items():
        profile_id = int(profile_id_text)
        levels = profile.get("levels", [])
        reinforcement_levels += len(levels)
        if int(profile.get("max_level", -1)) != len(levels) - 1:
            fail(f"reinforcement {profile_id}: maximum level does not match levels")
        for level, bundled in enumerate(levels):
            fields = reinforce_rows.get(profile_id + level)
            if fields is None:
                fail(f"reinforcement {profile_id} +{level}: source row is absent")
                continue
            compare_map(
                f"reinforcement {profile_id} +{level} attack",
                bundled.get("attack", {}), fields, REINFORCE_ATTACK_FIELDS,
                include_zero=True,
            )
            compare_map(
                f"reinforcement {profile_id} +{level} scaling",
                bundled.get("scaling", {}), fields, REINFORCE_SCALING_FIELDS,
                include_zero=True,
            )

    aec_profiles = 0
    for profile_id_text, bundled in dataset.get("aec", {}).items():
        profile_id = int(profile_id_text)
        fields = aec_rows.get(profile_id)
        if fields is None:
            fail(f"attack correction {profile_id}: source row is absent")
            continue
        aec_profiles += 1
        expected = {}
        for damage, damage_name in AEC_DAMAGE_NAMES.items():
            stats = {}
            for stat, stat_name in AEC_STAT_NAMES.items():
                if _number(
                    fields.get(f"is{stat_name}Correct_by{damage_name}")
                ) == 0:
                    continue
                overwrite = _number(fields.get(
                    f"overwrite{stat_name}CorrectRate_by{damage_name}", -1
                ))
                stats[stat] = True if overwrite == -1 else overwrite / 100
            if stats:
                expected[damage] = stats
        if bundled != expected:
            fail(f"attack correction {profile_id}: bundle differs from source")

    curves_checked = 0
    for curve_id_text, bundled in dataset.get("curves", {}).items():
        curve_id = int(curve_id_text)
        fields = curve_rows.get(curve_id)
        if fields is None:
            fail(f"scaling curve {curve_id}: source row is absent")
            continue
        expected = _curve(fields)
        curves_checked += 1
        if len(bundled) != len(expected) or any(
            not _same(left, right) for left, right in zip(bundled, expected)
        ):
            fail(f"scaling curve {curve_id}: bundle differs from source")

    return {
        "game": label,
        "version": dataset.get("regulation_version"),
        "archive_sha256": archive_hash,
        "weapons": len(dataset.get("weapons", {})),
        "weapon_variants": variants_checked,
        "fixed_weapons": fixed_weapons,
        "reinforcement_levels": reinforcement_levels,
        "attack_correction_profiles": aec_profiles,
        "scaling_curves": curves_checked,
        "failures": failures,
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--elden-ring-dataset", type=Path, required=True)
    parser.add_argument("--elden-ring-param-dir", type=Path, required=True)
    parser.add_argument("--elden-ring-archive", type=Path, required=True)
    parser.add_argument("--err-dataset", type=Path, required=True)
    parser.add_argument("--err-param-dir", type=Path, required=True)
    parser.add_argument("--err-archive", type=Path, required=True)
    parser.add_argument("--aow-dataset", type=Path, required=True)
    args = parser.parse_args()
    aow = json.loads(args.aow_dataset.read_text(encoding="utf-8"))
    er_rules = {
        _name_key(name): values
        for name, values in aow["games"]["elden_ring"]["weapon_rules"].items()
    }
    err_rules = {
        _name_key(name): values
        for name, values in aow["games"]["err"]["weapon_rules"].items()
    }
    reports = [
        _audit_game(
            "Elden Ring", args.elden_ring_dataset,
            args.elden_ring_param_dir, args.elden_ring_archive,
            er_rules,
        ),
        _audit_game(
            "ERR", args.err_dataset, args.err_param_dir, args.err_archive,
            err_rules,
        ),
    ]
    if reports[0]["archive_sha256"] == reports[1]["archive_sha256"]:
        reports[0]["failures"].append("ER and ERR use the same source archive")
        reports[1]["failures"].append("ER and ERR use the same source archive")
    print(json.dumps(reports, indent=2))
    return 1 if any(report["failures"] for report in reports) else 0


if __name__ == "__main__":
    raise SystemExit(main())
