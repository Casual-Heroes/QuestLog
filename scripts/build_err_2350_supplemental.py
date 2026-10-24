#!/usr/bin/env python3
"""Build the compact QuestLog ERR 2.3.5.0 supplemental runtime contract."""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import zipfile
from collections import defaultdict
from pathlib import Path


VERSION = "2.3.5.0"
PREFIX = "err_2_3_5_0_"
ARCHIVE_SHA256 = "6db55660f97673f2ad988ed08b2d528e33db7a56465aaa5bca4b2be41ec8c01c"
AREA_NAME = re.compile(r"^\s*\[([^]]+)]\s*(.+?)\s*$")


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


def _read(archive: zipfile.ZipFile, category: str) -> dict:
    return json.loads(archive.read(f"{PREFIX}{category}.json"))


def build(archive_path: Path, regulation_path: Path) -> dict:
    archive_sha = _sha(archive_path)
    if archive_sha != ARCHIVE_SHA256:
        raise RuntimeError("ERR 2.3.5.0 supplemental archive SHA-256 mismatch")
    regulation = json.loads(regulation_path.read_text(encoding="utf-8"))
    if regulation.get("regulation_version") != VERSION:
        raise RuntimeError("Supplemental data requires the ERR 2.3.5.0 regulation")

    with zipfile.ZipFile(archive_path) as archive:
        manifest_bytes = archive.read("manifest.json")
        manifest = json.loads(manifest_bytes)
        exports = {}
        for entry in manifest:
            category = str(entry["category"])
            filename = str(entry["file"]).replace("\\", "/").rsplit("/", 1)[-1]
            raw = archive.read(filename)
            if hashlib.sha256(raw).hexdigest() != entry["sha256"]:
                raise RuntimeError(f"Supplemental checksum mismatch: {category}")
            payload = json.loads(raw)
            if len(payload.get("rows", [])) != int(entry["rows"]):
                raise RuntimeError(f"Supplemental row-count mismatch: {category}")
            exports[category] = payload

    weapon_ids: dict[int, set[str]] = defaultdict(set)
    for name, variants in regulation.get("weapons", {}).items():
        for variant in variants.values():
            weapon_ids[int(variant["regulation_id"])].add(name)

    acquisition: dict[str, list[dict]] = defaultdict(list)
    unlabeled = defaultdict(int)
    for category, source_type in (
        ("item_lot_enemy", "enemy_drop"),
        ("item_lot_map", "map_pickup"),
    ):
        for row in exports[category]["rows"]:
            label = str(row.get("name") or "").strip()
            fields = row["fields"]
            for index in range(1, 9):
                suffix = f"{index:02d}"
                if int(fields.get(f"lotItemCategory{suffix}", -1)) != 2:
                    continue
                item_id = int(fields.get(f"lotItemId{suffix}", -1))
                names = weapon_ids.get(item_id, ())
                if names and not label:
                    unlabeled[source_type] += len(names)
                    continue
                for name in names:
                    acquisition[name].append({
                        "source_type": source_type,
                        "source_id": int(row["id"]),
                        "label": label,
                        "item_regulation_id": item_id,
                        "quantity": int(fields.get(f"lotItemNum{suffix}", 1)),
                        "base_weight": int(
                            fields.get(f"lotItemBasePoint{suffix}", 0)
                        ),
                        "luck_enabled": bool(
                            int(fields.get(f"enableLuck{suffix}", 0))
                        ),
                        "event_flag": int(
                            fields.get(f"getItemFlagId{suffix}", 0)
                        ),
                    })

    for row in exports["shop_lineup"]["rows"]:
        fields = row["fields"]
        if int(fields.get("equipType", -1)) != 0:
            continue
        item_id = int(fields.get("equipId", -1))
        names = weapon_ids.get(item_id, ())
        label = str(row.get("name") or "").strip()
        if names and not label:
            unlabeled["shop"] += len(names)
            continue
        for name in names:
            acquisition[name].append({
                "source_type": "shop",
                "source_id": int(row["id"]),
                "label": label,
                "item_regulation_id": item_id,
                "value": int(fields.get("value", 0)),
                "cost_type": int(fields.get("costType", 0)),
                "stock": int(fields.get("sellQuantity", -1)),
                "release_flag": int(fields.get("eventFlag_forRelease", 0)),
            })

    for name, entries in acquisition.items():
        unique = {
            (row["source_type"], row["source_id"], row["item_regulation_id"]): row
            for row in entries
        }
        acquisition[name] = sorted(
            unique.values(),
            key=lambda row: (row["source_type"], row["label"], row["source_id"]),
        )

    class_selection = {}
    for row in exports["base_chr_select_menu"]["rows"]:
        fields = row["fields"]
        origin = int(fields.get("originChrInitParam", -1))
        if 3010 <= origin <= 3015:
            class_selection[str(origin)] = {
                "menu_row_id": int(row["id"]),
                "playable_class_row_id": int(fields["chrInitParam"]),
                "image_id": int(fields["imageId"]),
                "text_id": int(fields["textId"]),
                "name_status": "unresolved_current_fmg",
            }
    if set(class_selection) != {str(value) for value in range(3010, 3016)}:
        raise RuntimeError("Supplemental class-selection rows 3010-3015 are incomplete")

    boss_areas = []
    for row in exports["game_area"]["rows"]:
        match = AREA_NAME.match(str(row.get("name") or ""))
        if not match:
            continue
        fields = row["fields"]
        boss_areas.append({
            "param_id": int(row["id"]),
            "area": match.group(1).strip(),
            "boss_name": match.group(2).strip(),
            "defeat_flag": int(fields.get("defeatBossFlagId", 0)),
            "map": [
                int(fields.get("bossMapAreaNo", 0)),
                int(fields.get("bossMapBlockNo", 0)),
                int(fields.get("bossMapMapNo", 0)),
            ],
        })

    return {
        "schema": "questlog.err.supplemental.v1",
        "game": "err",
        "regulation_version": VERSION,
        "source": {
            "archive": archive_path.name,
            "archive_sha256": archive_sha,
            "manifest_sha256": hashlib.sha256(manifest_bytes).hexdigest(),
            "categories": {
                entry["category"]: {
                    "rows": int(entry["rows"]), "sha256": entry["sha256"],
                }
                for entry in manifest
            },
        },
        "class_selection": class_selection,
        "weapon_acquisition": dict(sorted(acquisition.items())),
        "boss_areas": boss_areas,
        "coverage": {
            "published_weapons": len(regulation.get("weapons", {})),
            "weapons_with_named_acquisition": len(acquisition),
            "named_acquisition_records": sum(map(len, acquisition.values())),
            "unlabeled_matching_records_excluded": dict(unlabeled),
            "named_boss_area_rows": len(boss_areas),
        },
        "boundaries": [
            "Item-lot base weights are source values, not displayed as percentages.",
            "Unlabeled item-lot and shop rows are retained in coverage counts but are not presented as named acquisition guidance.",
            "Talk rows do not identify a merchant without an additional talk-script or map-entity join, so merchant names are not guessed.",
            "GameAreaParam establishes encounter labels and map/event identifiers; it does not replace MSB encounter placement data.",
        ],
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("supplemental", type=Path)
    parser.add_argument("--regulation", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    payload = build(args.supplemental, args.regulation)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_bytes(_canonical(payload))
    print(json.dumps(payload["coverage"], indent=2))


if __name__ == "__main__":
    main()
