#!/usr/bin/env python3
"""Build the primary ERR 2.3.4.1 item/class calculation release.

The full regulation tables own numeric values. Existing QuestLog names are
joined by stable regulation ID, while the archive's critical named-row file is
the authority for the newly added starter classes and equipment.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import zipfile
from copy import deepcopy
from pathlib import Path

from build_err_release_from_handoff import (
    ARMOR_DAMAGE_CUT_FIELDS,
    ARMOR_RESISTANCE_FIELDS,
    ARMOR_SLOTS,
    CLASS_STAT_FIELDS,
    _aec_export,
    _curve_export,
    _derived_curve_export,
    _refresh_sword_art_values,
    _reinforce_export,
    _sword_arts_export,
    _variant,
)


REQUIRED_CATEGORIES = {
    "armor", "attack_element_correct", "calc_correct_graph", "class",
    "reinforce_protector", "reinforce_weapon", "sword_arts", "talisman",
    "weapon",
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
        if (
            manifest.get("game") != "elden_ring_reforged"
            or manifest.get("version") != "2.3.4.1"
        ):
            raise RuntimeError("Expected an ERR 2.3.4.1 item/class handoff")
        exports = {}
        supplemental = {}
        verified = []
        for entry in manifest.get("datasets", []):
            raw = archive.read(entry["file"])
            if len(raw) != int(entry["bytes"]):
                raise RuntimeError(f"Size mismatch for {entry['file']}")
            if _sha256_bytes(raw) != entry["sha256"]:
                raise RuntimeError(f"SHA-256 mismatch for {entry['file']}")
            payload = json.loads(raw)
            if "row_count" in entry:
                if len(payload.get("rows", [])) != int(entry["row_count"]):
                    raise RuntimeError(f"Row-count mismatch for {entry['file']}")
                exports[entry["category"]] = payload
            else:
                supplemental[entry["file"]] = payload
            verified.append({"file": entry["file"], "sha256": entry["sha256"]})
    if set(exports) != REQUIRED_CATEGORIES:
        raise RuntimeError(f"Unexpected regulation datasets: {sorted(exports)}")
    return manifest, _sha256_bytes(manifest_bytes), verified, exports, supplemental


def _starting_armor_names(class_handoff: dict) -> dict[int, str]:
    return {
        int(item["regulation_id"]): item["name"]
        for class_data in class_handoff["missing_classes"]
        for item in class_data["starting_equipment"]
        if item["kind"] == "armor"
    }


def _armor_value(row: dict, previous: dict | None = None) -> dict:
    fields = row["fields"]
    result = deepcopy(previous or {})
    result.update({
        "regulation_id": int(row["id"]),
        "type": ARMOR_SLOTS[int(fields["protectorCategory"])],
        # Regulation params store IEEE-754 values such as 5.199999809265137;
        # the game presents armor weight to one decimal place.
        "weight": round(float(fields.get("weight", 0)), 1),
        "poise": round(float(fields.get("toughnessCorrectRate", 0)) * 1000, 3),
        "poise_rate": float(fields.get("toughnessCorrectRate", 0)),
        "resident_sp_effect_id": int(fields.get("residentSpEffectId", -1)),
        "defense": {
            damage: round((1 - float(fields.get(field, 1))) * 100, 3)
            for damage, field in ARMOR_DAMAGE_CUT_FIELDS.items()
        },
        "resistances": {
            resistance: int(fields.get(field, 0))
            for resistance, field in ARMOR_RESISTANCE_FIELDS.items()
        },
    })
    return result


def build_release(
    archive_path: Path,
    current_path: Path,
    starting_weapons_path: Path,
    class_loadout_path: Path,
    aow_path: Path,
    black_cradle_path: Path,
):
    current = json.loads(current_path.read_text(encoding="utf-8"))
    starting_weapons = json.loads(
        starting_weapons_path.read_text(encoding="utf-8")
    )
    existing_class_loadout = json.loads(
        class_loadout_path.read_text(encoding="utf-8")
    )
    aow = json.loads(aow_path.read_text(encoding="utf-8"))
    black_cradle_bytes = black_cradle_path.read_bytes()
    black_cradle = json.loads(black_cradle_bytes)
    black_cradle_items = black_cradle.get("black_cradle_items", [])
    if black_cradle.get("asimi_boss", {}).get("direct_npc_param_match") is not False:
        raise RuntimeError(
            "Black Cradle handoff must preserve the unverified Asimi NPC boundary"
        )
    named_black_cradle = {
        (str(item.get("category")), int(item.get("id"))): item
        for item in black_cradle_items
    }
    manifest, manifest_sha, verified, exports, supplemental = _load_archive(
        archive_path
    )
    critical = supplemental["critical_named_rows_and_starting_equipment.json"]

    weapon_rows = {
        int(row["id"]): row for row in exports["weapon"]["rows"]
    }
    source_weapons = deepcopy(current.get("weapons", {}))
    source_weapons.update(starting_weapons["weapons"])
    black_cradle_weapon_types = {
        1220000: (0, 1),   # Dagger
        3250000: (1, 5),   # Greatsword
        4130000: (1, 7),   # Colossal Sword
    }
    for (category, row_id), item in named_black_cradle.items():
        if category != "weapon":
            continue
        row = weapon_rows.get(row_id)
        if row is None:
            raise RuntimeError(f"Missing Black Cradle weapon row {row_id}")
        weapon_category_id, weapon_type_id = black_cradle_weapon_types[row_id]
        source_weapons[item["name"]] = {
            "Standard": {
                "regulation_id": row_id,
                "weapon_category_id": weapon_category_id,
                "weapon_type_id": weapon_type_id,
                "weapon_role": "melee",
            }
        }
    profile_ids = set()
    changed_variants = 0
    weapons = {}
    for name, variants in source_weapons.items():
        updated = {}
        for affinity, previous in variants.items():
            row_id = int(previous["regulation_id"])
            row = weapon_rows.get(row_id)
            if row is None:
                raise RuntimeError(f"Missing {name} / {affinity} row {row_id}")
            value = _variant(row, previous)
            profile_ids.add(value["reinforce_type_id"])
            if value != previous:
                changed_variants += 1
            updated[affinity] = value
        weapons[name] = updated

    reinforce_rows = {
        int(row["id"]): row for row in exports["reinforce_weapon"]["rows"]
    }
    reinforce = _reinforce_export(reinforce_rows, profile_ids)
    for variants in weapons.values():
        for value in variants.values():
            value["max_upgrade"] = reinforce[
                str(value["reinforce_type_id"])
            ]["max_level"]

    armor_rows = {int(row["id"]): row for row in exports["armor"]["rows"]}
    armor = {}
    for name, previous in current.get("armor", {}).items():
        row = armor_rows.get(int(previous["regulation_id"]))
        if row is not None:
            armor[name] = _armor_value(row, previous)
    added_armor = []
    for row_id, name in _starting_armor_names(critical).items():
        row = armor_rows.get(row_id)
        if row is None:
            raise RuntimeError(f"Missing critical armor row {row_id} ({name})")
        armor[name] = _armor_value(row)
        added_armor.append(name)

    talisman_rows = {
        int(row["id"]): row for row in exports["talisman"]["rows"]
    }
    talismans = {}
    for name, previous in current.get("talismans", {}).items():
        row = talisman_rows.get(int(previous["regulation_id"]))
        if row is None:
            continue
        value = deepcopy(previous)
        value.update({
            "regulation_id": int(row["id"]),
            "weight": round(float(row["fields"].get("weight", 0)), 3),
        })
        talismans[name] = value
    for (category, row_id), item in named_black_cradle.items():
        if category != "talisman":
            continue
        row = talisman_rows.get(row_id)
        if row is None:
            raise RuntimeError(f"Missing Black Cradle talisman row {row_id}")
        caption = str(item.get("caption") or "")
        effect = next(
            (part.strip() for part in caption.split("\n\n")[1:] if part.strip()),
            "",
        )
        talismans[item["name"]] = {
            "regulation_id": row_id,
            "weight": round(float(row["fields"].get("weight", 0)), 3),
            "effect_text": effect,
            "modifiers": {},
            "calculation_status": "description_only",
        }

    class_names = {
        int(value["regulation_id"]): value["name"]
        for value in current.get("classes", [])
    }
    class_names.update({
        int(class_id): name
        for class_id, name in existing_class_loadout["class_name_overrides"].items()
    })
    class_rows = {int(row["id"]): row for row in exports["class"]["rows"]}
    classes = []
    for row_id, name in sorted(class_names.items()):
        row = class_rows.get(row_id)
        if row is None:
            raise RuntimeError(f"Missing class row {row_id} ({name})")
        fields = row["fields"]
        classes.append({
            "regulation_id": row_id,
            "name": name,
            "level": int(fields["soulLv"]),
            **{
                stat: int(fields[field])
                for stat, field in CLASS_STAT_FIELDS.items()
            },
        })

    archive_sha = _sha256_path(archive_path)
    source_counts = dict(current.get("source_row_counts", {}))
    source_counts.update({
        category: payload["row_count"] for category, payload in exports.items()
    })
    release = {
        **current,
        "regulation_version": "2.3.4.1",
        "regulation_sha256": archive_sha,
        "regulation_sha256_scope": (
            "full ERR 2.3.4.1 items/classes handoff archive; packed "
            "regulation.bin hash not supplied"
        ),
        "source_release": "ERR 2.3.4.1 full items/classes regulation handoff",
        "source_archive_sha256": archive_sha,
        "source_manifest_sha256": manifest_sha,
        "source_manifest_entries": verified,
        "source_row_counts": source_counts,
        "weapons": dict(sorted(weapons.items())),
        "armor": dict(sorted(armor.items())),
        "talismans": dict(sorted(talismans.items())),
        "classes": classes,
        "reinforce": reinforce,
        "aec": _aec_export(exports["attack_element_correct"]["rows"]),
        "curves": _curve_export(exports["calc_correct_graph"]["rows"]),
        "derived_curves": _derived_curve_export(
            exports["calc_correct_graph"]["rows"],
            current.get("derived_curves", {}),
        ),
        "black_cradle": {
            "source_handoff": black_cradle_path.name,
            "source_handoff_sha256": _sha256_bytes(black_cradle_bytes),
            "quest_items": [
                {
                    "regulation_id": int(item["id"]),
                    "name": item["name"],
                    "description": item.get("caption") or "",
                    "goods_type": int(item.get("param", {}).get("goodsType", 0)),
                    "icon_id": int(item.get("param", {}).get("iconId", -1)),
                    "max_quantity": int(item.get("param", {}).get("maxNum", 0)),
                }
                for item in black_cradle_items
                if item.get("category") == "goods"
            ],
            "reward_references": black_cradle.get("reward_references", []),
            "boss": black_cradle.get("asimi_boss", {}),
            "pipeline_gap": black_cradle.get("pipeline_gap", ""),
        },
    }
    release["coverage"] = {
        **current.get("coverage", {}),
        "name_source": (
            "Existing verified names plus ERR 2.3.4.1 critical named-row "
            "starter-equipment handoff"
        ),
        "named_weapon_calculations": len(weapons),
        "weapon_variants": sum(len(value) for value in weapons.values()),
        "armor": len(armor),
        "talismans": len(talismans),
    }

    class_loadout = deepcopy(existing_class_loadout)
    class_loadout["source"].update({
        "handoff": "err_2_3_4_1_full_items_classes_regulation.zip",
        "source_archive_sha256": archive_sha,
        "source_manifest_sha256": manifest_sha,
    })
    critical_by_id = {
        int(value["chara_init_id"]): value
        for value in critical["missing_classes"]
    }
    for value in class_loadout["classes"]:
        source = critical_by_id[int(value["regulation_id"])]
        value.update({
            "name": source["name"],
            "class_key": source["class_key"],
            "starting_equipment": source["starting_equipment"],
            "starting_items": source["starting_items"],
        })

    err_aow = aow["games"]["err"]
    rules_by_id = {
        int(rule["regulation_id"]): rule
        for rule in err_aow.get("weapon_rules", {}).values()
    }
    for base_id, rule in rules_by_id.items():
        row = weapon_rows.get(base_id)
        if row is None:
            continue
        fields = row["fields"]
        rule.setdefault("native_skill", {})["sword_arts_id"] = int(
            fields.get("swordArtsParamId", -1)
        )
    for (category, row_id), item in named_black_cradle.items():
        if category != "weapon":
            continue
        fields = weapon_rows[row_id]["fields"]
        err_aow.setdefault("weapon_rules", {})[item["name"]] = {
            "regulation_id": row_id,
            "disable_gem_attr": bool(fields.get("disableGemAttr")),
            "gem_mount_type": int(fields.get("gemMountType", 0)),
            "can_equip_standard_aow": not bool(fields.get("disableGemAttr")),
            # The supplied rows prove a locked native skill, but do not prove
            # that ERR's separate Legendary-Enkindled override is allowed.
            "can_equip_legendary_enkindled_aow": False,
            "is_somber_upgrade": True,
            "max_upgrade": 10,
            "native_skill": {
                "name": "",
                "text_id": int(fields.get("swordArtsParamId", -1)),
                "sword_arts_id": int(fields.get("swordArtsParamId", -1)),
                "fp_cost": None,
                "fp_costs": [],
                "stamina_cost": None,
                "stamina_costs": [],
            },
        }
    _refresh_sword_art_values(
        err_aow,
        _sword_arts_export(exports["sword_arts"]["rows"]),
    )
    sword_arts_entry = next(
        value for value in manifest["datasets"]
        if value.get("category") == "sword_arts"
    )
    err_aow.update({
        "regulation_version": "2.3.4.1",
        "source_archive_sha256": archive_sha,
        "source_manifest_sha256": manifest_sha,
        "sword_arts_source_version": "2.3.4.1",
        "sword_arts_param_sha256": sword_arts_entry["sha256"],
    })

    report = {
        "regulation_version": "2.3.4.1",
        "source_archive_sha256": archive_sha,
        "source_manifest_sha256": manifest_sha,
        "rows": {
            category: payload["row_count"] for category, payload in exports.items()
        },
        "published_weapons": len(weapons),
        "published_variants": sum(len(value) for value in weapons.values()),
        "changed_variants": changed_variants,
        "integrated_starting_weapons": sorted(starting_weapons["weapons"]),
        "published_armor": len(armor),
        "added_starting_armor": sorted(added_armor),
        "published_classes": len(classes),
        "critical_classes": sorted(
            value["name"] for value in critical["missing_classes"]
        ),
        "black_cradle_handoff_sha256": _sha256_bytes(black_cradle_bytes),
        "integrated_black_cradle_weapons": sorted(
            item["name"] for item in black_cradle_items
            if item.get("category") == "weapon"
        ),
        "integrated_black_cradle_talismans": sorted(
            item["name"] for item in black_cradle_items
            if item.get("category") == "talisman"
        ),
        "integrated_black_cradle_goods": sorted(
            item["name"] for item in black_cradle_items
            if item.get("category") == "goods"
        ),
    }
    return release, class_loadout, aow, report


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("handoff", type=Path)
    parser.add_argument("--current", type=Path, required=True)
    parser.add_argument("--starting-weapons", type=Path, required=True)
    parser.add_argument("--class-loadout", type=Path, required=True)
    parser.add_argument("--aow", type=Path, required=True)
    parser.add_argument("--black-cradle", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--class-output", type=Path, required=True)
    parser.add_argument("--aow-output", type=Path, required=True)
    parser.add_argument("--report", type=Path, required=True)
    args = parser.parse_args()
    release, class_loadout, aow, report = build_release(
        args.handoff,
        args.current,
        args.starting_weapons,
        args.class_loadout,
        args.aow,
        args.black_cradle,
    )
    for path, value in (
        (args.output, release),
        (args.class_output, class_loadout),
        (args.aow_output, aow),
        (args.report, report),
    ):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_canonical_json(value) + b"\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
