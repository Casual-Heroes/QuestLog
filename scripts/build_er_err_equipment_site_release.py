#!/usr/bin/env python3
"""Build compact armor/talisman releases from the unified exact-location handoff."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import zipfile


EXPECTED = {
    "er": ("1.17.3", "er_1_17_3_armor_talisman_exact_locations.json", 587, 154),
    "err": ("2.3.7.1", "err_2_3_7_1_armor_talisman_exact_locations.json", 771, 168),
}
ARCHIVE_SCHEMA = "questlog.armor-talisman-site-handoff.v1"
SOURCE_SCHEMA = "questlog.armor-talisman-exact-locations.v1"


def _compact_acquisition(source):
    result = {
        key: source[key]
        for key in (
            "source_type", "lot_id", "shop_row_id", "chara_init_id", "slot",
            "quantity", "base_points", "luck_enabled", "get_item_flag",
            "price", "release_flag", "stock_flag", "classification",
        )
        if key in source
    }
    placements = []
    for placement in source.get("placements") or ():
        if not isinstance(placement, dict):
            continue
        placements.append({
            key: placement[key]
            for key in ("map_id", "position", "entity_id", "part_name", "in_chest")
            if key in placement
        })
    if placements:
        result["placements"] = placements
    return result


def _valid_location(source):
    # A zero item-lot is a sentinel, never an acquisition ID. The supplied ER
    # data accidentally joins bare Head (ID 10000) to every event using lot 0.
    return not (
        source.get("location_type") in {"event_reward", "talk_reward", "npc_map_lot"}
        and source.get("lot_id") == 0
    )


def _compact_location(source):
    result = {
        key: source[key]
        for key in (
            "location_type", "map_id", "local_xyz", "entity_id", "part_name",
            "model", "part_type", "npc_param_id", "talk_id", "lot_id",
            "event_id", "shop_row_id", "shop_row_ids", "confidence",
            "inherited_from", "join_reason", "layer", "site_xy",
            "source_marker_id",
        )
        if key in source
    }
    projection = source.get("site_projection")
    if isinstance(projection, dict):
        result["site_projection"] = {
            key: projection[key]
            for key in ("tile_set", "x_l0", "y_l0", "formula")
            if key in projection
        }
    return result


def _compact_record(source):
    param = source.get("param") or {}
    raw_locations = [
        row for row in source.get("exact_locations") or () if isinstance(row, dict)
    ]
    exact_locations = [_compact_location(row) for row in raw_locations if _valid_location(row)]
    excluded = len(raw_locations) - len(exact_locations)
    resolution = source.get("acquisition_resolution") or ""
    if excluded and not exact_locations:
        resolution = "internal_or_unused_no_acquisition"
    result = {
        "stable_id": source["stable_id"], "id": source["id"],
        "name": source["name"], "category": source["category"],
        "icon_id": source.get("icon_id"), "weight": source.get("weight", 0),
        "resident_effect_ids": list(source.get("resident_effect_ids") or []),
        "acquisitions": [
            _compact_acquisition(row) for row in source.get("acquisitions") or ()
            if isinstance(row, dict)
        ],
        "non_map_acquisitions": [
            _compact_acquisition(row) for row in source.get("non_map_acquisitions") or ()
            if isinstance(row, dict)
        ],
        "exact_locations": exact_locations,
        "map_area_locations": [
            {
                key: row[key]
                for key in ("map_id", "event_id", "lot_id", "confidence") if key in row
            }
            for row in source.get("map_area_locations") or () if isinstance(row, dict)
        ],
        "acquisition_resolution": resolution,
        "location_coverage": {
            **(source.get("location_coverage") or {}),
            "exact_location_count": len(exact_locations),
            "has_exact_location": bool(exact_locations),
            "excluded_invalid_zero_lot_locations": excluded,
        },
        "coverage": source.get("coverage") or {},
    }
    if source["category"] == "armor":
        result.update({
            "is_altered_variant": bool(source.get("is_altered_variant")),
            "lore_description": source.get("lore_description") or "",
            "effect_description": source.get("effect_description") or "",
            "slot": source.get("slot") or "", "poise": source.get("poise", 0),
            "sell_value": param.get("sellValue", 0), "rarity": param.get("rarity", 0),
            "calculated": source.get("calculated") or {},
        })
    else:
        result.update({
            "caption": source.get("caption") or "",
            "description": source.get("description") or "",
            "effect_ref_id": source.get("effect_ref_id"),
        })
    return result


def _write_release(output, payload):
    serialized = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()
    with output.open("wb") as destination:
        with gzip.GzipFile(fileobj=destination, mode="wb", mtime=0) as compressed:
            compressed.write(serialized)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()

    archive_bytes = args.archive.read_bytes()
    archive_sha256 = hashlib.sha256(archive_bytes).hexdigest()
    args.output_dir.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(args.archive) as source_zip:
        manifest = json.loads(source_zip.read("manifest.json"))
        if (
            manifest.get("schema") != ARCHIVE_SCHEMA
            or manifest.get("validation", {}).get("status") != "pass"
            or manifest.get("validation", {}).get("unresolved_records") != 0
        ):
            raise RuntimeError("Unified equipment handoff manifest failed validation")
        members = {row["path"]: row for row in manifest.get("files") or []}
        for game, (version, member, armor_count, talisman_count) in EXPECTED.items():
            raw = source_zip.read(member)
            if hashlib.sha256(raw).hexdigest() != members.get(member, {}).get("sha256"):
                raise RuntimeError(f"Handoff member checksum mismatch: {member}")
            source = json.loads(raw)
            if (
                source.get("schema") != SOURCE_SCHEMA
                or source.get("game") != game or source.get("version") != version
                or len(source.get("records") or ()) != armor_count + talisman_count
            ):
                raise RuntimeError(f"Invalid unified equipment member: {member}")
            records = [_compact_record(row) for row in source["records"]]
            for category, count in (("armor", armor_count), ("talisman", talisman_count)):
                selected = [row for row in records if row["category"] == category]
                if len(selected) != count:
                    raise RuntimeError(f"Invalid {game} {category} count")
                noun = "armor" if category == "armor" else "talisman"
                release_summary = {
                    "records": len(selected),
                    "with_exact_location": sum(bool(row["exact_locations"]) for row in selected),
                    "with_dynamic_event_map": sum(bool(row["map_area_locations"]) for row in selected),
                    "classified_without_exact_location": sum(
                        not row["exact_locations"] for row in selected
                    ),
                    "exact_location_instances": sum(
                        len(row["exact_locations"]) for row in selected
                    ),
                    "excluded_invalid_zero_lot_locations": sum(
                        row["location_coverage"]["excluded_invalid_zero_lot_locations"]
                        for row in selected
                    ),
                }
                payload = {
                    "schema": f"questlog.{noun}-site-release.v2",
                    "game": game, "version": version,
                    "source_archive_sha256": archive_sha256,
                    "source_member_sha256": members[member]["sha256"],
                    "source_summary": source.get("summary") or {},
                    "release_summary": release_summary,
                    "records": selected,
                }
                output = args.output_dir / f"{game}_{noun}_site_v{version.replace('.', '_')}.json.gz"
                _write_release(output, payload)
                excluded = release_summary["excluded_invalid_zero_lot_locations"]
                print(f"{output}: {len(selected)} records; {excluded} invalid zero-lot anchors excluded")


if __name__ == "__main__":
    main()
