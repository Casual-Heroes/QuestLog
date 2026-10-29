#!/usr/bin/env python3
"""Build compact, checksum-pinned weapon location releases from the handoff."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import zipfile


ARCHIVE_SCHEMA = "questlog.weapon-site-handoff.v1"
SOURCE_SCHEMA = "questlog.weapon-exact-locations.v1"
EXPECTED = {
    "er": ("1.17.3", "er_1_17_3_weapon_exact_locations.json", 548),
    "err": ("2.3.7.1", "err_2_3_7_1_weapon_exact_locations.json", 602),
}


def _compact_acquisition(source):
    result = {
        key: source[key]
        for key in (
            "source_type", "lot_id", "shop_row_id", "chara_init_id", "slot",
            "quantity", "base_points", "luck_enabled", "get_item_flag", "price",
            "release_flag", "stock_flag", "classification",
        )
        if key in source
    }
    placements = []
    for placement in source.get("placements") or ():
        if isinstance(placement, dict):
            placements.append({
                key: placement[key]
                for key in ("map_id", "position", "entity_id", "part_name", "in_chest")
                if key in placement
            })
    if placements:
        result["placements"] = placements
    return result


def _valid_location(source):
    return not (
        source.get("location_type") in {"event_reward", "talk_reward", "npc_map_lot"}
        and source.get("lot_id") == 0
    )


def _compact_location(source):
    result = {
        key: source[key]
        for key in (
            "location_type", "map_id", "local_xyz", "entity_id", "part_name",
            "model", "part_type", "npc_param_id", "talk_id", "lot_id", "event_id",
            "shop_row_id", "shop_row_ids", "confidence", "inherited_from",
            "join_reason", "layer", "site_xy", "source_marker_id",
        )
        if key in source
    }
    projection = source.get("site_projection")
    if isinstance(projection, dict):
        result["site_projection"] = {
            key: projection[key]
            for key in ("tile_set", "x_l0", "y_l0", "formula") if key in projection
        }
    return result


def _compact_record(source):
    raw_locations = [
        row for row in source.get("exact_locations") or () if isinstance(row, dict)
    ]
    exact_locations = [_compact_location(row) for row in raw_locations if _valid_location(row)]
    excluded = len(raw_locations) - len(exact_locations)
    resolution = source.get("acquisition_resolution") or ""
    if excluded and not exact_locations:
        resolution = "internal_or_unused_no_acquisition"
    skill = source.get("skill") or {}
    return {
        "stable_id": source["stable_id"], "id": source["id"],
        "name": source["name"],
        # EquipParamWeapon reserves the 50,000,000 range for ammunition.
        # The handoff summary independently confirms these exact row counts.
        "category": (
            "ammunition" if 50_000_000 <= int(source["id"]) < 60_000_000
            else "weapon"
        ),
        "icon_id": source.get("icon_id"), "weapon_type": source.get("weapon_type"),
        "weight": source.get("weight", 0),
        "lore_description": source.get("lore_description") or "",
        "effect_description": source.get("effect_description") or "",
        "skill": {"id": skill.get("id"), "name": skill.get("name") or ""},
        "requirements": dict(source.get("requirements") or {}),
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
            {key: row[key] for key in ("map_id", "event_id", "lot_id", "confidence") if key in row}
            for row in source.get("map_area_locations") or () if isinstance(row, dict)
        ],
        "acquisition_resolution": resolution,
        "location_coverage": {
            **(source.get("location_coverage") or {}),
            "exact_location_count": len(exact_locations),
            "has_exact_location": bool(exact_locations),
            "excluded_invalid_zero_lot_locations": excluded,
        },
        "coverage": dict(source.get("coverage") or {}),
    }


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
            raise RuntimeError("Weapon handoff manifest failed validation")
        members = {row["path"]: row for row in manifest.get("files") or []}
        for game, (version, member, count) in EXPECTED.items():
            raw = source_zip.read(member)
            if hashlib.sha256(raw).hexdigest() != members.get(member, {}).get("sha256"):
                raise RuntimeError(f"Handoff member checksum mismatch: {member}")
            source = json.loads(raw)
            if (
                source.get("schema") != SOURCE_SCHEMA or source.get("game") != game
                or source.get("version") != version or len(source.get("records") or ()) != count
            ):
                raise RuntimeError(f"Invalid weapon handoff member: {member}")
            records = [_compact_record(row) for row in source["records"]]
            if len({row["stable_id"] for row in records}) != count:
                raise RuntimeError(f"Duplicate stable weapon IDs: {game}")
            summary = {
                "records": count,
                "armaments": sum(row["category"] == "weapon" for row in records),
                "ammunition": sum(row["category"] == "ammunition" for row in records),
                "with_exact_location": sum(bool(row["exact_locations"]) for row in records),
                "with_dynamic_event_map": sum(bool(row["map_area_locations"]) for row in records),
                "classified_without_exact_location": sum(not row["exact_locations"] for row in records),
                "exact_location_instances": sum(len(row["exact_locations"]) for row in records),
                "excluded_invalid_zero_lot_locations": sum(
                    row["location_coverage"]["excluded_invalid_zero_lot_locations"] for row in records
                ),
            }
            if (
                summary["armaments"] != int((source.get("summary") or {}).get("armaments") or 0)
                or summary["ammunition"] != int((source.get("summary") or {}).get("ammunition") or 0)
            ):
                raise RuntimeError(f"Weapon/ammunition classification mismatch: {game}")
            payload = {
                "schema": "questlog.weapon-site-release.v1", "game": game,
                "version": version, "source_archive_sha256": archive_sha256,
                "source_member_sha256": members[member]["sha256"],
                "source_summary": source.get("summary") or {},
                "release_summary": summary, "records": records,
            }
            output = args.output_dir / f"{game}_weapon_site_v{version.replace('.', '_')}.json.gz"
            _write_release(output, payload)
            print(f"{output}: {count} records; {summary['with_exact_location']} with exact locations")


if __name__ == "__main__":
    main()
