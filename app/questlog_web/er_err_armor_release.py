"""Checksum-pinned, player-facing ER/ERR armor catalog release."""

from __future__ import annotations

from functools import lru_cache
import gzip
import hashlib
import json
import math
from pathlib import Path


SOURCE_ARCHIVE_SHA256 = (
    "b12a3cc54943b0143e12e6a0e72a978e7bfec6f7bf8bc3d03dfbffca60f55bce"
)
RELEASES = {
    "elden_ring": {
        "game": "er", "version": "1.17.3", "count": 587,
        "file": "er_armor_site_v1_17_3.json.gz",
        "sha256": "9d012c5ae17db6999568dac92a733a540cdba86954e250b6c5b18003dfa283c3",
    },
    "err": {
        "game": "err", "version": "2.3.7.1", "count": 771,
        "file": "err_armor_site_v2_3_7_1.json.gz",
        "sha256": "98db3bc008f6f0aa3c24811a2c1ee3e3f89d6377ba540252cce63c0c3249c07c",
    },
}
_DATA_ROOT = Path(__file__).resolve().parent / "data"


def _name_key(value):
    return " ".join(str(value or "").casefold().replace("’", "'").split())


@lru_cache(maxsize=2)
def armor_release(game):
    expected = RELEASES.get(game)
    if not expected:
        raise ValueError("Unsupported ER/ERR armor game")
    content = (_DATA_ROOT / expected["file"]).read_bytes()
    if hashlib.sha256(content).hexdigest() != expected["sha256"]:
        raise RuntimeError(f"Armor release checksum mismatch: {game}")
    payload = json.loads(gzip.decompress(content))
    records = payload.get("records") or []
    if (
        payload.get("schema") != "questlog.armor-site-release.v1"
        or payload.get("game") != expected["game"]
        or payload.get("version") != expected["version"]
        or payload.get("source_archive_sha256") != SOURCE_ARCHIVE_SHA256
        or len(records) != expected["count"]
        or len({_name_key(row.get("name")) for row in records}) != len(records)
    ):
        raise RuntimeError(f"Invalid armor release contract: {game}")
    return payload


def armor_records(game):
    return armor_release(game)["records"]


@lru_cache(maxsize=2)
def armor_name_index(game):
    return {_name_key(row.get("name")): row for row in armor_records(game)}


def armor_record(game, name):
    return armor_name_index(game).get(_name_key(name))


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
def armor_world_markers(game):
    markers = []
    for record in armor_records(game):
        for acquisition in record.get("acquisitions") or []:
            for placement in acquisition.get("placements") or []:
                coordinate = _world_position(placement)
                if not coordinate:
                    continue
                lot_id = acquisition.get("lot_id")
                part_name = str(placement.get("part_name") or "placement")
                markers.append({
                    "id": (
                        f"{game}:armor:{record['id']}:{lot_id or 0}:"
                        f"{placement.get('map_id')}:{part_name}"
                    ),
                    **coordinate,
                    "kind": "armor", "kinds": ["armor"],
                    "label": record["name"],
                    "description": (
                        f"{'Chest or fixed pickup' if placement.get('in_chest') else 'Fixed pickup'} "
                        f"for {record['name']}."
                    ),
                    "loot": [{
                        "id": record["stable_id"], "name": record["name"],
                        "category": "armor",
                        "quantity": acquisition.get("quantity", 1),
                    }],
                    "lot_id": lot_id,
                    "acquisition_label": (
                        "Chest or fixed armor pickup"
                        if placement.get("in_chest") else "Fixed armor pickup"
                    ),
                    "acquisition_source_type": "map_pickup",
                    "source": "armor_site_handoff",
                    "source_map_id": placement.get("map_id"),
                    "source_local_position": list(placement.get("position") or []),
                    "in_chest": bool(placement.get("in_chest")),
                })
    return tuple(markers)
