#!/usr/bin/env python3
"""Build the missing ERR 2.3.4.1 starting-weapon calculation overlay.

The class handoff supplies the verified English names and regulation IDs. The
matching full regulation handoff supplies all affinity rows and numeric fields.
This script joins those sources without guessing names from neighboring FMG
entries.
"""

import argparse
import json
import zipfile
from pathlib import Path

from build_err_builder_regulation import (
    AFFINITY_NAMES,
    DAMAGE_FIELDS,
    GRAPH_FIELDS,
    PHYSICAL_ATTACK_TYPE_FIELDS,
    REINFORCE_ATTACK_FIELDS,
    REINFORCE_SCALING_FIELDS,
    REQUIREMENT_FIELDS,
    SCALING_FIELDS,
    build_weapon_status_export,
    evaluate_curve,
    reinforce_row_base,
)


RELEASE_PATHS = {
    "weapons": (
        "data/regulation_exports/err_2_3_4_1/"
        "err_2_3_4_1_weapon.json"
    ),
    "reinforce": (
        "data/regulation_exports/err_2_3_4_1/"
        "err_2_3_4_1_reinforce_weapon.json"
    ),
    "curves": (
        "data/regulation_exports/err_2_3_4_1/"
        "err_2_3_4_1_calc_correct_graph.json"
    ),
    "aec": (
        "data/regulation_exports/err_2_3_4_1/"
        "err_2_3_4_1_attack_element_correct.json"
    ),
    "sp_effects": (
        "data/combat_contracts/err_2_3_4_1/"
        "err_2_3_4_1_sp_effect.json"
    ),
}

# Canonical equipment categories from the matching 1.17/ERR parameter rows.
WEAPON_CATEGORIES = {
    67530000: {"weapon_category_id": 1, "weapon_type_id": 93, "weapon_role": "melee"},
    31540000: {"weapon_category_id": 12, "weapon_type_id": 67, "weapon_role": "shields"},
    8530000: {"weapon_category_id": 3, "weapon_type_id": 11, "weapon_role": "melee"},
}


def load_rows(archive, path):
    payload = json.loads(archive.read(path))
    return {
        int(row["id"]): {"id": int(row["id"]), **row.get("fields", {})}
        for row in payload["rows"]
    }


def weapon_sources(handoff):
    result = {}
    for class_data in handoff["missing_classes"]:
        for item in class_data["starting_equipment"]:
            if item["kind"] != "weapon":
                continue
            result[int(item["regulation_id"])] = {
                "name": item["name"],
                "save_item_id_hex": item["save_item_id_hex"],
            }
    return result


def build_aec(rows, used_ids):
    damage_names = {
        "0": "Physics", "1": "Magic", "2": "Fire",
        "3": "Thunder", "4": "Dark",
    }
    stat_names = {
        "str": "Strength", "dex": "Dexterity", "int": "Magic",
        "fai": "Faith", "arc": "Luck",
    }
    result = {}
    for aec_id in sorted(used_ids):
        row = rows[aec_id]
        damage_values = {}
        for damage, damage_name in damage_names.items():
            attributes = {}
            for stat, stat_name in stat_names.items():
                if not row.get(f"is{stat_name}Correct_by{damage_name}"):
                    continue
                overwrite = row.get(
                    f"overwrite{stat_name}CorrectRate_by{damage_name}", -1
                )
                attributes[stat] = True if overwrite == -1 else overwrite / 100
            if attributes:
                damage_values[damage] = attributes
        result[str(aec_id)] = damage_values
    return result


