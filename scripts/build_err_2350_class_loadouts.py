#!/usr/bin/env python3
"""Build source-backed ERR 2.3.5.0 starting-class loadouts."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from pathlib import Path


VERSION = "2.3.5.0"
LABEL = "err_2_3_5_0"
CLASS_NAMES = {
    3010: "Idus Knight",
    3011: "Heavy Knight",
    3012: "Perfumer",
    3013: "Scout",
    3014: "Gladiator",
    3015: "Guide",
}
EQUIPMENT_FIELDS = {
    "equip_Wep_Right": ("weapon", "right_hand_1"),
    "equip_Subwep_Right": ("weapon", "right_hand_2"),
    "equip_Wep_Left": ("weapon", "left_hand_1"),
    "equip_Subwep_Left": ("weapon", "left_hand_2"),
    "equip_Helm": ("armor", "helm"),
    "equip_Armer": ("armor", "chest"),
    "equip_Gaunt": ("armor", "gauntlets"),
    "equip_Leg": ("armor", "legs"),
    "equip_Arrow": ("weapon", "arrow_1"),
    "equip_SubArrow": ("weapon", "arrow_2"),
    "equip_Bolt": ("weapon", "bolt_1"),
    "equip_SubBolt": ("weapon", "bolt_2"),
    "equip_Accessory01": ("talisman", "talisman_1"),
    "equip_Accessory02": ("talisman", "talisman_2"),
    "equip_Accessory03": ("talisman", "talisman_3"),
    "equip_Accessory04": ("talisman", "talisman_4"),
}


def _canonical(value: object) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
    ).encode("utf-8") + b"\n"


def _sha(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _load_export(archive: zipfile.ZipFile, category: str) -> dict:
    suffix = f"/{LABEL}_{category}.json"
    member = next(
        name for name in archive.namelist()
        if "/regulation_exports/" in name.replace("\\", "/")
        and name.replace("\\", "/").endswith(suffix)
    )
    return json.loads(archive.read(member))


def _save_item_id(kind: str, row_id: int) -> str:
    prefix = 0x10000000 if kind == "armor" else 0x20000000 if kind == "talisman" else 0
    return f"{prefix + row_id:08X}"


def _key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", name.casefold()).strip("_")


def _comparable_deep_handoff(payload: dict) -> dict:
    """Ignore the ZIP's necessarily pre-archive artifact fingerprint."""
    comparable = json.loads(json.dumps(payload))
    artifacts = comparable.get("generated_artifacts", {})
    artifacts.pop("site_handoff_zip_sha256", None)
    artifacts.pop("site_handoff_zip_size_bytes", None)
    return comparable


