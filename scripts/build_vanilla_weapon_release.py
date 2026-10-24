#!/usr/bin/env python3
"""Promote a full vanilla weapon-regulation handoff into QuestLog.

The handoff intentionally contains numeric Param rows but no FMG display names.
Existing verified QuestLog names are therefore joined by their regulation IDs;
unnamed rows are never guessed or silently published.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from copy import deepcopy
from pathlib import Path

from build_err_release_from_handoff import (
    PHYSICAL_ATTACK_TYPE_FIELDS,
    REINFORCE_ATTACK_FIELDS,
    REINFORCE_SCALING_FIELDS,
    _aec_export,
    _curve_export,
    _refresh_sword_art_values,
    _sword_arts_export,
)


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
GENERATED_VARIANT_KEYS = {
    "requirements", "attack", "scaling", "aec_id",
    "calc_correct_graph_ids", "reinforce_type_id", "max_upgrade", "weight",
    "sorcery_tool", "incantation_tool", "regulation_id",
    "physical_attack_types", "physical_attack_type_source",
}


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_path(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_json(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8")


def _load_archive(path: Path):
    with zipfile.ZipFile(path) as archive:
        manifest_bytes = archive.read("manifest.json")
        manifest = json.loads(manifest_bytes)
        if manifest.get("game") != "elden_ring" or manifest.get("version") != "1.17.1":
            raise RuntimeError("Expected an Elden Ring 1.17.1 weapon handoff")
        exports = {}
        for entry in manifest.get("datasets", []):
            raw = archive.read(entry["file"])
            if len(raw) != int(entry["bytes"]):
                raise RuntimeError(f"Size mismatch for {entry['file']}")
            if _sha256_bytes(raw) != entry["sha256"]:
                raise RuntimeError(f"SHA-256 mismatch for {entry['file']}")
            payload = json.loads(raw)
            if len(payload.get("rows", [])) != int(entry["row_count"]):
                raise RuntimeError(f"Row-count mismatch for {entry['file']}")
            exports[entry["category"]] = payload
    required = {
        "weapon", "reinforce_weapon", "attack_element_correct",
        "calc_correct_graph", "sword_arts",
    }
    if set(exports) != required:
        raise RuntimeError(f"Unexpected handoff datasets: {sorted(exports)}")
    return manifest, _sha256_bytes(manifest_bytes), exports


def _variant(row: dict, previous: dict) -> dict:
    fields = row["fields"]
    preserved = {
        key: deepcopy(value) for key, value in previous.items()
        if key not in GENERATED_VARIANT_KEYS
    }
    physical_attack_types = [
        damage_type
        for damage_type, field in PHYSICAL_ATTACK_TYPE_FIELDS
        if bool(fields.get(field))
    ]
    return {
        **preserved,
        "requirements": {
            stat: int(fields[field]) for stat, field in REQUIREMENT_FIELDS.items()
            if int(fields.get(field, 0))
        },
        "attack": {
            damage: fields[field] for damage, field in DAMAGE_FIELDS.items()
            if fields.get(field, 0)
        },
        "scaling": {
            stat: round(float(fields[field]) / 100, 6)
            for stat, field in SCALING_FIELDS.items()
            if fields.get(field, 0)
        },
        "aec_id": int(fields["attackElementCorrectId"]),
        "calc_correct_graph_ids": {
            damage: int(fields[field]) for damage, field in GRAPH_FIELDS.items()
            if int(fields.get(field, 0))
        },
        "reinforce_type_id": int(fields["reinforceTypeId"]),
        "max_upgrade": int(previous.get("max_upgrade", 25)),
        "weight": round(float(fields.get("weight", 0)), 3),
        "sorcery_tool": bool(fields.get("enableMagic") or fields.get("enableSorcery")),
        "incantation_tool": bool(fields.get("enableMiracle")),
        "regulation_id": int(row["id"]),
        "physical_attack_types": physical_attack_types,
        "physical_attack_type_source": (
            "EquipParamWeapon attack-type flags"
            if physical_attack_types else "attack or ammunition dependent"
        ),
    }


def _reinforce_export_exact(rows: dict[int, dict], profile_ids: set[int]) -> dict:
    """Preserve the source float values used by existing deterministic tests."""
    result = {}
    for profile_id in sorted(profile_ids):
        levels = []
        for upgrade in range(26):
            row = rows.get(profile_id + upgrade)
            if row is None:
                break
            fields = row["fields"]
            levels.append({
                "attack": {
                    key: float(fields[field])
                    for key, field in REINFORCE_ATTACK_FIELDS.items()
                },
                "scaling": {
                    key: float(fields[field])
                    for key, field in REINFORCE_SCALING_FIELDS.items()
                },
            })
        if not levels:
            raise RuntimeError(f"Missing reinforcement profile {profile_id}")
        result[str(profile_id)] = {
            "levels": levels,
            "max_level": len(levels) - 1,
            "attack": levels[-1]["attack"],
            "scaling": levels[-1]["scaling"],
        }
    return result


def build_release(archive_path: Path, current_path: Path, aow_path: Path):
    current = json.loads(current_path.read_text(encoding="utf-8"))
    aow = json.loads(aow_path.read_text(encoding="utf-8"))
    manifest, manifest_sha, exports = _load_archive(archive_path)
    weapon_rows = {
        int(row["id"]): row for row in exports["weapon"]["rows"]
    }

    missing_rows = []
    profile_ids = set()
    aec_ids = set()
    curve_ids = {0}
    weapons = {}
    changed_variants = 0
    for name, variants in current.get("weapons", {}).items():
        updated = {}
        for affinity, previous in variants.items():
            row_id = int(previous["regulation_id"])
            row = weapon_rows.get(row_id)
            if row is None:
                missing_rows.append({
                    "name": name, "affinity": affinity, "regulation_id": row_id,
                })
                continue
            value = _variant(row, previous)
            if value != previous:
                changed_variants += 1
            profile_ids.add(value["reinforce_type_id"])
            aec_ids.add(value["aec_id"])
            curve_ids.update(value["calc_correct_graph_ids"].values())
            status = value.get("status") or {}
            curve_ids.update(status.get("calc_correct_graph_ids", {}).values())
            updated[affinity] = value
        if len(updated) != len(variants):
            continue
        weapons[name] = updated
    if missing_rows:
        raise RuntimeError(
            f"The handoff is missing {len(missing_rows)} named weapon rows: "
            f"{missing_rows[:5]}"
        )

    reinforce_rows = {
        int(row["id"]): row for row in exports["reinforce_weapon"]["rows"]
    }
    reinforce = _reinforce_export_exact(reinforce_rows, profile_ids)
    for variants in weapons.values():
        for value in variants.values():
            value["max_upgrade"] = reinforce[
                str(value["reinforce_type_id"])
            ]["max_level"]

    all_aec = _aec_export(exports["attack_element_correct"]["rows"])
    all_curves = _curve_export(exports["calc_correct_graph"]["rows"])
    missing_aec = sorted(value for value in aec_ids if str(value) not in all_aec)
    missing_curves = sorted(value for value in curve_ids if str(value) not in all_curves)
    if missing_aec or missing_curves:
        raise RuntimeError(
            f"Missing dependencies: AEC={missing_aec}, curves={missing_curves}"
        )

    archive_sha = _sha256_path(archive_path)
    release = {
        **current,
        "regulation_version": "1.17.1",
        # This handoff did not include regulation.bin itself. Use the verified
        # immutable handoff archive as the release fingerprint and identify its
        # type explicitly instead of retaining the stale 1.17 binary hash.
        "regulation_sha256": archive_sha,
        "regulation_digest_kind": "full_weapon_regulation_archive_sha256",
        "source_archive_sha256": archive_sha,
        "source_manifest_sha256": manifest_sha,
        "source_release": "Elden Ring 1.17.1 full weapon regulation handoff",
        "source_row_counts": {
            category: payload["row_count"]
            for category, payload in exports.items()
        },
        "weapons": dict(sorted(weapons.items())),
        "reinforce": reinforce,
        "aec": {str(value): all_aec[str(value)] for value in sorted(aec_ids)},
        "curves": {str(value): all_curves[str(value)] for value in sorted(curve_ids)},
    }
    release.setdefault("coverage", {}).update({
        "named_weapon_calculations": len(weapons),
        "weapon_variants": sum(len(value) for value in weapons.values()),
    })

    vanilla_aow = aow["games"]["elden_ring"]
    rules_by_id = {
        int(rule["regulation_id"]): rule
        for rule in vanilla_aow.get("weapon_rules", {}).values()
    }
    for base_id, rule in rules_by_id.items():
        row = weapon_rows.get(base_id)
        if row is not None:
            rule.setdefault("native_skill", {})["sword_arts_id"] = int(
                row["fields"].get("swordArtsParamId", -1)
            )
    sword_arts = _sword_arts_export(exports["sword_arts"]["rows"])
    _refresh_sword_art_values(vanilla_aow, sword_arts)
    sword_arts_entry = next(
        entry for entry in manifest["datasets"]
        if entry["category"] == "sword_arts"
    )
    vanilla_aow.update({
        "regulation_version": "1.17.1",
        "regulation_sha256": archive_sha,
        "regulation_digest_kind": "full_weapon_regulation_archive_sha256",
        "source_archive_sha256": archive_sha,
        "source_manifest_sha256": manifest_sha,
        "sword_arts_source_version": "1.17.1",
        "sword_arts_param_sha256": sword_arts_entry["sha256"],
    })

    report = {
        "regulation_version": "1.17.1",
        "source_archive_sha256": archive_sha,
        "source_manifest_sha256": manifest_sha,
        "rows": {
            category: payload["row_count"]
            for category, payload in exports.items()
        },
        "published_weapons": len(weapons),
        "published_variants": sum(len(value) for value in weapons.values()),
        "changed_variants": changed_variants,
        "reinforcement_profiles": len(reinforce),
        "aec_profiles": len(release["aec"]),
        "curves": len(release["curves"]),
        "limitation": (
            "The handoff has no FMG display-name dataset; unnamed weapon rows "
            "were not added to the named catalog."
        ),
    }
    return release, aow, report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("handoff", type=Path)
    parser.add_argument("--current", type=Path, required=True)
    parser.add_argument("--aow", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--aow-output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    release, aow, report = build_release(args.handoff, args.current, args.aow)
    for path, value in (
        (args.output, release), (args.aow_output, aow), (args.report, report),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_canonical_json(value) + b"\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