def build_reinforce(rows, used_ids):
    result = {}
    for profile_id in sorted(used_ids):
        levels = []
        for level in range(26):
            row = rows.get(reinforce_row_base(profile_id) + level)
            if row is None:
                break
            levels.append({
                "attack": {
                    damage: row[field]
                    for damage, field in REINFORCE_ATTACK_FIELDS.items()
                },
                "scaling": {
                    stat: row[field]
                    for stat, field in REINFORCE_SCALING_FIELDS.items()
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


def build_overlay(handoff, archive):
    sources = weapon_sources(handoff)
    weapon_rows = load_rows(archive, RELEASE_PATHS["weapons"])
    reinforce_rows = load_rows(archive, RELEASE_PATHS["reinforce"])
    curve_rows = load_rows(archive, RELEASE_PATHS["curves"])
    aec_rows = load_rows(archive, RELEASE_PATHS["aec"])
    sp_effect_rows = load_rows(archive, RELEASE_PATHS["sp_effects"])

    weapons = {}
    used_reinforce = set()
    used_curves = {0}
    used_aec = set()
    for base_id, source in sorted(sources.items()):
        variants = {}
        for affinity_id in (-1, *range(1, 24)):
            row_id = base_id if affinity_id == -1 else base_id + affinity_id * 100
            row = weapon_rows.get(row_id)
            if row is None or int(row.get("originEquipWep", -1)) != base_id:
                continue
            affinity = AFFINITY_NAMES[affinity_id]
            graphs = {
                damage: int(row[field])
                for damage, field in GRAPH_FIELDS.items()
                if int(row.get(field, 0)) != 0
            }
            used_curves.update(graphs.values())
            reinforce_type = int(row["reinforceTypeId"])
            used_reinforce.add(reinforce_type)
            used_aec.add(int(row["attackElementCorrectId"]))
            status = build_weapon_status_export(
                row, reinforce_rows, sp_effect_rows, 25
            )
            if status:
                used_curves.update(status["calc_correct_graph_ids"].values())
            variants[affinity] = {
                "requirements": {
                    stat: row[field]
                    for stat, field in REQUIREMENT_FIELDS.items()
                    if row.get(field, 0)
                },
                "attack": {
                    damage: row[field]
                    for damage, field in DAMAGE_FIELDS.items()
                    if row.get(field, 0)
                },
                "scaling": {
                    stat: row[field] / 100
                    for stat, field in SCALING_FIELDS.items()
                    if row.get(field, 0)
                },
                "aec_id": int(row["attackElementCorrectId"]),
                "calc_correct_graph_ids": graphs,
                "reinforce_type_id": reinforce_type,
                "max_upgrade": 25,
                "weight": row.get("weight", 0),
                "sorcery_tool": bool(
                    row.get("enableMagic") or row.get("enableSorcery")
                ),
                "incantation_tool": bool(row.get("enableMiracle")),
                "physical_attack_types": [
                    damage_type
                    for damage_type, field in PHYSICAL_ATTACK_TYPE_FIELDS
                    if bool(row.get(field))
                ],
                "physical_attack_type_source": "EquipParamWeapon attack-type flags",
                "regulation_id": row_id,
                "save_item_id_hex": source["save_item_id_hex"],
                **WEAPON_CATEGORIES[base_id],
                **({"status": status} if status else {}),
            }
        if len(variants) != 24:
            raise RuntimeError(
                f"Expected 24 affinity rows for {source['name']}; got {len(variants)}"
            )
        weapons[source["name"]] = variants

    return {
        "schema_version": 1,
        "game": "err",
        "regulation_version": "2.3.4.1",
        "source": {
            "handoff": "err_2_3_4_1_missing_classes_starting_equipment_handoff.json",
            "chara_init_param_sha256": handoff["sources"]["chara_init_param_sha256"],
            "weapon_name_fmg_sha256": handoff["sources"]["weapon_name_fmg_sha256"],
        },
        "weapons": weapons,
        "curves": {
            str(curve_id): evaluate_curve(curve_rows[curve_id])
            for curve_id in sorted(used_curves)
        },
        "aec": build_aec(aec_rows, used_aec),
        "reinforce": build_reinforce(reinforce_rows, used_reinforce),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--handoff", type=Path, required=True)
    parser.add_argument("--release-zip", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    handoff = json.loads(args.handoff.read_text(encoding="utf-8"))
    with zipfile.ZipFile(args.release_zip) as archive:
        overlay = build_overlay(handoff, archive)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(overlay, ensure_ascii=False, separators=(",", ":")) + "\n",
        encoding="utf-8",
    )
    print(
        f"Wrote {len(overlay['weapons'])} weapons and "
        f"{sum(len(value) for value in overlay['weapons'].values())} variants"
    )


if __name__ == "__main__":
    main()
