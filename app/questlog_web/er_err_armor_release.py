"""Checksum-pinned, player-facing ER/ERR armor catalog release."""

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
RELEASES = {
    "elden_ring": {
        "game": "er", "version": "1.17.3", "count": 587,
        "file": "er_armor_site_v1_17_3.json.gz",
        "sha256": "6ccb35a873ecd84e23feed477ece880878f3514be847ba4703c43efb0c06477e",
    },
    "err": {
        "game": "err", "version": "2.3.7.1", "count": 771,
        "file": "err_armor_site_v2_3_7_1.json.gz",
        "sha256": "eaeacbe2d23f80578049ade9647c5295bbc9c4dcf4e367056b898444115f31f0",
    },
}
_DATA_ROOT = Path(__file__).resolve().parent / "data"


def _name_key(value):
    return " ".join(str(value or "").casefold().replace("’", "'").split())


@lru_cache(maxsize=2)
def armor_release(game):
    if game == 'err':
        from .err_23101 import equipment
        return equipment('armor')
    expected = RELEASES.get(game)
    if not expected:
        raise ValueError("Unsupported ER/ERR armor game")
    content = (_DATA_ROOT / expected["file"]).read_bytes()
    if hashlib.sha256(content).hexdigest() != expected["sha256"]:
        raise RuntimeError(f"Armor release checksum mismatch: {game}")
    payload = json.loads(gzip.decompress(content))
    records = payload.get("records") or []
    if (
        payload.get("schema") != "questlog.armor-site-release.v2"
        or payload.get("game") != expected["game"]
        or payload.get("version") != expected["version"]
        or payload.get("source_archive_sha256") != SOURCE_ARCHIVE_SHA256
        or len(records) != expected["count"]
        or len({_name_key(row.get("name")) for row in records}) != len(records)
    ):
        raise RuntimeError(f"Invalid armor release contract: {game}")
    if game == 'err':
        from .err_equipment_2391 import apply_equipment_projection
        payload = apply_equipment_projection(payload, 'armor')
    if game == "elden_ring":
        from .er_base_map import prepare_equipment
        prepare_equipment(records)
    return payload


def armor_records(game):
    return armor_release(game)["records"]


@lru_cache(maxsize=2)
def armor_name_index(game):
    return {_name_key(row.get("name")): row for row in armor_records(game)}


def armor_record(game, name):
    return armor_name_index(game).get(_name_key(name))


@lru_cache(maxsize=2)
def armor_world_markers(game):
    return equipment_world_markers(armor_records(game), game, "armor")
