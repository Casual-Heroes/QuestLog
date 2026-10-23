#!/usr/bin/env python3
"""Promote ERR 2.3.6.3 facts into QuestLog's compact calculation release."""

from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scripts.build_err_release_from_handoff import (
    ARMOR_DAMAGE_CUT_FIELDS,
    ARMOR_RESISTANCE_FIELDS,
    ARMOR_SLOTS,
    _variant,
)
from scripts.enrich_soulslike_armor_passives import (
    ERR_ARMOR_EFFECT_MODIFIERS,
    ERR_ARMOR_MARKER_DESCRIPTIONS,
    ERR_ARMOR_SUBCATEGORY_DESCRIPTIONS,
)
from scripts.soulslike_armor_passives import armor_passive


SITE_SHA256 = "c0f871079d3b0dff73a580116aa5682e09ced5f727007c3f9b1935f477b35013"
DELTA_SHA256 = "c26979d978465860f0d2cfd2017ef07fa8299ce3954dabbcfd5479df41205aa1"
PACKAGE_ROOT = "err_2_3_6_3_site_eldentracker_handoff_v2/"


def _new_weapon_presentation(source):
    fields = source.get("param") or {}
    skill = source.get("skill") or {}
    category = int(fields.get("weaponCategory") or 0)
    role = (
        "shields" if category == 12 else
        "ranged" if category in {8, 9, 10} else
        "casting" if category in {14, 15} else
        "melee"
    )
    max_upgrade = 0
    for level in range(1, 26):
        if int(fields.get(f"originEquipWep{level}", -1)) < 0:
            break
        max_upgrade = level
    return {
        "description": str(source.get("description") or ""),
        "caption": str(source.get("caption") or ""),
        "weapon_class": str(source.get("weapon_class") or ""),
        "skill_description": str(skill.get("description") or ""),
        "guard": {
            "physical": float(fields.get("physGuardCutRate") or 0),
            "magic": float(fields.get("magGuardCutRate") or 0),
            "fire": float(fields.get("fireGuardCutRate") or 0),
            "lightning": float(fields.get("thunGuardCutRate") or 0),
            "holy": float(fields.get("darkGuardCutRate") or 0),
            "guard_boost": float(fields.get("staminaGuardDef") or 0),
        },
        "max_upgrade": max_upgrade,
        "weapon_category_id": category,
        "weapon_role": role,
        "weapon_type_id": int(fields.get("wepType") or 0),
    }


def _add_new_weapon_rules(aow, additions, sword_arts):
    if aow is None:
        return
    game = aow["games"]["err"]
    rules = game.setdefault("weapon_rules", {})
    for source in additions:
        fields = source.get("param") or {}
        skill = source.get("skill") or {}
        sword_arts_id = int(fields.get("swordArtsParamId", -1))
        art = sword_arts.get(sword_arts_id, {})
        costs = [
            {"input": label, "cost": int(art[field])}
            for label, field in (
                ("L2", "useMagicPoint_L2"),
                ("R1 follow-up", "useMagicPoint_R1"),
                ("R2 follow-up", "useMagicPoint_R2"),
                ("L1", "useMagicPoint_L1"),
            )
            if int(art.get(field, -1)) >= 0
        ]
        max_upgrade = _new_weapon_presentation(source)["max_upgrade"]
        disable_gem = bool(int(fields.get("disableGemAttr", 0)))
        mount_type = int(fields.get("gemMountType", 0))
        rules[source["name"]] = {
            "regulation_id": int(source["id"]),
            "disable_gem_attr": disable_gem,
            "gem_mount_type": mount_type,
            "can_equip_standard_aow": mount_type != 0 and not disable_gem,
            "can_equip_legendary_enkindled_aow": (
                max_upgrade == 10 and mount_type != 0 and disable_gem
            ),
            "is_somber_upgrade": max_upgrade == 10,
            "max_upgrade": max_upgrade,
            "native_skill": {
                "name": str(skill.get("name") or ""),
                "text_id": int(art.get("textId", sword_arts_id)),
                "sword_arts_id": sword_arts_id,
                "fp_cost": next(
                    (row["cost"] for row in costs if row["input"] == "L2"),
                    costs[0]["cost"] if costs else None,
                ),
                "fp_costs": costs,
                "stamina_cost": None,
                "stamina_costs": [],
            },
        }
    game["regulation_version"] = "2.3.6.3"
    game["source_archive_sha256"] = SITE_SHA256


def _sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical(value):
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8") + b"\n"


def _atomic_write(path, content):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        mode="wb", dir=path.parent, prefix=f".{path.name}-",
        suffix=".tmp", delete=False,
    ) as stream:
        stream.write(content)
        temporary = Path(stream.name)
    temporary.chmod(0o644)
    temporary.replace(path)


