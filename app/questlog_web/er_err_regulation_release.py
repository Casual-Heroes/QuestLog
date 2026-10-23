"""Validated, regulation-only ER/ERR release access.

This release is deliberately independent from ``er_err_site_release``.  The
regulation handoff does not contain maps, icons, events, or localization and
must never replace those verified assets.
"""

from __future__ import annotations

from functools import lru_cache
import json
from pathlib import Path
from copy import deepcopy


ARCHIVE_SHA256 = "cb551e3db0c0170bbea530f1b9483f9a1c4a20ad689f283f17cd503c3e3e025f"
RELEASE_ID = "er-1.17.3-err-2.3.7.1-regulation-v1"
VERSIONS = {"er": "1.17.3", "err": "2.3.7.1"}
CATEGORIES = frozenset({
    "armor", "ash_of_war", "atk_npc", "atk_pc",
    "attack_element_correct", "behavior", "behavior_pc", "bullet",
    "bullet_create_limit", "calc_correct_graph", "class",
    "enemy_item_lot", "final_damage_rate", "goods", "magic",
    "map_default_info", "npc", "play_region", "player_common",
    "reinforce_protector", "reinforce_weapon", "shop", "sp_effect",
    "sp_effect_vfx", "sword_arts", "talisman", "toughness", "weapon",
})

_ROOT = Path(__file__).resolve().parents[1] / "runtime_data" / "er_err_regulation"


def release_root() -> Path:
    return _ROOT / "releases" / RELEASE_ID


@lru_cache(maxsize=1)
def release_manifest() -> dict:
    active = json.loads((_ROOT / "active.json").read_text(encoding="utf-8"))
    if active.get("release_id") != RELEASE_ID:
        raise RuntimeError("Unexpected active ER/ERR regulation release")
    payload = json.loads((release_root() / "release.json").read_text(encoding="utf-8"))
    if (
        payload.get("release_id") != RELEASE_ID
        or payload.get("archive_sha256") != ARCHIVE_SHA256
        or payload.get("versions") != VERSIONS
    ):
        raise RuntimeError("Invalid active ER/ERR regulation release receipt")
    return payload


@lru_cache(maxsize=56)
def category_payload(game: str, category: str) -> dict:
    if game not in VERSIONS or category not in CATEGORIES:
        raise ValueError("Unsupported ER/ERR regulation category")
    release_manifest()
    payload = json.loads(
        (release_root() / "data" / game / f"{category}.json").read_text(
            encoding="utf-8"
        )
    )
    if (
        payload.get("game") != game
        or payload.get("category") != category
        or payload.get("row_count") != len(payload.get("rows") or ())
    ):
        raise RuntimeError(f"Invalid regulation payload: {game}/{category}")
    return payload


def clear_release_cache() -> None:
    release_manifest.cache_clear()
    category_payload.cache_clear()


def apply_builder_release(payload: dict, game: str) -> dict:
    """Overlay only fields proven changed and represented by the compact builder."""
    release_manifest()
    payload["regulation_version"] = VERSIONS[game]
    payload["source_release"] = (
        "Elden Ring 1.17.3 regulation handoff"
        if game == "er"
        else "Elden Ring Reforged 2.3.7.1 regulation handoff"
    )
    payload["regulation_release_id"] = RELEASE_ID
    payload["regulation_archive_sha256"] = ARCHIVE_SHA256
    if game == "err":
        for weapon in (payload.get("weapons") or {}).values():
            variants = weapon.get("variants") if isinstance(weapon, dict) else None
            if not isinstance(variants, dict):
                variants = weapon
            for variant in variants.values():
                if not isinstance(variant, dict):
                    continue
                if variant.get("regulation_id") == 44500000:
                    variant["stamina_consumption_rate"] = 1.125
    return payload


def apply_boss_release(payload: dict) -> dict:
    """Apply exact changed ERR NpcParam HP rows by stable row ID."""
    release_manifest()
    hp_by_id = {46200062: 6766, 46200063: 6766, 46200952: 6766}
    result = deepcopy(payload)
    game = (result.get("games") or {}).get("err") or {}
    game["regulation_version"] = VERSIONS["err"]
    for profile in (game.get("bosses") or {}).values():
        hp = hp_by_id.get(profile.get("npc_param_id"))
        if hp is None:
            continue
        profile["hp"] = hp
        profile["base_npc_hp"] = hp
        scaling = profile.get("area_scaling") or {}
        multiplier = scaling.get("hp_multiplier")
        if multiplier is not None:
            scaling["area_scaled_hp"] = round(hp * float(multiplier))
        profile["regulation_verification"] = {
            "game_version": VERSIONS["err"],
            "source_table": "NpcParam",
            "source_row_id": profile.get("npc_param_id"),
            "release_id": RELEASE_ID,
        }
    return result


def apply_goods_release(rows: list[dict], game: str) -> list[dict]:
    """Overlay exact changed shop rows without rebuilding location evidence."""
    if game != "err":
        return rows
    release_manifest()
    shop_changes = {
        100010: {"price": 800},
        100011: {"price": 400, "quantity": 12},
    }
    for row in rows:
        acquisitions = []
        for acquisition in row.get("acquisitions") or []:
            updated = dict(acquisition)
            change = shop_changes.get(updated.get("source_id"))
            if change:
                updated.update(change)
                updated["regulation_version"] = VERSIONS["err"]
            acquisitions.append(updated)
        row["acquisitions"] = acquisitions
    return rows
