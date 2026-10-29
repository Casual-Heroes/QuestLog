"""Checksum-pinned, player-facing ER/ERR talisman catalog release."""

from __future__ import annotations

from functools import lru_cache
import gzip
import hashlib
import json
import math
from pathlib import Path


SOURCE_ARCHIVE_SHA256 = (
    "00b779b1b319a402cf9971384ed6a9f5ce00edae92c03faa326aadc20d55ed3d"
)
# Asset checksums are filled after deterministic release generation.
RELEASES = {
    "elden_ring": {
        "game": "er", "version": "1.17.3", "count": 154,
        "file": "er_talisman_site_v1_17_3.json.gz",
        "sha256": "c1b5a4d370788aac3ed7dcbd4502ecbd1975fe8625ee2d28a56e2133a698eaaf",
    },
    "err": {
        "game": "err", "version": "2.3.7.1", "count": 168,
        "file": "err_talisman_site_v2_3_7_1.json.gz",
        "sha256": "3ab457f48d646422e55bddb396729d76ed5e8944cfa5b6d664b2462473211b49",
    },
}
_DATA_ROOT = Path(__file__).resolve().parent / "data"


def _name_key(value):
    return " ".join(str(value or "").casefold().replace("’", "'").split())


@lru_cache(maxsize=2)
def talisman_release(game):
    expected = RELEASES.get(game)
    if not expected:
        raise ValueError("Unsupported ER/ERR talisman game")
    content = (_DATA_ROOT / expected["file"]).read_bytes()
    if not expected["sha256"] or hashlib.sha256(content).hexdigest() != expected["sha256"]:
        raise RuntimeError(f"Talisman release checksum mismatch: {game}")
    payload = json.loads(gzip.decompress(content))
    records = payload.get("records") or []
    if (
        payload.get("schema") != "questlog.talisman-site-release.v1"
        or payload.get("game") != expected["game"]
        or payload.get("version") != expected["version"]
        or payload.get("source_archive_sha256") != SOURCE_ARCHIVE_SHA256
        or len(records) != expected["count"]
        or len({_name_key(row.get("name")) for row in records}) != len(records)
    ):
        raise RuntimeError(f"Invalid talisman release contract: {game}")
    return payload


def talisman_records(game):
    return talisman_release(game)["records"]


@lru_cache(maxsize=2)
def talisman_name_index(game):
    return {_name_key(row.get("name")): row for row in talisman_records(game)}


def talisman_record(game, name):
    return talisman_name_index(game).get(_name_key(name))


def _world_position(placement):
    map_id = str(placement.get("map_id") or "").casefold()
    position = placement.get("position")
    if (
        not map_id.startswith(("m60_", "m61_"))
        or not isinstance(position, list) or len(position) < 3
    ):
        return None
    parts = map_id.split("_")
    try:
        grid_x, grid_z = int(parts[1]), int(parts[2])
        local_x, local_z = float(position[0]), float(position[2])
    except (IndexError, TypeError, ValueError):
        return None
    x = grid_x * 256 + local_x - 32 * 256 + 1152
    y = 64 * 256 - (grid_z * 256 + local_z) + 128
    if not math.isfinite(x) or not math.isfinite(y):
        return None
    return {
        "layer": "shadow_realm" if map_id.startswith("m61_") else "lands_between",
        "x": round(x, 2), "y": round(y, 2),
    }


@lru_cache(maxsize=2)
def talisman_world_markers(game):
    markers, seen = [], set()
    for record in talisman_records(game):
        placements = []
        for acquisition in record.get("acquisitions") or []:
            if acquisition.get("source_type") != "map_lot":
                continue
            placements.extend((placement, acquisition) for placement in acquisition.get("placements") or [])
        placements.extend(
            (placement, {"lot_id": placement.get("entity_id"), "quantity": 1})
            for placement in record.get("encounter_reward_placements") or []
        )
        for placement, acquisition in placements:
            coordinate = _world_position(placement)
            if not coordinate:
                continue
            identity = (
                record["id"], placement.get("map_id"),
                tuple(placement.get("position") or []),
            )
            if identity in seen:
                continue
            seen.add(identity)
            encounter = placement.get("placement_type") == "encounter_reward"
            label = "Encounter reward" if encounter else (
                "Chest or fixed pickup" if placement.get("in_chest") else "Fixed pickup"
            )
            markers.append({
                "id": f"{game}:talisman:{record['id']}:{len(markers)}",
                **coordinate,
                "kind": "talisman", "kinds": ["talisman"],
                "label": record["name"],
                "description": f"{label} for {record['name']}.",
                "loot": [{
                    "id": record["stable_id"], "name": record["name"],
                    "category": "talisman", "quantity": acquisition.get("quantity", 1),
                }],
                "lot_id": acquisition.get("lot_id"),
                "acquisition_label": label,
                "acquisition_source_type": "encounter_reward" if encounter else "map_pickup",
                "source": "talisman_location_handoff",
                "source_map_id": placement.get("map_id"),
                "source_local_position": list(placement.get("position") or []),
                "in_chest": bool(placement.get("in_chest")),
            })
    return tuple(markers)
