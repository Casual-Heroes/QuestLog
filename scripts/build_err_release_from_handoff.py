#!/usr/bin/env python3
"""Build QuestLog's active ERR calculation release from a site handoff ZIP.

The handoff contains complete rows for the exported regulation params but not
the game's FMG/message bundles.  Existing audited names are therefore joined
to stable regulation IDs; unnamed new rows are reported instead of receiving
invented player-facing names.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import sys
import unicodedata
import zipfile
from collections import Counter
from copy import deepcopy
from pathlib import Path

try:
    from app.questlog_web.soulslike_physick_contracts import (
        ERR_DETERMINISTIC_PHYSICK_OVERLAYS,
    )
except ModuleNotFoundError:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from app.questlog_web.soulslike_physick_contracts import (
        ERR_DETERMINISTIC_PHYSICK_OVERLAYS,
    )

try:
    from soulslike_armor_passives import armor_passive
except ModuleNotFoundError:
    from scripts.soulslike_armor_passives import armor_passive

try:
    from enrich_soulslike_armor_passives import (
        ERR_ARMOR_EFFECT_MODIFIERS,
        ERR_ARMOR_MARKER_DESCRIPTIONS,
        ERR_ARMOR_SUBCATEGORY_DESCRIPTIONS,
    )
except ModuleNotFoundError:
    from scripts.enrich_soulslike_armor_passives import (
        ERR_ARMOR_EFFECT_MODIFIERS,
        ERR_ARMOR_MARKER_DESCRIPTIONS,
        ERR_ARMOR_SUBCATEGORY_DESCRIPTIONS,
    )


AFFINITIES = {
    0: "Standard", 1: "Heavy", 2: "Keen", 3: "Quality", 4: "Fire",
    5: "Fell", 6: "Lightning", 7: "Sacred", 8: "Magic", 9: "Cold",
    10: "Poison", 11: "Blood", 12: "Occult", 13: "Bolt",
    14: "Soporific", 15: "Frenzied", 16: "Magma", 17: "Rotten",
    18: "Cursed", 19: "Night", 20: "Gravitational", 21: "Blessed",
    22: "Bestial", 23: "Fated",
}
AFFINITY_IDS = {value: key for key, value in AFFINITIES.items()}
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
PHYSICAL_ATTACK_TYPE_FIELDS = (
    ("physical", "isNormalAttackType"),
    ("strike", "isBlowAttackType"),
    ("slash", "isSlashAttackType"),
    ("pierce", "isThrustAttackType"),
)
CLASS_STAT_FIELDS = {
    "vigor": "baseVit", "mind": "baseWil", "endurance": "baseEnd",
    "strength": "baseStr", "dexterity": "baseDex",
    "intelligence": "baseMag", "faith": "baseFai", "arcane": "baseLuc",
}
ARMOR_SLOTS = {0: "helm", 1: "chest", 2: "gauntlet", 3: "leg"}
ARMOR_DAMAGE_CUT_FIELDS = {
    "phy": "neutralDamageCutRate",
    "slash": "slashDamageCutRate",
    "strike": "blowDamageCutRate",
    "pierce": "thrustDamageCutRate",
    "mag": "magicDamageCutRate",
    "fir": "fireDamageCutRate",
    "lit": "thunderDamageCutRate",
    "hol": "darkDamageCutRate",
}
ARMOR_RESISTANCE_FIELDS = {
    "immunity": "resistPoison",
    "robustness": "resistBlood",
    "focus": "resistSleep",
    "vitality": "resistCurse",
    "frost": "resistFreeze",
    "disease": "resistDisease",
    "madness": "resistMadness",
}

AEC_DAMAGE_NAMES = {
    "0": "Physics", "1": "Magic", "2": "Fire", "3": "Thunder", "4": "Dark",
}
AEC_STAT_NAMES = {
    "str": "Strength", "dex": "Dexterity", "int": "Magic",
    "fai": "Faith", "arc": "Luck",
}
SWORD_ART_ACTION_FIELDS = {
    "L2": "useMagicPoint_L2",
    "R1 follow-up": "useMagicPoint_R1",
    "R2 follow-up": "useMagicPoint_R2",
    "L1": "useMagicPoint_L1",
}


def _name_key(value: str) -> str:
    value = unicodedata.normalize("NFKD", value or "")
    return "".join(c for c in value if not unicodedata.combining(c)).casefold().replace("’", "'").strip()


def _canonical_json(value) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _member_name(archive: zipfile.ZipFile, suffix: str) -> str:
    normalized_suffix = suffix.replace("\\", "/").lstrip("/")
    return next(
        name for name in archive.namelist()
        if name.replace("\\", "/").lstrip("/").endswith(normalized_suffix)
    )


def _load_export(archive: zipfile.ZipFile, label: str, category: str) -> dict:
    suffix = f"/{label}_{category}.json"
    matches = [
        name for name in archive.namelist()
        if name.replace("\\", "/").endswith(suffix)
    ]
    # Formula handoffs contain both compact combat contracts and complete
    # regulation exports with the same basename. Builder releases must always
    # consume the complete decoded regulation row.
    name = next((
        name for name in matches
        if "/regulation_exports/" in name.replace("\\", "/")
    ), matches[0])
    return json.loads(archive.read(name))


def _load_prior_diff(archive: zipfile.ZipFile, category: str) -> dict:
    name = _member_name(
        archive, f"/diffs_vs_err_2_2_9_5/{category}_diffs.json"
    )
    payload = json.loads(archive.read(name))
    return payload["mods"][0]


def _validate_manifest(archive: zipfile.ZipFile) -> tuple[str, int, dict[str, str]]:
    manifest_name = _member_name(archive, "/manifest_files.json")
    manifest_bytes = archive.read(manifest_name)
    manifest = json.loads(manifest_bytes)
    entries = manifest.get("files", []) if isinstance(manifest, dict) else manifest
    base = manifest_name.replace("\\", "/").rsplit("/", 1)[0]
    normalized = {name.replace("\\", "/"): name for name in archive.namelist()}
    verified = {}
    external = []
    for entry in entries:
        relative = (entry.get("file") or entry.get("path") or "").replace("\\", "/")
        if not relative:
            raise RuntimeError("Manifest entry has no path")
        # A manifest cannot reliably hash itself. The September handoff also
        # lists two MSB probe files that are intentionally delivered in the
        # separate err_2_3_2_2_msb_maps.zip archive.
        if relative == "manifest_files.json":
            continue
        if relative.startswith("msb_maps_probe/"):
            external.append(relative)
            continue
        key = f"{base}/{relative}" if base else relative
        member = normalized.get(key) or normalized.get(relative)
        if member is None:
            raise RuntimeError(f"Manifest member is missing: {relative}")
        digest = hashlib.sha256()
        size = 0
        with archive.open(member) as source:
            for chunk in iter(lambda: source.read(4 * 1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
        expected = str(entry["sha256"]).casefold()
        if digest.hexdigest() != expected or size != entry["bytes"]:
            raise RuntimeError(f"Manifest validation failed: {relative}")
        verified[relative] = expected
    return (
        _sha256_bytes(manifest_bytes),
        len(verified),
        verified,
    )


def _validate_change_report(
    archive: zipfile.ZipFile,
) -> tuple[dict, str, int, dict[str, str]]:
    """Validate the self-describing 2.3.4.0+ handoff file inventory."""
    report_name = next(
        name for name in archive.namelist()
        if name.replace("\\", "/").endswith("_change_report.json")
    )
    report_bytes = archive.read(report_name)
    report = json.loads(report_bytes)
    names = {name.replace("\\", "/"): name for name in archive.namelist()}
    verified = {}
    for relative, expected in report.get("files", {}).items():
        normalized = relative.replace("\\", "/")
        member = names.get(normalized)
        if member is None:
            raise RuntimeError(f"Change-report member is missing: {relative}")
        digest = hashlib.sha256()
        size = 0
        with archive.open(member) as source:
            for chunk in iter(lambda: source.read(4 * 1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
        if size != int(expected["bytes"]) or digest.hexdigest() != str(expected["sha256"]).casefold():
            raise RuntimeError(f"Change-report validation failed: {relative}")
        verified[Path(normalized).name] = digest.hexdigest()
    return report, _sha256_bytes(report_bytes), len(verified), verified


def _validate_delta_summary(
    archive: zipfile.ZipFile,
) -> tuple[dict, str, int, dict[str, str]]:
    """Load a 2.3.4.1+ self-describing regulation delta handoff.

    These archives are pinned by their outer archive digest and ship a compact
    from-version diff instead of the older per-member change-report inventory.
    Hash the two regulation sources used by the published AoW contract here;
    every loaded table is additionally row-count checked below.
    """
    summary_name = next(
        name for name in archive.namelist()
        if name.replace("\\", "/").endswith("_diff_summary.json")
    )
    summary_bytes = archive.read(summary_name)
    summary = json.loads(summary_bytes)
    filename = Path(summary_name).name
    label = filename.split("_from_", 1)[0]
    source_hashes = {}
    for category in ("ash_of_war", "sword_arts"):
        suffix = f"/{label}_{category}.json"
        member = next(
            name for name in archive.namelist()
            if "/regulation_exports/" in name.replace("\\", "/")
            and name.replace("\\", "/").endswith(suffix)
        )
        source_hashes[Path(member).name] = _sha256_bytes(archive.read(member))
    return (
        {"new_label": label, "params": summary},
        _sha256_bytes(summary_bytes),
        len(source_hashes),
        source_hashes,
    )


def _validate_deep_site_handoff(
    archive: zipfile.ZipFile,
) -> tuple[dict, str, int, dict[str, str]]:
    """Validate the ERR 2.3.5.0 full-site handoff and combat manifest.

    Unlike the earlier handoffs, 2.3.5.0 ships a deep audit document plus a
    manifest for the compact combat contracts.  The full regulation exports
    are row-count/source-hash pinned by that audit document.
    """
    deep_name = _member_name(archive, "/docs/err_2_3_5_0_deep_site_handoff.json")
    deep_bytes = archive.read(deep_name)
    deep = json.loads(deep_bytes)
    if "ERR 2.3.5.0" not in str(deep.get("purpose") or ""):
        raise RuntimeError("Expected an ERR 2.3.5.0 deep site handoff")

    coverage = {
        str(entry["category"]): entry
        for entry in deep.get("category_coverage", [])
    }
    source_hashes = {}
    for category, entry in coverage.items():
        suffix = f"/err_2_3_5_0_{category}.json"
        member = next(
            name for name in archive.namelist()
            if "/regulation_exports/" in name.replace("\\", "/")
            and name.replace("\\", "/").endswith(suffix)
        )
        payload = json.loads(archive.read(member))
        if int(payload.get("row_count", -1)) != int(entry["row_count"]):
            raise RuntimeError(f"2.3.5.0 {category} row-count mismatch")
        source_hashes[Path(member).name] = str(entry["source_sha256"])

    manifest_name = _member_name(
        archive,
        "/err_2_3_5_0_combat_contract_manifest.json",
    )
    manifest_bytes = archive.read(manifest_name)
    manifest = json.loads(manifest_bytes)
    base = manifest_name.replace("\\", "/").rsplit("/", 1)[0]
    normalized = {name.replace("\\", "/"): name for name in archive.namelist()}
    for entry in manifest.get("datasets", []):
        relative = str(entry["file"])
        member = normalized.get(f"{base}/{relative}")
        if member is None:
            raise RuntimeError(f"Combat-contract member is missing: {relative}")
        raw = archive.read(member)
        if len(raw) != int(entry["bytes"]):
            raise RuntimeError(f"Combat-contract size mismatch: {relative}")
        if _sha256_bytes(raw) != str(entry["sha256"]):
            raise RuntimeError(f"Combat-contract SHA-256 mismatch: {relative}")
        payload = json.loads(raw)
        if len(payload.get("rows", [])) != int(entry["row_count"]):
            raise RuntimeError(f"Combat-contract row-count mismatch: {relative}")

    diff_by_category = {
        str(entry["category"]): {
            "new": int(entry["new_rows"]),
            "added": int(entry["added_count"]),
            "changed": int(entry["changed_count"]),
            "removed": int(entry["removed_count"]),
        }
        for entry in deep.get("combat_contract_diff_vs_err_2_3_4_1", [])
    }
    weapon_details = (
        deep.get("combat_contract_diff_details_sample", {})
        .get("weapon", {})
    )
    diff_by_category.setdefault("weapon", {})["added_ids"] = [
        int(row["id"]) for row in weapon_details.get("added", [])
    ]
    return (
        {
            "new_label": "err_2_3_5_0",
            "params": diff_by_category,
            "deep_handoff": deep,
        },
        _sha256_bytes(manifest_bytes),
        len(manifest.get("datasets", [])),
        source_hashes,
    )


def _validate_complete_site_handoff(
    archive: zipfile.ZipFile,
) -> tuple[dict, str, int, dict[str, str]]:
    """Validate the atomic 2.3.5.2+ complete-site handoff format."""
    handoff_name = next(
        name for name in archive.namelist()
        if name.replace("\\", "/").endswith("_site_handoff.json")
        and not name.replace("\\", "/").endswith("_site_handoff_manifest.json")
    )
    handoff = json.loads(archive.read(handoff_name))
    if handoff.get("schema") != "questlog.soulslike.regulation_site_handoff.v1":
        raise StopIteration

    version = str(handoff["version"])
    label = "err_" + version.replace(".", "_")
    manifest_name = next(
        name for name in archive.namelist()
        if name.replace("\\", "/").endswith("_site_handoff_manifest.json")
    )
    manifest_bytes = archive.read(manifest_name)
    manifest = json.loads(manifest_bytes)
    members = {name.replace("\\", "/"): name for name in archive.namelist()}
    source_hashes = {}
    for entry in manifest.get("files", []):
        relative = str(entry["path"]).replace("\\", "/")
        member = members.get(relative)
        if member is None:
            raise RuntimeError(f"Complete handoff member is missing: {relative}")
        digest = hashlib.sha256()
        size = 0
        with archive.open(member) as source:
            for chunk in iter(lambda: source.read(4 * 1024 * 1024), b""):
                digest.update(chunk)
                size += len(chunk)
        if size != int(entry["bytes"]) or digest.hexdigest() != str(entry["sha256"]):
            raise RuntimeError(f"Complete handoff verification failed: {relative}")
        if relative.startswith("regulation/"):
            source_hashes[Path(relative).name] = digest.hexdigest()

    param_categories = {
        "CalcCorrectGraph": "calc_correct_graph",
        "EquipParamGem": "ash_of_war",
        "EquipParamGoods": "goods",
        "EquipParamWeapon": "weapon",
        "SpEffectParam": "sp_effect",
        "SwordArtsParam": "sword_arts",
    }
    params = {}
    for entry in handoff.get("row_deltas", []):
        category = param_categories.get(str(entry.get("param")))
        if not category:
            continue
        params[category] = {
            "new": int(entry["new_row_count"]),
            "added": int(entry["added_count"]),
            "changed": int(entry["changed_count"]),
            "removed": int(entry["removed_count"]),
            "added_ids": [],
        }
    return (
        {
            "new_label": label,
            "params": params,
            "complete_handoff": handoff,
        },
        _sha256_bytes(manifest_bytes),
        len(manifest.get("files", [])),
        source_hashes,
    )


def _variant(row: dict, previous: dict) -> dict:
    fields = row["fields"]
    physical_attack_types = [
        damage_type
        for damage_type, field in PHYSICAL_ATTACK_TYPE_FIELDS
        if bool(fields.get(field))
    ]
    return {
        # Preserve audited presentation/classification and derived status
        # fields that are not owned by EquipParamWeapon itself.
        **previous,
        "requirements": {
            stat: fields[field] for stat, field in REQUIREMENT_FIELDS.items()
            if fields.get(field, 0)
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
            if int(fields.get(field, 0)) != 0
        },
        "reinforce_type_id": int(fields["reinforceTypeId"]),
        "max_upgrade": previous.get("max_upgrade", 25),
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


def _reinforce_export(rows: dict[int, dict], profile_ids: set[int]) -> dict:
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
                    key: round(float(fields[field]), 6)
                    for key, field in REINFORCE_ATTACK_FIELDS.items()
                },
                "scaling": {
                    key: round(float(fields[field]), 6)
                    for key, field in REINFORCE_SCALING_FIELDS.items()
                },
            })
        if not levels:
            raise RuntimeError(f"Missing reinforcement profile {profile_id}")
        result[str(profile_id)] = {
            "levels": levels, "max_level": len(levels) - 1,
            "attack": levels[-1]["attack"], "scaling": levels[-1]["scaling"],
        }
    return result


def _evaluate_curve(fields: dict, *, derived: bool = False) -> list:
    stages = [
        {
            "max": float(fields[f"stageMaxVal{index}"]),
            "grow": float(fields[f"stageMaxGrowVal{index}"]) / (1 if derived else 100),
            "adjust": float(fields[f"adjPt_maxGrowVal{index}"]),
        }
        for index in range(5)
    ]
    values = [0] * 150
    for index in range(1, len(stages)):
        previous = stages[index - 1]
        stage = stages[index]
        minimum = 1 if index == 1 else math.floor(previous["max"]) + 1
        maximum = min(
            149,
            149 if index == len(stages) - 1 else math.floor(stage["max"]),
        )
        for attribute in range(minimum, maximum + 1):
            denominator = stage["max"] - previous["max"]
            ratio = 1 if denominator == 0 else (attribute - previous["max"]) / denominator
            ratio = max(0, min(1, ratio))
            if previous["adjust"] > 0:
                ratio **= previous["adjust"]
            elif previous["adjust"] < 0:
                ratio = 1 - (1 - ratio) ** -previous["adjust"]
            value = previous["grow"] + (stage["grow"] - previous["grow"]) * ratio
            values[attribute] = math.floor(value) if derived else value
    return values


def _curve_export(rows: list[dict]) -> dict:
    return {
        str(int(row["id"])): _evaluate_curve(row["fields"])
        for row in rows
    }


def _derived_curve_export(rows: list[dict], current: dict) -> dict:
    by_id = {int(row["id"]): row["fields"] for row in rows}
    result = dict(current)
    for name, row_id in {
        "vigor_hp": 100,
        "mind_fp": 101,
        "endurance_stamina": 104,
    }.items():
        if row_id in by_id:
            result[name] = _evaluate_curve(by_id[row_id], derived=True)
    return result


def _aec_export(rows: list[dict]) -> dict:
    result = {}
    for row in rows:
        fields = row["fields"]
        damage_values = {}
        for damage, damage_name in AEC_DAMAGE_NAMES.items():
            attributes = {}
            for stat, stat_name in AEC_STAT_NAMES.items():
                if not fields.get(f"is{stat_name}Correct_by{damage_name}"):
                    continue
                overwrite = fields.get(
                    f"overwrite{stat_name}CorrectRate_by{damage_name}", -1
                )
                attributes[stat] = True if overwrite == -1 else overwrite / 100
            if attributes:
                damage_values[damage] = attributes
        result[str(int(row["id"]))] = damage_values
    return result


def _sword_arts_export(rows: list[dict]) -> dict[int, dict]:
    result = {}
    for row in rows:
        fields = row["fields"]
        costs = [
            {"input": label, "cost": int(fields.get(field, -1))}
            for label, field in SWORD_ART_ACTION_FIELDS.items()
            if int(fields.get(field, -1)) >= 0
        ]
        result[int(row["id"])] = {
            "text_id": int(fields.get("textId", 0)),
            "fp_costs": costs,
            "fp_cost": next(
                (entry["cost"] for entry in costs if entry["input"] == "L2"),
                costs[0]["cost"] if costs else None,
            ),
        }
    return result


def _refresh_sword_art_values(game: dict, sword_arts: dict[int, dict]) -> None:
    for ash in game["ashes"].values():
        values = sword_arts.get(int(ash.get("sword_arts_id", -1)))
        if values:
            ash.update(values)
    for rule in game["weapon_rules"].values():
        native = rule.get("native_skill") or {}
        values = sword_arts.get(int(native.get("sword_arts_id", -1)))
        if values:
            native.update(values)


def _refresh_stance_contacts(value, attack_rows: dict[int, dict]) -> None:
    """Refresh stance contacts that are pinned to exact AtkParam_Pc IDs."""
    if isinstance(value, dict):
        contacts = value.get("contacts")
        if isinstance(contacts, list):
            for contact in contacts:
                row = attack_rows.get(int(contact.get("source_id") or -1))
                if not row:
                    continue
                fields = row.get("fields") or {}
                contact["weapon_multiplier"] = round(
                    float(fields.get("atkSuperArmorCorrection") or 0) / 100,
                    6,
                )
                contact["flat_stance"] = round(
                    float(fields.get("atkSuperArmor") or 0), 6,
                )
            value["weapon_multiplier"] = round(sum(
                float(contact.get("weapon_multiplier") or 0)
                for contact in contacts
            ), 6)
            value["flat_stance"] = round(sum(
                float(contact.get("flat_stance") or 0)
                for contact in contacts
            ), 6)
        for child in value.values():
            _refresh_stance_contacts(child, attack_rows)
    elif isinstance(value, list):
        for child in value:
            _refresh_stance_contacts(child, attack_rows)


def refresh_stance_release(
    archive_path: Path, stance_path: Path, version: str, report: dict,
) -> dict:
    stance = json.loads(stance_path.read_text(encoding="utf-8"))
    label = "err_" + version.replace(".", "_")
    with zipfile.ZipFile(archive_path) as archive:
        attacks = _load_export(archive, label, "atk_pc")
    attack_rows = {int(row["id"]): row for row in attacks["rows"]}
    err = stance["games"]["err"]
    _refresh_stance_contacts(err, attack_rows)
    err["calculation_release"] = version
    err["stance_source_release"] = version
    err["source_archive"] = archive_path.name
    err["source_archive_sha256"] = hashlib.sha256(
        archive_path.read_bytes()
    ).hexdigest()
    err["source_manifest_sha256"] = report["manifest_sha256"]
    return stance


def build_release(archive_path: Path, current_path: Path, additions_path: Path,
                  aow_path: Path) -> tuple[dict, dict, dict]:
    current = json.loads(current_path.read_text(encoding="utf-8"))
    if additions_path.exists():
        additions = json.loads(additions_path.read_text(encoding="utf-8"))
        # Additions are a fallback for rows absent from an older baseline. Do
        # not replace a newer, regulation-ID-pinned weapon with the older
        # partial compatibility record.
        current_weapons = current.setdefault("weapons", {})
        for name, variants in additions.get("weapons", {}).items():
            existing = current_weapons.setdefault(name, {})
            for affinity, values in variants.items():
                existing.setdefault(affinity, values)
    aow = json.loads(aow_path.read_text(encoding="utf-8"))

    with zipfile.ZipFile(archive_path) as archive:
        try:
            manifest_sha, manifest_entries, source_hashes = _validate_manifest(archive)
            change_report = None
            label = "err_2_3_2_2"
        except StopIteration:
            try:
                change_report, manifest_sha, manifest_entries, source_hashes = _validate_change_report(archive)
            except StopIteration:
                try:
                    change_report, manifest_sha, manifest_entries, source_hashes = _validate_delta_summary(archive)
                except StopIteration:
                    try:
                        change_report, manifest_sha, manifest_entries, source_hashes = _validate_deep_site_handoff(archive)
                    except StopIteration:
                        change_report, manifest_sha, manifest_entries, source_hashes = _validate_complete_site_handoff(archive)
            label = str(change_report["new_label"])
        exports = {
            category: _load_export(archive, label, category)
            for category in (
                "weapon", "armor", "talisman", "goods", "magic",
                "ash_of_war", "sp_effect", "reinforce_weapon",
                "reinforce_protector", "class", "player_common",
                "attack_element_correct", "calc_correct_graph", "sword_arts",
            )
        }
        if change_report is None:
            prior_diffs = {
                category: _load_prior_diff(archive, category)
                for category in exports
            }
            added_weapon_ids = {
                int(row["id"]) for row in prior_diffs["weapon"].get("added", [])
            }
            changed_gem_rows = prior_diffs["ash_of_war"]["changed_count"]
        else:
            prior_diffs = change_report["params"]
            added_weapon_ids = {
                int(row_id) for row_id in prior_diffs["weapon"].get("added_ids", [])
            }
            changed_gem_rows = int(
                (prior_diffs.get("ash_of_war") or {}).get("changed", 0)
            )
        for category, delta in prior_diffs.items():
            if category not in exports or not isinstance(delta, dict):
                continue
            expected_rows = delta.get("new")
            if expected_rows is not None and int(expected_rows) != int(
                exports[category].get("row_count", -1)
            ):
                raise RuntimeError(
                    f"{label} {category} row-count mismatch: "
                    f"expected {expected_rows}, loaded "
                    f"{exports[category].get('row_count')}"
                )
        archive_entries = len(archive.namelist())

    version = label.removeprefix("err_").replace("_", ".")
    archive_sha = hashlib.sha256(archive_path.read_bytes()).hexdigest()

    weapon_rows = {row["id"]: row for row in exports["weapon"]["rows"]}
    reinforce_rows = {row["id"]: row for row in exports["reinforce_weapon"]["rows"]}
    rule_by_key = {
        _name_key(name): values
        for name, values in aow["games"]["err"]["weapon_rules"].items()
    }
    missing_weapon_names = []
    profile_ids = set()
    weapons = {}
    for name, variants in current["weapons"].items():
        updated = {}
        for affinity_name, previous in variants.items():
            # The previous audited release pins every published variant to an
            # exact regulation row. Refresh that row directly: starter and
            # locked-skill weapons legitimately have no AoW mounting rule.
            row_id = int(previous["regulation_id"])
            row = weapon_rows.get(row_id)
            if row is None:
                raise RuntimeError(f"Missing {name} / {affinity_name} row {row_id}")
            value = _variant(row, previous)
            profile_ids.add(value["reinforce_type_id"])
            updated[affinity_name] = value
        weapons[name] = updated

    if version == "2.3.5.0" and "Brass Dagger" in weapons:
        # The supplied 2.3.5.0 FMG identifies row 1150000 as Erdsteel Dagger.
        # Remove the stale site label instead of preserving it as an alias.
        if "Erdsteel Dagger" in weapons:
            raise RuntimeError("Duplicate row 1150000 weapon labels")
        weapons["Erdsteel Dagger"] = weapons.pop("Brass Dagger")

    reinforce = _reinforce_export(reinforce_rows, profile_ids)
    for variants in weapons.values():
        for variant in variants.values():
            variant["max_upgrade"] = reinforce[str(variant["reinforce_type_id"])]["max_level"]

    sp_effect_rows = {row["id"]: row for row in exports["sp_effect"]["rows"]}
    armor_effect_fields = {
        int(effect_id): effect_row["fields"]
        for effect_id, effect_row in sp_effect_rows.items()
    }
    armor_rows = {row["id"]: row for row in exports["armor"]["rows"]}
    armor = {}
    for name, previous in current.get("armor", {}).items():
        row = armor_rows.get(int(previous["regulation_id"]))
        if row is None:
            continue
        fields = row["fields"]
        slot = ARMOR_SLOTS.get(int(fields.get("protectorCategory", 4)))
        if slot:
            armor[name] = {
                "regulation_id": row["id"], "type": slot,
                # Match the in-game armor sheet and avoid exposing raw
                # IEEE-754 artifacts such as 5.199999809265137.
                "weight": round(float(fields.get("weight", 0)), 1),
                "poise": round(float(fields.get("toughnessCorrectRate", 0)) * 1000, 3),
                # Keep the source float. ERR sums the per-piece correction
                # rates before converting the aggregate to displayed poise;
                # rounding each piece first loses values such as 47 -> 48.
                "poise_rate": float(fields.get("toughnessCorrectRate", 0)),
                "resident_sp_effect_id": int(fields.get("residentSpEffectId", -1)),
                "passive": armor_passive(
                    fields,
                    armor_effect_fields,
                    known_effect_descriptions=ERR_ARMOR_MARKER_DESCRIPTIONS,
                    known_subcategories=ERR_ARMOR_SUBCATEGORY_DESCRIPTIONS,
                    known_effect_modifiers=ERR_ARMOR_EFFECT_MODIFIERS,
                ),
                "defense": {
                    damage: round(
                        (1 - float(fields.get(field, 1))) * 100, 3
                    )
                    for damage, field in ARMOR_DAMAGE_CUT_FIELDS.items()
                },
                "resistances": {
                    resistance: int(fields.get(field, 0))
                    for resistance, field in ARMOR_RESISTANCE_FIELDS.items()
                },
            }

    talisman_rows = {row["id"]: row for row in exports["talisman"]["rows"]}
    talismans = {}
    for name, previous in current.get("talismans", {}).items():
        row = talisman_rows.get(int(previous["regulation_id"]))
        if row is None:
            continue
        fields = row["fields"]
        effect = sp_effect_rows.get(int(fields.get("refId", -1)), {"fields": {}})["fields"]
        talismans[name] = {
            **previous, "regulation_id": row["id"],
            "weight": round(float(fields.get("weight", 0)), 3),
            "equip_load_mult": round(
                float(effect.get("equipWeightChangeRate", 1)), 6
            ),
        }

    weight_sources = {
        "fortunes": {
            name: round(float(sp_effect_rows[row_id]["fields"].get(
                "equipWeightChangeRate", 1
            )), 6)
            for name, row_id in {
                "Barbarian": 9010000, "Sentinel": 9018000,
                "Dynasts": 9027000, "Bulwark": 9033000,
            }.items()
        },
        "crystal_tears": {
            "Winged Crystal Tear": round(float(
                sp_effect_rows[511012]["fields"].get(
                    "equipWeightChangeRate", 1
                )
            ), 6),
        },
    }

    class_rows = {row["id"]: row for row in exports["class"]["rows"]}
    classes = []
    class_names = {
        int(previous["regulation_id"]): previous["name"]
        for previous in current["classes"]
    }
    if version == "2.3.5.0":
        deep = change_report.get("deep_handoff", {})
        class_names.update({
            int(row["id"]): str(row["name"])
            for row in deep.get("class_checks", {}).get("rows", [])
            if row.get("present") and row.get("name")
        })
    for row_id, class_name in sorted(class_names.items()):
        row = class_rows[row_id]
        fields = row["fields"]
        classes.append({
            "regulation_id": row["id"], "name": class_name,
            "level": int(fields["soulLv"]),
            **{name: int(fields[field]) for name, field in CLASS_STAT_FIELDS.items()},
        })

    magic = {}
    for row in exports["magic"]["rows"]:
        raw_name = str(row.get("name") or "")
        if not raw_name:
            continue
        name = raw_name.split("]", 1)[-1].strip() if raw_name.startswith("[") else raw_name
        fields = row["fields"]
        # Keep the primary inventory/cast row when Paramdex repeats a label.
        magic.setdefault(name, {
            "regulation_id": row["id"], "fp_cost": fields.get("mp", 0),
            "stamina_cost": fields.get("stamina", 0),
            "slots": fields.get("slotLength", 0),
            "requirements": {
                "int": fields.get("requirementIntellect", 0),
                "fai": fields.get("requirementFaith", 0),
                "arc": fields.get("requirementLuck", 0),
            },
        })

    usable_unnamed = []
    known_ids = {int(rule["regulation_id"]) for rule in rule_by_key.values()}
    added_ids = added_weapon_ids
    for row in exports["weapon"]["rows"]:
        fields = row["fields"]
        if (row["id"] in added_ids and row["id"] % 10000 == 0
                and not row.get("name")
                and row["id"] not in known_ids
                and (fields.get("rightHandEquipable") or fields.get("leftHandEquipable"))):
            usable_unnamed.append({
                "regulation_id": row["id"], "icon_id": fields.get("iconId"),
                "model_id": fields.get("equipModelId"),
                "reinforce_type_id": fields.get("reinforceTypeId"),
            })

    release = {
        **current,
        "regulation_version": version,
        # The 2.3.4.1 handoff does not publish the packed regulation.bin hash.
        # Use the immutable outer handoff digest as the release identity and
        # state that scope explicitly instead of carrying a stale older hash.
        "regulation_sha256": archive_sha,
        "regulation_sha256_scope": (
            "source handoff archive; packed regulation.bin hash not supplied"
        ),
        "source_release": f"ERR {version}",
        "source_archive_sha256": archive_sha,
        "source_archive_entries": archive_entries,
        "source_manifest_sha256": manifest_sha,
        "source_manifest_entries": manifest_entries,
        "source_row_counts": {
            category: export["row_count"]
            for category, export in exports.items()
        },
        "weapons": dict(sorted(weapons.items())), "armor": dict(sorted(armor.items())),
        "talismans": dict(sorted(talismans.items())), "classes": classes,
        "magic": dict(sorted(magic.items())), "reinforce": reinforce,
        "aec": _aec_export(exports["attack_element_correct"]["rows"]),
        "curves": _curve_export(exports["calc_correct_graph"]["rows"]),
        "derived_curves": _derived_curve_export(
            exports["calc_correct_graph"]["rows"], current.get("derived_curves", {})
        ),
        "weight_sources": weight_sources,
        "coverage": {
            **current.get("coverage", {}),
            "name_source": (
                "Current handoff FMG names where supplied; otherwise prior "
                f"audited names joined by stable IDs verified against ERR {version}"
            ),
            "named_weapon_calculations": len(weapons),
            "weapon_variants": sum(len(value) for value in weapons.values()),
            "armor": len(armor), "talismans": len(talismans),
            "named_magic_rows": len(magic),
            "unidentified_usable_weapon_rows": len(usable_unnamed),
            "message_bundle_required_for_unidentified_names": True,
            "map_placements_packaged_separately": True,
            "map_dataset": "err_maps",
        },
    }
    crystal_tears = release.setdefault("crystal_tears", {})
    for name, overlay in ERR_DETERMINISTIC_PHYSICK_OVERLAYS.items():
        crystal_tears[name] = {
            **crystal_tears.get(name, {}), **deepcopy(overlay),
        }
    if version in {"2.3.5.0", "2.3.5.2"}:
        release["armor_combat_contract"] = (
            f"ERR {version} EquipParamProtector resident effects resolved "
            f"against the {version} SpEffectParam contract"
        )
        release["weapon_status_model"] = {
            **release.get("weapon_status_model", {}),
            "regulation_version": version,
            "verification": (
                f"All published status-bearing variants were rejoined to "
                f"the complete ERR {version} sources by regulation ID."
            ),
        }
        auxiliary = deepcopy(release.get("auxiliary_param_sources", {}))
        for param, category in {
            "EquipParamGoods": "goods",
            "EquipParamProtector": "armor",
            "EquipParamWeapon": "weapon",
            "SpEffectParam": "sp_effect",
        }.items():
            deep_coverage = change_report.get("deep_handoff", {}).get(
                "category_coverage", []
            )
            if category in {entry["category"] for entry in deep_coverage}:
                source = next(
                    entry for entry in deep_coverage
                    if entry["category"] == category
                )
                auxiliary[param] = {
                    "numeric_source": f"exact ERR {version} regulation PARAM",
                    "sha256": source["source_sha256"],
                }
            elif f"{label}_{category}.json" in source_hashes:
                auxiliary[param] = {
                    "numeric_source": (
                        f"checksum-verified ERR {version} complete regulation export"
                    ),
                    "sha256": source_hashes[f"{label}_{category}.json"],
                }
        release["auxiliary_param_sources"] = auxiliary
        release["combat_contract_manifest_sha256"] = manifest_sha
        release["combat_contract_verified_entries"] = manifest_entries

    # Refresh ERR Ash compatibility, weapon mounting flags, and SwordArts FP
    # data from the same version-pinned handoff.
    gem_rows = {row["id"]: row for row in exports["ash_of_war"]["rows"]}
    from build_soulslike_aow_regulation import (
        _allowed_affinities, _compatible_weapon_types,
        _err_enkindling_variants,
    )
    enkindling_variants = _err_enkindling_variants(
        exports["ash_of_war"]["rows"], AFFINITIES
    )
    for ash_name, ash in aow["games"]["err"]["ashes"].items():
        row = gem_rows.get(int(ash["regulation_id"]))
        if not row:
            continue
        fields = row["fields"]
        compatible = _compatible_weapon_types(fields)
        allowed = _allowed_affinities(fields, AFFINITIES)
        ash["compatible_weapon_types"] = compatible
        ash["allowed_affinities"] = allowed
        ash["affinity_id"] = int(fields.get("defaultWepAttr", 0))
        ash["affinity"] = AFFINITIES.get(ash["affinity_id"], f"Affinity {ash['affinity_id']}")
        variants = enkindling_variants.get(ash_name, [])
        for variant in variants:
            # Some Enkindling inventory rows intentionally omit the
            # repeated mount flags. Their parent Ash row remains the exact
            # compatibility authority.
            if not variant.get("compatible_weapon_types"):
                variant["compatible_weapon_types"] = list(compatible)
            if not variant.get("allowed_affinities"):
                variant["allowed_affinities"] = list(allowed)
        ash["enkindling_variants"] = variants

    err_weapon_rules = aow["games"]["err"]["weapon_rules"]
    for name, variants in weapons.items():
        if name in err_weapon_rules:
            continue
        standard = variants.get("Standard") or next(iter(variants.values()), None)
        if not standard:
            continue
        err_weapon_rules[name] = {
            "regulation_id": int(standard["regulation_id"]),
            "disable_gem_attr": False,
            "gem_mount_type": 0,
            "can_equip_standard_aow": False,
            "can_equip_legendary_enkindled_aow": False,
            "is_somber_upgrade": int(standard.get("max_upgrade", 25)) == 10,
            "max_upgrade": int(standard.get("max_upgrade", 25)),
            "native_skill": {
                "name": "", "text_id": -1, "sword_arts_id": -1,
                "fp_cost": None, "fp_costs": [],
                "stamina_cost": None, "stamina_costs": [],
            },
        }

    for name, rule in err_weapon_rules.items():
        row = weapon_rows.get(int(rule["regulation_id"]))
        if not row:
            continue
        fields = row["fields"]
        variants = weapons.get(name) or weapons.get(next((n for n in weapons if _name_key(n) == _name_key(name)), ""), {})
        standard = variants.get("Standard") or next(iter(variants.values()), {})
        max_upgrade = standard.get("max_upgrade", rule.get("max_upgrade"))
        disable_gem = bool(int(fields.get("disableGemAttr", 0)))
        mount_type = int(fields.get("gemMountType", 0))
        rule.update({
            "max_upgrade": max_upgrade,
            "is_somber_upgrade": max_upgrade == 10,
            "disable_gem_attr": disable_gem, "gem_mount_type": mount_type,
            "can_equip_standard_aow": (
                mount_type != 0
                and (not disable_gem or max_upgrade == 25)
            ),
            "can_equip_legendary_enkindled_aow": (
                max_upgrade == 10 and mount_type != 0 and disable_gem
                and name not in {
                    "Nox Ritual Dagger", "Asimi's Brand",
                    "Black Moon Greatsword",
                }
            ),
        })
        native = rule.setdefault("native_skill", {})
        native["sword_arts_id"] = int(fields.get("swordArtsParamId", -1))

    if version == "2.3.5.0":
        # Keep the AoW lookup under the current FMG name for the same row.
        aow["games"]["err"]["weapon_rules"].pop("Brass Dagger", None)

    sword_arts = _sword_arts_export(exports["sword_arts"]["rows"])
    _refresh_sword_art_values(aow["games"]["err"], sword_arts)

    aow["games"]["err"]["equip_param_gem_sha256"] = source_hashes[
        f"{label}_ash_of_war.json"
    ]
    aow["games"]["err"]["regulation_version"] = version
    aow["games"]["err"]["source_archive_sha256"] = archive_sha
    aow["games"]["err"]["verification_status"] = (
        "source_files_checksum_verified"
    )
    aow["games"]["err"]["source_manifest_sha256"] = manifest_sha
    aow["games"]["err"]["sword_arts_source_version"] = version
    aow["games"]["err"]["sword_arts_param_sha256"] = source_hashes[
        f"{label}_sword_arts.json"
    ]

    report = {
        "regulation_version": version, "manifest_sha256": manifest_sha,
        "counts": {category: export["row_count"] for category, export in exports.items()},
        "published": release["coverage"],
        "changed_ash_of_war_regulation_rows": changed_gem_rows,
        "unmapped_previous_weapon_names": missing_weapon_names,
        "unidentified_usable_weapons": usable_unnamed,
        "unnamed_added_rows": {
            category: [
                int(row["id"])
                for row in values.get("added", [])
                if isinstance(row, dict) and not str(row.get("name") or "").strip()
            ]
            for category, values in prior_diffs.items()
            if isinstance(values.get("added"), list) and any(
                isinstance(row, dict) and not str(row.get("name") or "").strip()
                for row in values.get("added", [])
            )
        },
        "combat_contract_diff": (
            change_report.get("deep_handoff", {}).get(
                "combat_contract_diff_vs_err_2_3_4_1", []
            )
            if isinstance(change_report, dict) else []
        ),
        "limitations": [
            "The handoff supplies verified FMG hits but not complete message bundles; remaining unnamed rows are not published under guessed names.",
        ] + ([
            f"{len(added_weapon_ids)} added weapon regulation rows are unnamed and are not published under guessed player-facing labels.",
        ] if added_weapon_ids else []),
    }
    return release, aow, report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("handoff", type=Path)
    parser.add_argument("--current", type=Path, required=True)
    parser.add_argument("--additions", type=Path, required=True)
    parser.add_argument("--aow", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--aow-output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--stance", type=Path)
    parser.add_argument("--stance-output", type=Path)
    args = parser.parse_args()
    release, aow, report = build_release(
        args.handoff, args.current, args.additions, args.aow
    )
    for path, value in ((args.output, release), (args.aow_output, aow), (args.report, report)):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_canonical_json(value) + b"\n")
    if args.stance or args.stance_output:
        if not args.stance or not args.stance_output:
            parser.error("--stance and --stance-output must be supplied together")
        stance = refresh_stance_release(
            args.handoff, args.stance, report["regulation_version"], report,
        )
        args.stance_output.write_bytes(_canonical_json(stance) + b"\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
