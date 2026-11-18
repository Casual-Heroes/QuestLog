"""Pinned, ERR-only acquisition fixes; never infer world coordinates."""

from collections import Counter
from copy import deepcopy
import hashlib
import json
import math
from pathlib import Path


CORRECTION_FILE = Path(__file__).parent / "data/acquisition_corrections/lizard_greatsword_2_3_8_1.json"
CORRECTION_SHA256 = "a56a10c9df315bf8a5267ab522301be8c67e1f5e53ac2efd1df5814e8bb7fafa"
ARCHIVE_SHA256 = "eae149bb8f8ae02f4bc0e3a96cd98155c100b7b6253ef13c75c98b615434dfcf"
MAP_COUNTS = {"m40_00_00_00": 11, "m40_01_00_00": 9, "m30_08_00_00": 1}
DUNGEON_ANCHORS = {
    "m40_00_00_00": ("reference:g74000", "shadow_realm", "DLC · Realm of Shadow"),
    "m40_01_00_00": ("reference:g74001", "shadow_realm", "DLC · Realm of Shadow"),
    "m30_08_00_00": ("reference:g73008", "lands_between", "Base game · Lands Between"),
}


def apply_acquisition_corrections(payload):
    if payload.get("game") != "err" or payload.get("version") != "2.3.8.1":
        return payload
    content = CORRECTION_FILE.read_bytes()
    if hashlib.sha256(content).hexdigest() != CORRECTION_SHA256:
        raise RuntimeError("ERR acquisition correction checksum mismatch")
    document = json.loads(content)
    record = document["record"]
    acquisition = record["acquisition"]
    placements = acquisition["verified_placements"]
    if (
        document.get("schema") != "questlog.err.acquisition-correction.v1"
        or document.get("game") != "elden-ring-reforged"
        or document.get("game_version") != payload["version"]
        or record.get("id") != 3520000
        or record.get("name") != "Lizard Greatsword"
        or acquisition.get("item_lot_id") != 587000580
        or len(placements) != 21
        or Counter(p["map_id"] for p in placements) != MAP_COUNTS
        or len({(p["map_id"], p["msb_part_name"], p["entity_id"]) for p in placements}) != 21
        or any(p["npc_param_id"] not in acquisition["eligible_npc_param_ids"] for p in placements)
        or any(not math.isfinite(p["position"][axis]) for p in placements for axis in ("x", "y", "z"))
    ):
        raise RuntimeError("Invalid ERR acquisition correction")
    result = deepcopy(payload)
    matches = [r for r in result["records"] if r.get("stable_id") == "err:weapon:3520000"]
    if len(matches) != 1:
        raise RuntimeError("ERR acquisition correction target missing or duplicated")
    target = matches[0]
    previous_count = len(target.get("exact_locations") or [])
    target["exact_locations"] = [
        {
            "location_type": "enemy_drop", "map_id": p["map_id"],
            "location_name": p["location_name"], "entity_id": p["entity_id"],
            "part_name": p["msb_part_name"], "npc_param_id": p["npc_param_id"],
            "local_xyz": [p["position"][axis] for axis in ("x", "y", "z")],
            "lot_id": acquisition["item_lot_id"], "confidence": "exact",
            "enemy_display_name": acquisition["enemy_display_name"],
            "base_drop_chance_percent": acquisition["base_drop_chance_percent"],
            "dungeon_anchor_id": DUNGEON_ANCHORS[p["map_id"]][0],
            "map_layer": DUNGEON_ANCHORS[p["map_id"]][1],
            "world_area_label": DUNGEON_ANCHORS[p["map_id"]][2],
        }
        for p in placements
    ]
    target.setdefault("location_coverage", {}).update(exact_location_count=21, has_exact_location=True)
    target["acquisition_correction"] = {
        "sha256": CORRECTION_SHA256, "archive_sha256": ARCHIVE_SHA256,
        "replaced_location_count": previous_count, "verified_placement_count": 21,
    }
    summary = result.get("release_summary", {})
    if "exact_location_instances" in summary:
        summary["exact_location_instances"] += 21 - previous_count
    return result