def _delta_rows(bundle, table):
    payload = json.loads(bundle.read(f"deltas/{table}.json"))
    return payload, {
        int(row["id"]): row for section in ("added", "changed")
        for row in payload.get(section, [])
    }


def promote(current, site_archive, delta_archive, aow=None):
    if current.get("regulation_version") != "2.3.5.3":
        raise RuntimeError("The compact release is not the required ERR 2.3.5.3 base.")
    if _sha256(site_archive) != SITE_SHA256 or _sha256(delta_archive) != DELTA_SHA256:
        raise RuntimeError("An ERR 2.3.6.3 source archive hash is not approved.")

    with zipfile.ZipFile(site_archive) as site:
        items = json.loads(site.read(
            PACKAGE_ROOT + "data/normalized/items_public_v2.json"
        ))
        change_report = json.loads(site.read(PACKAGE_ROOT + "change_report.json"))
        validation = json.loads(site.read(
            PACKAGE_ROOT + "data/normalized/site_release_validation.json"
        ))
    if validation.get("release_status") != "site_ready" or not all(
        (validation.get("checks") or {}).values()
    ):
        raise RuntimeError("The site release validation gate did not pass.")

    full_rows = {
        (row.get("item_type"), int(row["id"])): row
        for row in items if row.get("id") is not None
    }
    with zipfile.ZipFile(delta_archive) as delta:
        manifest_bytes = delta.read("manifest.json")
        audit_bytes = delta.read("release_audit.json")
        manifest = json.loads(manifest_bytes)
        audit = json.loads(audit_bytes)
        if (
            audit.get("old_version") != "2.3.5.3"
            or audit.get("new_version") != "2.3.6.3"
            or int(audit.get("old_table_count") or 0) != 194
            or int(audit.get("new_table_count") or 0) != 194
        ):
            raise RuntimeError("The regulation delta release contract is unexpected.")
        for entry in manifest.get("files", []):
            path = entry.get("path") or entry.get("file")
            raw = delta.read(path)
            if len(raw) != int(entry["bytes"]) or hashlib.sha256(raw).hexdigest() != entry["sha256"]:
                raise RuntimeError(f"Regulation delta receipt mismatch: {path}")
        magic_delta, magic_rows = _delta_rows(delta, "Magic")
        _sword_arts_delta, sword_arts_rows = _delta_rows(delta, "SwordArtsParam")
        _armor_delta, _armor_rows = _delta_rows(delta, "EquipParamProtector")
        _effect_delta, effect_rows = _delta_rows(delta, "SpEffectParam")

    release = deepcopy(current)
    audited_added_ids = {
        str(row.get("stable_id") or "")
        for row in (change_report.get("public_catalog") or {}).get("added_items", [])
    }
    added_weapons = [
        row for row in items
        if row.get("item_type") == "weapon"
        and row.get("is_public") is True
        and row.get("stable_id") in audited_added_ids
        and str(row.get("name") or "").strip() not in {"", "%null%"}
    ]
    for source in added_weapons:
        previous = _new_weapon_presentation(source)
        release.setdefault("weapons", {})[source["name"]] = {
            "Standard": _variant(
                {"id": int(source["id"]), "fields": source["param"]},
                previous,
            ),
        }
    _add_new_weapon_rules(
        aow, added_weapons,
        {row_id: row.get("fields") or {} for row_id, row in sword_arts_rows.items()},
    )
    refreshed_weapons = 0
    for variants in release.get("weapons", {}).values():
        for affinity, previous in tuple(variants.items()):
            row_id = int(previous["regulation_id"])
            source = full_rows.get(("weapon", row_id))
            if not source:
                raise RuntimeError(f"Public weapon row {row_id} is missing from the 2.3.6.3 catalog.")
            variants[affinity] = _variant({"id": row_id, "fields": source["param"]}, previous)
            refreshed_weapons += 1

    refreshed_armor = 0
    for name, previous in tuple(release.get("armor", {}).items()):
        row_id = int(previous["regulation_id"])
        source = full_rows.get(("protector", row_id))
        if not source:
            # Removed, non-public development armor must not remain on the site.
            del release["armor"][name]
            continue
        fields = source["param"]
        slot = ARMOR_SLOTS.get(int(fields.get("protectorCategory", 4)))
        if not slot:
            del release["armor"][name]
            continue
        resident = int(fields.get("residentSpEffectId", -1))
        value = {
            **previous,
            "regulation_id": row_id,
            "type": slot,
            "weight": round(float(fields.get("weight", 0)), 1),
            "poise": round(float(fields.get("toughnessCorrectRate", 0)) * 1000, 3),
            "poise_rate": float(fields.get("toughnessCorrectRate", 0)),
            "resident_sp_effect_id": resident,
            "defense": {
                damage: round((1 - float(fields.get(field, 1))) * 100, 3)
                for damage, field in ARMOR_DAMAGE_CUT_FIELDS.items()
            },
            "resistances": {
                resistance: int(fields.get(field, 0))
                for resistance, field in ARMOR_RESISTANCE_FIELDS.items()
            },
        }
        if resident in effect_rows and isinstance(effect_rows[resident].get("fields"), dict):
            effect_fields = effect_rows[resident]["fields"]
            # Added rows contain complete values. Changed rows contain old/new
            # pairs and are not sufficient to rebuild an unrelated passive.
            if effect_fields and not any(
                isinstance(field, dict) and set(field) == {"old", "new"}
                for field in effect_fields.values()
            ):
                value["passive"] = armor_passive(
                    fields, {resident: effect_fields},
                    known_effect_descriptions=ERR_ARMOR_MARKER_DESCRIPTIONS,
                    known_subcategories=ERR_ARMOR_SUBCATEGORY_DESCRIPTIONS,
                    known_effect_modifiers=ERR_ARMOR_EFFECT_MODIFIERS,
                )
        release["armor"][name] = value
        refreshed_armor += 1

    changed_magic = 0
    by_magic_id = {
        int(row.get("regulation_id")): row
        for row in release.get("magic", {}).values()
        if row.get("regulation_id") is not None
    }
    for row_id, delta_row in magic_rows.items():
        target = by_magic_id.get(row_id)
        if not target or row_id in {int(row["id"]) for row in magic_delta.get("added", [])}:
            continue
        fields = delta_row.get("fields") or {}
        mapping = {
            "mp": (target, "fp_cost"),
            "stamina": (target, "stamina_cost"),
            "slotLength": (target, "slots"),
            "requirementIntellect": (target.setdefault("requirements", {}), "int"),
            "requirementFaith": (target.setdefault("requirements", {}), "fai"),
            "requirementLuck": (target.setdefault("requirements", {}), "arc"),
        }
        touched = False
        for field, (container, output_key) in mapping.items():
            change = fields.get(field)
            if isinstance(change, dict) and "new" in change:
                container[output_key] = change["new"]
                touched = True
        changed_magic += int(touched)

    release.update({
        "regulation_version": "2.3.6.3",
        "source_release": "ERR 2.3.6.3",
        "regulation_sha256": DELTA_SHA256,
        "regulation_sha256_scope": (
            "verified 2.3.5.3 base plus complete 2.3.5.3-to-2.3.6.3 "
            "194-table release-delta audit; packed regulation.bin hash not supplied"
        ),
        "source_archive_sha256": DELTA_SHA256,
        "source_archive_entries": len(manifest.get("files", [])),
        "source_manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
        "source_manifest_entries": len(manifest.get("files", [])),
        "release_audit_sha256": hashlib.sha256(audit_bytes).hexdigest(),
        "release_audit_table_count": 194,
        "release_audit_changed_tables": list(audit.get("changed_tables") or []),
        "armor_combat_contract": (
            "ERR 2.3.6.3 armor rows refreshed from the complete public-item "
            "catalog; changed resident effects resolved from the audited delta."
        ),
    })
    release["weapon_status_model"] = {
        **release.get("weapon_status_model", {}),
        "regulation_version": "2.3.6.3",
        "verification": (
            "Published weapon rows were refreshed from the complete ERR "
            "2.3.6.3 normalized catalog after a 194-table delta audit."
        ),
    }
    report = {
        "schema": "questlog.soulslike.err_2363_promotion.v1",
        "release": "ERR 2.3.6.3",
        "baseline": "ERR 2.3.5.3",
        "site_archive_sha256": SITE_SHA256,
        "delta_archive_sha256": DELTA_SHA256,
        "weapons_refreshed": refreshed_weapons,
        "weapons_added": [
            {"id": int(row["id"]), "name": row["name"]}
            for row in added_weapons
        ],
        "armor_refreshed": refreshed_armor,
        "displayed_magic_rows_changed": changed_magic,
        "unnamed_added_magic_rows_omitted": [
            int(row["id"]) for row in magic_delta.get("added", [])
        ],
        "changed_tables": list(audit.get("changed_tables") or []),
    }
    return release, report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("site_archive", type=Path)
    parser.add_argument("delta_archive", type=Path)
    parser.add_argument("--current", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--aow-current", type=Path)
    parser.add_argument("--aow-output", type=Path)
    args = parser.parse_args()
    current = json.loads(args.current.read_text(encoding="utf-8"))
    aow = (
        json.loads(args.aow_current.read_text(encoding="utf-8"))
        if args.aow_current else None
    )
    if bool(args.aow_current) != bool(args.aow_output):
        parser.error("--aow-current and --aow-output must be supplied together")
    release, report = promote(current, args.site_archive, args.delta_archive, aow)
    _atomic_write(args.output, _canonical(release))
    _atomic_write(args.report, _canonical(report))
    if aow is not None:
        _atomic_write(args.aow_output, _canonical(aow))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
