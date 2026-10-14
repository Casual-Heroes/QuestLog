"""Immutable ER/ERR site-media release helpers.

The gameplay/stat catalogs remain authoritative in the existing Soulslike
database.  This module adds only the build-pinned public images and map data
from the EldenTracker handoff.  Runtime reads are restricted to a generated
allowlist whose entries were size/hash checked during staging.
"""

from __future__ import annotations

from functools import lru_cache
import hashlib
import json
from pathlib import Path
import re

from django.conf import settings


ARCHIVE_SHA256 = "b1b3ad9cf3f33a983bb3e3e76ac531b5383f73e54b67b3df54339c5abdbdbca4"
RELEASE_ID = "er-25080141-err-2.3.5.3-complete-site-v4"
SUPPORTED_GAMES = frozenset({"elden_ring", "err"})
SAFE_CATEGORIES = frozenset({
    "weapon", "armor", "talisman", "spell", "ash_of_war", "item",
})
MAP_KIND_REPRESENTATIVES = {
    "grace": ("item", "Grace Mimic"),
    "boss": ("item", "Remembrance of the Grafted"),
    "npc": ("item", "Furlcalling Finger Remedy"),
    "dungeon": ("item", "Stonesword Key"),
    "weapon": ("weapon", "Claymore"),
    "talisman": ("talisman", "Crimson Amber Medallion"),
    "armor": ("armor", "Knight Helm"),
    "spell": ("spell", "Glintstone Pebble"),
    "ash_of_war": ("ash_of_war", "Ash of War: Determination"),
    "spirit": ("item", "Lone Wolf Ashes"),
    "golden": ("item", "Golden Seed"),
    "tear": ("item", "Sacred Tear"),
    "crystal": ("item", "Crimson Crystal Tear"),
    "greatrune": ("item", "Godrick's Great Rune"),
    "larval": ("item", "Larval Tear"),
    "memory": ("item", "Memory Stone"),
    "whetblade": ("item", "Iron Whetblade"),
    "region": ("item", "Map: Limgrave, West"),
    "item": ("item", "Smithing Stone [1]"),
}
_SAFE_ASSET_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./-]{0,190}$")


def release_root():
    configured = getattr(settings, "ER_ERR_SITE_RELEASE_ROOT", "")
    base = Path(configured) if configured else (
        Path(settings.BASE_DIR) / "app" / "runtime_data" / "er_err_site"
    )
    return (base.resolve() / RELEASE_ID).resolve()


def _name_key(value):
    return " ".join(str(value or "").casefold().replace("’", "'").split())


@lru_cache(maxsize=1)
def release_manifest():
    path = release_root() / "release.json"
    try:
        raw = path.read_bytes()
        value = json.loads(raw.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if (
        not isinstance(value, dict)
        or value.get("release_id") != RELEASE_ID
        or value.get("archive_sha256") != ARCHIVE_SHA256
        or value.get("status") != "active"
    ):
        return {}
    return value


def clear_release_cache():
    release_manifest.cache_clear()
    map_payload.cache_clear()


def item_icon_url(game, category, name):
    """Return a same-origin URL only for a staged, allowlisted public icon."""
    game = str(game or "")
    category = str(category or "")
    if game not in SUPPORTED_GAMES or category not in SAFE_CATEGORIES:
        return ""
    entry = (
        release_manifest().get("icons", {}).get(game, {}).get(category, {})
        .get(_name_key(name))
    )
    key = str((entry or {}).get("key") or "")
    if not _SAFE_ASSET_KEY.fullmatch(key):
        return ""
    return f"/api/soulslike/site-media/{game}/{key}/"


def map_kind_icon_url(game, kind):
    """Use one verified in-game item as the visual key for each map filter."""
    category_name = MAP_KIND_REPRESENTATIVES.get(str(kind or ""))
    if not category_name:
        return ""
    return item_icon_url(game, *category_name)


def public_asset(game, asset_key):
    """Resolve one allowlisted file and re-check its immutable receipt."""
    if game not in SUPPORTED_GAMES or not _SAFE_ASSET_KEY.fullmatch(asset_key or ""):
        return None
    receipt = release_manifest().get("assets", {}).get(game, {}).get(asset_key)
    if not isinstance(receipt, dict) or receipt.get("mime") != "image/webp":
        return None
    root = release_root()
    path = (root / str(receipt.get("path") or "")).resolve()
    if root not in path.parents or not path.is_file():
        return None
    try:
        content = path.read_bytes()
    except OSError:
        return None
    if len(content) != int(receipt.get("bytes") or -1):
        return None
    digest = hashlib.sha256(content).hexdigest()
    if digest != receipt.get("sha256"):
        return None
    return path, receipt


@lru_cache(maxsize=2)
def map_payload(game):
    if game not in SUPPORTED_GAMES:
        return {}
    manifest = release_manifest()
    path_value = manifest.get("maps", {}).get(game, {}).get("payload")
    if not isinstance(path_value, str):
        return {}
    root = release_root()
    path = (root / path_value).resolve()
    if root not in path.parents:
        return {}
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if not isinstance(value, dict):
        return {}
    for layer in value.get("layers", []):
        if not isinstance(layer, dict):
            continue
        layer["image_url"] = map_image_url(game, str(layer.get("image_key") or ""))
        layer["preview_url"] = map_image_url(game, str(layer.get("preview_key") or ""))
        prefix = str(layer.get("tile_key_prefix") or "")
        if _SAFE_ASSET_KEY.fullmatch(prefix):
            layer["tile_url_prefix"] = f"/api/soulslike/site-media/{game}/{prefix}/"
    for kind in value.get("kinds", []):
        if isinstance(kind, dict):
            kind["image_url"] = map_kind_icon_url(game, kind.get("id"))
    return value


def map_image_url(game, asset_key):
    """Return a same-origin URL for one allowlisted complete map image."""
    if game not in SUPPORTED_GAMES or not _SAFE_ASSET_KEY.fullmatch(asset_key or ""):
        return ""
    if asset_key not in release_manifest().get("assets", {}).get(game, {}):
        return ""
    return f"/api/soulslike/site-media/{game}/{asset_key}/"


def map_item_acquisitions(game, category, name):
    """Return public overworld pickup evidence for one exact catalog item."""
    needle = _name_key(name)
    if game not in SUPPORTED_GAMES or category not in SAFE_CATEGORIES or not needle:
        return []
    labels = {"lands_between": "The Lands Between", "shadow_realm": "Realm of Shadow"}
    rows = []
    seen = set()
    for marker in map_payload(game).get("markers", []):
        if not any(
            loot.get("category") == category and _name_key(loot.get("name")) == needle
            for loot in marker.get("loot", [])
        ):
            continue
        identity = (marker.get("layer"), marker.get("lot_id"), marker.get("x"), marker.get("y"))
        if identity in seen:
            continue
        seen.add(identity)
        rows.append({
            "label": f"{labels.get(marker.get('layer'), 'World')} treasure",
            "source_type": "map_pickup", "source_id": marker.get("lot_id"),
            "quantity": next((
                loot.get("quantity", 1) for loot in marker.get("loot", [])
                if loot.get("category") == category and _name_key(loot.get("name")) == needle
            ), 1),
            "map_layer": marker.get("layer"), "map_x": marker.get("x"),
            "map_y": marker.get("y"),
        })
    return rows