def build(archive_path: Path, deep_path: Path) -> dict:
    deep_bytes = deep_path.read_bytes()
    deep = json.loads(deep_bytes)
    expected_archive_sha = deep["generated_artifacts"]["site_handoff_zip_sha256"]
    archive_sha = _sha(archive_path)
    if archive_sha != expected_archive_sha:
        raise RuntimeError("ERR 2.3.5.0 site handoff SHA-256 mismatch")

    with zipfile.ZipFile(archive_path) as archive:
        embedded_deep = json.loads(archive.read(
            "docs/err_2_3_5_0_deep_site_handoff.json"
        ))
        if _comparable_deep_handoff(embedded_deep) != _comparable_deep_handoff(deep):
            raise RuntimeError("External and embedded deep handoffs do not match")
        exports = {
            category: _load_export(archive, category)
            for category in ("class", "weapon", "armor", "talisman", "goods", "magic")
        }
    rows = {
        category: {int(row["id"]): row for row in payload["rows"]}
        for category, payload in exports.items()
    }
    deep_classes = {
        int(row["id"]): row
        for row in deep["class_checks"]["rows"]
        if row.get("present")
    }
    if set(deep_classes) != set(CLASS_NAMES):
        raise RuntimeError("ERR class check does not contain rows 3010-3015")
    exact_name_overrides = {
        (str(entry["table"]), int(entry["id"])): str(entry["text"])
        for entry in deep["verified_known_items_and_black_cradle_terms"]["fmg_term_hits"]
        if entry.get("text")
    }
    for category, values in deep["verified_known_items_and_black_cradle_terms"]["known_ids"].items():
        for entry in values:
            if entry.get("present") and entry.get("name"):
                exact_name_overrides.setdefault(
                    (str(category).removesuffix("s"), int(entry["id"])),
                    str(entry["name"]),
                )

    classes = []
    for class_id, class_name in CLASS_NAMES.items():
        fields = rows["class"][class_id]["fields"]
        equipment = []
        for field, (kind, slot) in EQUIPMENT_FIELDS.items():
            row_id = int(fields.get(field, -1))
            if row_id < 0:
                continue
            source = rows[kind].get(row_id)
            if source is None:
                raise RuntimeError(f"Missing {kind} row {row_id} for {class_name}")
            name = str(
                source.get("name")
                or exact_name_overrides.get((kind, row_id))
                or ""
            ).strip()
            if not name:
                raise RuntimeError(f"Unnamed {kind} row {row_id} for {class_name}")
            quantity_field = {
                "arrow_1": "arrowNum", "arrow_2": "subArrowNum",
                "bolt_1": "boltNum", "bolt_2": "subBoltNum",
            }.get(slot)
            value = {
                "kind": kind, "name": name, "regulation_id": row_id,
                "save_item_id_hex": _save_item_id(kind, row_id), "slot": slot,
            }
            if quantity_field:
                value["quantity"] = int(fields.get(quantity_field, 0))
            equipment.append(value)

        starting_items = []
        for prefix, item_kind in (("item", "quick_item"), ("secondaryItem", "secondary_item")):
            for index in range(1, 7 if prefix == "secondaryItem" else 11):
                field = f"{prefix}_{index:02d}"
                row_id = int(fields.get(field, -1))
                if row_id < 0:
                    continue
                source = rows["goods"].get(row_id)
                if source is None or not str(source.get("name") or "").strip():
                    raise RuntimeError(f"Unresolved goods row {row_id} for {class_name}")
                quantity_field = (
                    f"secondaryItemNum_{index:02d}"
                    if prefix == "secondaryItem" else f"itemNum_{index:02d}"
                )
                starting_items.append({
                    "kind": "goods", "name": str(source["name"]).strip(),
                    "quantity": int(fields.get(quantity_field, 0)),
                    "regulation_id": row_id,
                    "save_item_id_hex": _save_item_id("goods", row_id),
                    "slot": f"{item_kind}_{index}",
                })

        starting_spells = []
        for index in range(1, 8):
            row_id = int(fields.get(f"equip_Spell_{index:02d}", -1))
            if row_id < 0:
                continue
            source = rows["magic"].get(row_id)
            if source is None:
                raise RuntimeError(f"Missing magic row {row_id} for {class_name}")
            raw_name = str(source.get("name") or "").strip()
            name = raw_name.split("]", 1)[-1].strip() if raw_name.startswith("[") else raw_name
            starting_spells.append({
                "kind": "spell", "name": name,
                "name_status": "verified_current_fmg" if name else "unresolved_current_fmg",
                "regulation_id": row_id, "slot": f"spell_{index}",
            })

        classes.append({
            "class_key": _key(class_name), "name": class_name,
            "regulation_id": class_id, "starting_equipment": equipment,
            "starting_items": starting_items, "starting_spells": starting_spells,
        })

    return {
        "schema_version": 2,
        "game": "err",
        "regulation_version": VERSION,
        "class_name_overrides": {str(key): value for key, value in CLASS_NAMES.items()},
        "classes": classes,
        "source": {
            "handoff": archive_path.name,
            "source_archive_sha256": archive_sha,
            "deep_handoff": deep_path.name,
            "deep_handoff_sha256": hashlib.sha256(deep_bytes).hexdigest(),
            "class_param_sha256": next(
                entry["source_sha256"] for entry in deep["category_coverage"]
                if entry["category"] == "class"
            ),
            "name_policy": "Exact supplied 2.3.5.0 FMG names; unresolved names remain blank.",
        },
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("handoff", type=Path)
    parser.add_argument("deep_handoff", type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    payload = build(args.handoff, args.deep_handoff)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(_canonical(payload))
    print(json.dumps({
        "regulation_version": VERSION,
        "classes": len(payload["classes"]),
        "complete_loadouts": sum(bool(row["starting_equipment"]) for row in payload["classes"]),
        "unresolved_spell_names": [
            spell["regulation_id"] for row in payload["classes"]
            for spell in row["starting_spells"] if not spell["name"]
        ],
    }, indent=2))


if __name__ == "__main__":
    main()
