"""Checksum-pinned, player-facing ER/ERR weapon catalog release."""

from __future__ import annotations

from functools import lru_cache
import gzip
import hashlib
import json
from pathlib import Path

from .er_err_equipment_locations import equipment_world_markers


SOURCE_ARCHIVE_SHA256 = "2b1f23c37bf0e7bb39453815d0b789f01f001b7e72595cd4422058c4d8e2097f"
RELEASES = {
    "elden_ring": {
        "game": "er", "version": "1.17.3", "count": 548,
        "file": "er_weapon_site_v1_17_3.json.gz",
        "sha256": "78b49de906c6b155249fff2d6f23e81c34dc5b167fdc1e74868c6fba1705b367",
    },
    "err": {
        "game": "err", "version": "2.3.8.1", "count": 602,
        "file": "err_weapon_site_v2_3_8_1.json.gz",
        "root": Path(__file__).resolve().parents[1] / "runtime_data/err_map_site/releases/err-2.3.8.1-map-site-v1",
        "sha256": "f6845e711e71be68c6fa2062d7630488f18e34137ce48bcdc071c1cb8863e181",
        "source_archive_sha256": "f52eb814c5b86cfe56b264c54dcdb1e6280d7da5ab82cfbc7842825632460f46",
    },
}
_DATA_ROOT = Path(__file__).resolve().parent / "data"


def _add_base_game_skills(records):
    from .er_err_regulation_release import category_payload

    weapons = {row["id"]: row["fields"] for row in category_payload("er", "weapon")["rows"]}
    arts = {row["id"]: row for row in category_payload("er", "sword_arts")["rows"]}
    # DLC English ArtsName_dlc01 text row 4200. The regulation export
    # retains the text ID but has no English label for this particular row.
    dlc_names = {4200: "Shield Strike"}
    for record in records:
        skill_id = weapons[record["id"]]["swordArtsParamId"]
        art = arts.get(skill_id, {})
        text_id = art.get("fields", {}).get("textId")
        same_text = arts.get(text_id, {})
        name = art.get("name") or ""
        if not name or name == "%null%":
            name = dlc_names.get(text_id) or (
                same_text.get("name") if same_text.get("fields", {}).get("textId") == text_id else ""
            ) or ""
        if record["category"] == "ammunition":
            name, status = "", "not_applicable"
        else:
            if name == "%null%":
                name = ""
            status = "none" if name == "No Skill" else "verified" if name else "unavailable"
        record["skill"] = {"id": skill_id, "text_id": text_id, "name": name, "status": status}


def _name_key(value):
    return " ".join(str(value or "").casefold().replace("’", "'").split())


@lru_cache(maxsize=2)
def weapon_release(game):
    if game == 'err':
        from .err_23101 import equipment
        return equipment('weapon')
    expected = RELEASES.get(game)
    if not expected:
        raise ValueError("Unsupported ER/ERR weapon game")
    content = (expected.get("root", _DATA_ROOT) / expected["file"]).read_bytes()
    if hashlib.sha256(content).hexdigest() != expected["sha256"]:
        raise RuntimeError(f"Weapon release checksum mismatch: {game}")
    payload = json.loads(gzip.decompress(content))
    records = payload.get("records") or []
    if (
        payload.get("schema") != "questlog.weapon-site-release.v1"
        or payload.get("game") != expected["game"]
        or payload.get("version") != expected["version"]
        or payload.get("source_archive_sha256") != expected.get("source_archive_sha256", SOURCE_ARCHIVE_SHA256)
        or len(records) != expected["count"]
        or len({row.get("stable_id") for row in records}) != len(records)
    ):
        raise RuntimeError(f"Invalid weapon release contract: {game}")
    _add_base_game_skills(records)
    if game == "elden_ring":
        from .er_base_map import prepare_equipment
        prepare_equipment(records)
    return payload


def weapon_records(game):
    return weapon_release(game)["records"]


def weapon_release_versions(game):
    """Keep acquisition provenance separate from the active combat baseline."""
    from .er_err_regulation_release import VERSIONS

    acquisition = weapon_release(game)["version"]
    calculation = VERSIONS["err" if game == "err" else "er"]
    return {
        "acquisition_version": acquisition,
        "calculation_version": calculation,
        "calculation_upgrade_pending": acquisition != calculation,
    }


@lru_cache(maxsize=2)
def weapon_name_index(game):
    records = weapon_records(game)
    index = {_name_key(row.get("name")): row for row in records}
    if game == "err":
        # A disabled copy shares the display name. Name-only lookups should
        # resolve to the public weapon that the invasion actually awards.
        index[_name_key("Vyke's War Spear")] = next(row for row in records if row["id"] == 17050000)
    return index


def weapon_record(game, name, regulation_id=None):
    if game == "err" and regulation_id in (17050000, 17080000):
        return next((row for row in weapon_records(game) if row["id"] == regulation_id), None)
    key = _name_key(name)
    if game == "err" and key == _name_key("Erdsteel Dagger"):
        key = _name_key("Brass Dagger")
    return weapon_name_index(game).get(key)


@lru_cache(maxsize=2)
def weapon_world_markers(game):
    return equipment_world_markers(weapon_records(game), game, "weapon")
