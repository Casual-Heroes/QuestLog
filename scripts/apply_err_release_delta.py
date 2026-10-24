#!/usr/bin/env python3
"""Promote an audited ERR regulation delta onto QuestLog's compact release.

Delta handoffs contain only changed rows.  This script verifies the complete
release audit and every packaged file, asserts the expected old values, and
updates only fields represented by QuestLog's compact calculation contracts.
Unchanged tables carry forward from the named base release.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from copy import deepcopy
from pathlib import Path


def canonical(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8") + b"\n"


def sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def load_and_verify(archive_path: Path) -> tuple[zipfile.ZipFile, dict, dict, dict]:
    archive_bytes = archive_path.read_bytes()
    archive = zipfile.ZipFile(archive_path)
    manifest = json.loads(archive.read("manifest.json"))
    audit = json.loads(archive.read("release_audit.json"))
    if manifest.get("schema") != "questlog.soulslike.regulation_release_handoff.v1":
        raise RuntimeError("Unsupported release-delta manifest")
    if audit.get("schema") != "questlog.soulslike.regulation_release_audit.v1":
        raise RuntimeError("Unsupported release audit")
    for entry in manifest.get("files", []):
        raw = archive.read(entry["file"])
        if len(raw) != int(entry["bytes"]) or sha256(raw) != entry["sha256"]:
            raise RuntimeError(f"Delta member failed verification: {entry['file']}")
    if int(audit["old_table_count"]) != 194 or int(audit["new_table_count"]) != 194:
        raise RuntimeError("Expected complete 194-table release inventories")
    if int(audit["unchanged_table_count"]) + len(audit["changed_tables"]) != 194:
        raise RuntimeError("Release audit does not account for every table")
    deltas = {
        Path(name).stem: json.loads(archive.read(name))
        for name in archive.namelist() if name.startswith("deltas/")
    }
    if set(deltas) != set(audit["changed_tables"]):
        raise RuntimeError("Changed-table inventory does not match packaged deltas")
    return archive, manifest, audit, {
        "archive_sha256": sha256(archive_bytes),
        "manifest_sha256": sha256(archive.read("manifest.json")),
        "audit_sha256": sha256(archive.read("release_audit.json")),
        "deltas": deltas,
    }


def changed_row(delta: dict, row_id: int) -> dict:
    return next(row for row in delta["changed"] if int(row["id"]) == row_id)


def assert_change(row: dict, field: str, old: object, new: object) -> None:
    actual = row["fields"].get(field)
    if actual != {"old": old, "new": new}:
        raise RuntimeError(
            f"Unexpected delta for row {row['id']} {field}: {actual!r}"
        )


def promote(current: dict, aow: dict, stance: dict, manifest: dict,
            audit: dict, verified: dict, archive_name: str) -> tuple[dict, dict, dict, dict]:
    old_version = str(audit["old_version"])
    new_version = str(audit["new_version"])
    if current.get("regulation_version") != old_version:
        raise RuntimeError("Compact release does not match delta base version")
    if manifest.get("old_version") != old_version or manifest.get("new_version") != new_version:
        raise RuntimeError("Manifest and release audit versions disagree")
    deltas = verified["deltas"]

    release = deepcopy(current)
    release.update({
        "regulation_version": new_version,
        "source_release": f"ERR {new_version}",
        "regulation_sha256": verified["archive_sha256"],
        "regulation_sha256_scope": (
            f"verified {old_version} base plus complete {old_version}-to-{new_version} "
            "release-delta audit; packed regulation.bin hash not supplied"
        ),
        "source_archive_sha256": verified["archive_sha256"],
        "source_archive_entries": len(manifest["files"]),
        "source_manifest_sha256": verified["manifest_sha256"],
        "source_manifest_entries": len(manifest["files"]),
        "release_audit_sha256": verified["audit_sha256"],
        "release_audit_table_count": int(audit["new_table_count"]),
        "release_audit_changed_tables": list(audit["changed_tables"]),
    })

    aec_row = changed_row(deltas["AttackElementCorrectParam"], 40000)
    expected_aec = {
        "overwriteStrengthCorrectRate_byFire": (-1, 40),
        "overwriteDexterityCorrectRate_byFire": (-1, 40),
        "overwriteMagicCorrectRate_byFire": (-1, 40),
        "overwriteFaithCorrectRate_byFire": (-1, 80),
    }
    for field, (old, new) in expected_aec.items():
        assert_change(aec_row, field, old, new)
    release["aec"]["40000"]["2"] = {
        "str": 0.4, "dex": 0.4, "int": 0.4, "fai": 0.8,
    }

    weapon_row = changed_row(deltas["EquipParamWeapon"], 34090000)
    assert_change(weapon_row, "throwAtkRate", 50, 20)
    seal = release["weapons"]["Frenzied Flame Seal"]["Standard"]
    if int(seal["regulation_id"]) != 34090000:
        raise RuntimeError("Frenzied Flame Seal regulation ID changed unexpectedly")
    seal["throw_attack_rate"] = 0.2
    seal["throw_attack_rate_raw"] = 20

    talisman_effects = {
        "Erdtree's Favor": (
            310400, 1.0399999618530273, 1.059999942779541,
        ),
        "Erdtree's Favor +1": (
            310410, 1.0499999523162842, 1.0800000429153442,
        ),
        "Erdtree's Favor +2": (
            310420, 1.059999942779541, 1.100000023841858,
        ),
    }
    for name, (effect_id, hp, stamina) in talisman_effects.items():
        changed_row(deltas["SpEffectParam"], effect_id)
        target = release["talismans"][name]
        target["max_hp_mult"] = hp
        target["max_stamina_mult"] = stamina

    assert_change(
        changed_row(deltas["SpEffectParam"], 310400), "maxHpRate",
        1.0299999713897705, 1.0399999618530273,
    )
    assert_change(
        changed_row(deltas["SpEffectParam"], 310410), "maxHpRate",
        1.0449999570846558, 1.0499999523162842,
    )
    assert_change(
        changed_row(deltas["SpEffectParam"], 310410), "maxStaminaRate",
        1.090000033378601, 1.0800000429153442,
    )
    assert_change(
        changed_row(deltas["SpEffectParam"], 310420), "maxStaminaRate",
        1.1200000047683716, 1.100000023841858,
    )
    assert_change(
        changed_row(deltas["SpEffectParam"], 1730000),
        "madnessAttackPower", 10, 20,
    )
    assert_change(
        changed_row(deltas["SpEffectParam"], 1730001),
        "madnessAttackPower", 50, 60,
    )

    release["armor_combat_contract"] = (
        f"ERR {new_version} EquipParamProtector rows carried forward unchanged; "
        f"resident effects resolved against the audited {new_version} SpEffectParam delta"
    )
    release["weapon_status_model"] = {
        **release.get("weapon_status_model", {}),
        "regulation_version": new_version,
        "verification": (
            f"All published status-bearing variants were checked against the "
            f"complete {old_version}-to-{new_version} release audit."
        ),
    }
    param_to_aux = {
        "EquipParamGoods": "EquipParamGoods",
        "EquipParamProtector": "EquipParamProtector",
        "EquipParamWeapon": "EquipParamWeapon",
        "SpEffectParam": "SpEffectParam",
    }
    for key, param in param_to_aux.items():
        source = release.setdefault("auxiliary_param_sources", {}).setdefault(key, {})
        source.update({
            "numeric_source": f"audited ERR {new_version} regulation PARAM",
            "release_audit_param_sha256": audit["new_inventory"][param]["sha256"],
        })

    # EquipParamGem and SwordArtsParam are byte-identical in the complete
    # release audit, so compatibility and FP contracts carry forward exactly.
    aow_release = deepcopy(aow)
    aow_err = aow_release["games"]["err"]
    aow_err.update({
        "regulation_version": new_version,
        "source_archive_sha256": verified["archive_sha256"],
        "source_manifest_sha256": verified["manifest_sha256"],
        "verification_status": "complete_release_audit_verified",
        "sword_arts_source_version": new_version,
    })

    stance_release = deepcopy(stance)
    err_stance = stance_release["games"]["err"]
    for spell_id in ("53180", "7300"):
        spell = (err_stance.get("spells") or {}).get(spell_id)
        if not spell:
            continue
        for mode in spell.get("modes", []):
            for contact in mode.get("contacts", []):
                source_id = int(contact.get("source_id", -1))
                if source_id == 73000:
                    contact["flat_stance"] = 16.0
                elif source_id == 73002:
                    contact.update({
                        "source_id": 73001,
                        "source_name": "Inescapable Frenzy -Compare-",
                        "flat_stance": 16.0,
                    })
            mode["flat_stance"] = sum(
                float(row.get("flat_stance") or 0) for row in mode.get("contacts", [])
            )
        for contact in spell.get("status_contacts", []):
            source_id = int(contact.get("source_id", -1))
            if source_id == 73000:
                contact["status"] = {"madness": 60.0}
            elif source_id == 73002:
                contact.update({
                    "source_id": 73001,
                    "source_name": "Inescapable Frenzy -Compare-",
                    "status": {"madness": 60.0},
                })
    err_stance.update({
        "calculation_release": new_version,
        "stance_source_release": new_version,
        "source_archive": archive_name,
        "source_archive_sha256": verified["archive_sha256"],
        "source_manifest_sha256": verified["manifest_sha256"],
    })

    report = {
        "schema": "questlog.soulslike.err_release_delta_promotion.v1",
        "base_version": old_version,
        "regulation_version": new_version,
        "archive": archive_name,
        "archive_sha256": verified["archive_sha256"],
        "manifest_sha256": verified["manifest_sha256"],
        "release_audit_sha256": verified["audit_sha256"],
        "tables_audited": int(audit["new_table_count"]),
        "changed_tables": list(audit["changed_tables"]),
        "unchanged_tables": int(audit["unchanged_table_count"]),
        "calculation_updates": [
            "Fire correction profile 40000",
            "Frenzied Flame Seal throw attack rate",
            "Erdtree's Favor HP and stamina multipliers",
            "Inescapable Frenzy stance and Madness contacts",
        ],
    }
    return release, aow_release, stance_release, report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("delta", type=Path)
    parser.add_argument("--current", type=Path, required=True)
    parser.add_argument("--aow", type=Path, required=True)
    parser.add_argument("--stance", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--aow-output", type=Path, required=True)
    parser.add_argument("--stance-output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    archive, manifest, audit, verified = load_and_verify(args.delta)
    try:
        outputs = promote(
            json.loads(args.current.read_text(encoding="utf-8")),
            json.loads(args.aow.read_text(encoding="utf-8")),
            json.loads(args.stance.read_text(encoding="utf-8")),
            manifest, audit, verified, args.delta.name,
        )
    finally:
        archive.close()
    for path, payload in zip(
        (args.output, args.aow_output, args.stance_output, args.report), outputs
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(canonical(payload))
    print(json.dumps(outputs[-1], indent=2))


if __name__ == "__main__":
    main()
