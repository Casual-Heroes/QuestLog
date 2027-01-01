"""Checksum-pinned, player-facing ER/ERR talisman catalog release."""

from __future__ import annotations

from functools import lru_cache
import gzip
import hashlib
import json
from pathlib import Path

from .er_err_equipment_locations import equipment_world_markers


SOURCE_ARCHIVE_SHA256 = (
    "194da9741fadc6b761dc8de23b5335a12bba48770bf9e6ae47c32581e1764f7f"
)
# Asset checksums are filled after deterministic release generation.
RELEASES = {
    "elden_ring": {
        "game": "er", "version": "1.17.3", "count": 154,
        "file": "er_talisman_site_v1_17_3.json.gz",
        "sha256": "1403aead304597641901c769d528137f4ac7e90a1449e3a99e06af0b6e504b96",
    },
    "err": {
        "game": "err", "version": "2.3.7.1", "count": 168,
        "file": "err_talisman_site_v2_3_7_1.json.gz",
        "sha256": "9fe80e30a957b3d9e6f6383773136ccc88506552832ebe50b190a766c17ac18c",
    },
}
_DATA_ROOT = Path(__file__).resolve().parent / "data"


def _name_key(value):
    return " ".join(str(value or "").casefold().replace("’", "'").split())


@lru_cache(maxsize=2)
def talisman_release(game):
    if game == 'err':
        from .err_23101 import equipment
        return equipment('talisman')
    expected = RELEASES.get(game)
    if not expected:
        raise ValueError("Unsupported ER/ERR talisman game")
    content = (_DATA_ROOT / expected["file"]).read_bytes()
    if not expected["sha256"] or hashlib.sha256(content).hexdigest() != expected["sha256"]:
        raise RuntimeError(f"Talisman release checksum mismatch: {game}")
    payload = json.loads(gzip.decompress(content))
    records = payload.get("records") or []
    if (
        payload.get("schema") != "questlog.talisman-site-release.v2"
        or payload.get("game") != expected["game"]
        or payload.get("version") != expected["version"]
        or payload.get("source_archive_sha256") != SOURCE_ARCHIVE_SHA256
        or len(records) != expected["count"]
        or len({_name_key(row.get("name")) for row in records}) != len(records)
    ):
        raise RuntimeError(f"Invalid talisman release contract: {game}")
    if game == 'err':
        from .err_equipment_2391 import apply_equipment_projection
        payload = apply_equipment_projection(payload, 'talisman')
    if game == "elden_ring":
        from .er_base_map import prepare_equipment
        prepare_equipment(records)
    return payload


def talisman_records(game):
    return talisman_release(game)["records"]


@lru_cache(maxsize=2)
def talisman_name_index(game):
    return {_name_key(row.get("name")): row for row in talisman_records(game)}


def talisman_record(game, name):
    return talisman_name_index(game).get(_name_key(name))


@lru_cache(maxsize=2)
def talisman_world_markers(game):
    return equipment_world_markers(talisman_records(game), game, "talisman")
