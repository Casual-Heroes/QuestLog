"""Immutable ER/ERR site-media release helpers.

The gameplay/stat catalogs remain authoritative in the existing Soulslike
database.  This module adds only the build-pinned public images and map data
from the EldenTracker handoff.  Runtime reads are restricted to a generated
allowlist whose entries were size/hash checked during staging.
"""

from __future__ import annotations

from copy import deepcopy
from functools import lru_cache
import hashlib
import json
import math
from pathlib import Path
import re

from django.conf import settings

from .err_acquisition_routes import MATERIAL_PICKUPS, material_pickup_marker
from .er_err_armor_release import armor_world_markers
from .er_err_talisman_release import talisman_world_markers
from .er_err_weapon_release import weapon_world_markers, weapon_record, weapon_release_versions

from .er_err_regulation_release import item_record_patches


ARCHIVE_SHA256 = "c0f871079d3b0dff73a580116aa5682e09ced5f727007c3f9b1935f477b35013"
RELEASE_ID = "er-25080141-err-2.3.6.3-complete-site-v7"
SUPPORTED_GAMES = frozenset({"elden_ring", "err"})
SAFE_CATEGORIES = frozenset({
    "weapon", "armor", "talisman", "spell", "ash_of_war", "item",
})

# Roundtable Hold is a separate off-world hub and has no compatible map layer
# in the public atlas. The reference dataset packs its records into an ocean
# coordinate; retain those records in the database, but not as overworld pins.
ROUNDTABLE_HOLD_RELOCATED_MARKER_IDS = frozenset({
    "reference:r-M00-roundtable-hold",
    "reference:i691", "reference:i692", "reference:i693",
    *(
        f"reference:n{marker_id}"
        for marker_id in range(1553, 1571)
    ),
})

# Roundtable Hold uses a special legacy conversion rather than its m11_10
# interior coordinates. Regulation row 5 maps its base point to m60_40_35 at
# local X/Z -341.67/-47.78, which projects to this M00 atlas position.
ROUNDTABLE_HOLD_MAP_ANCHOR = {
    "layer": "lands_between",
    "x": 1706.33,
    "y": 7471.78,
    "world": "Table of Lost Grace · Roundtable Hold",
    "marker_id": "reference:g71190",
    "kind": "grace",
    "shared_map_anchor": True,
}
ROUNDTABLE_HOLD_SOURCE_ANCHOR = {"x": 2841.2, "y": 7610.0}
ROUNDTABLE_HOLD_MAP_OFFSET = {
    "x": ROUNDTABLE_HOLD_MAP_ANCHOR["x"] - ROUNDTABLE_HOLD_SOURCE_ANCHOR["x"],
    "y": ROUNDTABLE_HOLD_MAP_ANCHOR["y"] - ROUNDTABLE_HOLD_SOURCE_ANCHOR["y"],
}
ROUNDTABLE_HOLD_WEAPON_MARKER_COPY = {
    "reference:i691": {
        "acquisition_label": "Roundtable Hold event reward",
        "acquisition_source_type": "enemy_drop",
        "description": "Obtained during an encounter at Roundtable Hold.",
    },
    "reference:i692": {
        "acquisition_label": "Treasure in Roundtable Hold",
        "description": "Found inside Roundtable Hold.",
    },
    "reference:i693": {
        "acquisition_label": "Treasure in Roundtable Hold",
        "description": "Found inside Roundtable Hold.",
    },
}

# The database retains a few legacy/player-facing spell labels whose goods IDs
# are present in the release under their current regulation names. Keep these
# equivalences explicit: fuzzy matching here could silently attach the wrong
# icon to similarly named spells.
SPELL_ICON_ALIASES = {
    "elden_ring": {
        "aspect of the crucible: breath": "Aspects of the Crucible: Breath",
        "aspect of the crucible: horns": "Aspects of the Crucible: Horns",
        "gurrang's beast claw": "Gurranq's Beast Claw",
        "land of shadow (incantation)": "Land of Shadow",
    },
    "err": {
        "aspect of the crucible: breath": "Aspects of the Crucible: Breath",
        "aspect of the crucible: horns": "Aspects of the Crucible: Horns",
        "crystal barrage": "Glintstone Barrage",
        "crystal burst": "Glintstone Burst",
        "gurrang's beast claw": "Gurranq's Beast Claw",
        "land of shadow (incantation)": "Land of Shadow",
    },
}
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
    "quest": ("item", "Letter to Patches"),
    "rune_piece": ("item", "Rune Piece"),
    "ember_piece": ("item", "Ember Piece"),
    "scadutree_fragment": ("item", "Scadutree Fragment"),
    "revered_spirit_ash": ("item", "Revered Spirit Ash"),
    "item": ("item", "Smithing Stone [1]"),
}

BLESSING_MARKER_KINDS = {
    "scadutree fragment": ("scadutree_fragment", "Scadutree Fragments"),
    "revered spirit ash": ("revered_spirit_ash", "Revered Spirit Ashes"),
}

# Exact corrections for verified item identities that the original importer
# left under the generic goods marker type. Keep this list deliberately narrow;
# a name suffix is not enough evidence to reclassify every map record.
EXACT_ITEM_MARKER_KIND_OVERRIDES = {
    "arcane-knot crystal tear": "crystal",
}
ERR_MAP_ACQUISITION_SUPPLEMENT = (
    Path(__file__).resolve().parents[1]
    / "elden_ring_reforged"
    / "data"
    / "err_map_acquisition_markers_v2_3_6_3.json"
)
ERR_ARMOR_ACQUISITION_SUPPLEMENT = (
    Path(__file__).resolve().parents[1]
    / "elden_ring_reforged"
    / "data"
    / "err_armor_acquisition_markers_v2_3_7_1.json"
)
ERR_MAP_EVIDENCE_UPDATE = (
    Path(__file__).resolve().parents[1]
    / "elden_ring_reforged"
    / "data"
    / "map_evidence_update_2026_10_18.json"
)
ERR_MAP_EVIDENCE_SHA256 = (
    "a366e01b85a5d0a866fec4d0f96d62bf3a58ce4ff3facee2a77997028a50fc8f"
)
ERR_BOSS_MAP_REPLACEMENT = (
    Path(__file__).resolve().parents[1]
    / "elden_ring_reforged"
    / "data"
    / "err_2_3_6_3_boss_map_markers.json"
)
ERR_BOSS_MAP_REPLACEMENT_SHA256 = (
    "6a9863944864ec690f132c9d6dc7e7ad82cf5a98e37019ab61731fcc7eef9d54"
)
_ERR_WORLD_MAP_ID = re.compile(
    r"^m(?P<family>60|61)_(?P<grid_x>\d{2})_(?P<grid_z>\d{2})_\d{2}$"
)
ERR_BOSS_PLAYER_LOCATIONS = {
    "Elder Dragon Greyoll": "Greyoll's Dragonbarrow",
}
ERR_UNDERGROUND_BOSS_AREA_ANCHORS = {
    "Hallowhorn Grounds": "reference:r-M01-siofra-river",
    "Siofra River": "reference:r-M01-siofra-river",
    "Mohgwyn Palace": "reference:r-M01-mohgwyn-palace",
    "Night's Sacred Ground": "reference:r-M01-nokron-eternal-city",
    "Nokron, Eternal City": "reference:r-M01-nokron-eternal-city",
    "Ainsel River": "reference:r-M01-ainsel-river",
    "Deeproot Depths": "reference:r-M01-deeproot-depths",
    "Lake of Rot": "reference:r-M01-lake-of-rot",
    "Grand Cloister": "reference:r-M01-lake-of-rot",
    "Siofra Aqueduct": "reference:r-M01-nokron-eternal-city",
}

ERR_PIECE_KINDS = {
    "rune_piece": "Rune Pieces",
    "ember_piece": "Ember Pieces",
}
ERR_PIECE_ITEMS = {
    "rune_piece": ("Rune Piece", "err:goods:800010"),
    "ember_piece": ("Ember Piece", "err:goods:850010"),
}
ERR_PIECE_SOURCE_SHA256 = "b2b920a953a53cb66ef1dfd6837808e1f21270bec30ace74e8d19aa7a03ec7cc"
ERR_PIECE_WORLD_COUNTS = {"rune_piece": 723, "ember_piece": 146}
ERR_PIECE_EXCLUDED_INTERIOR_COUNTS = {"rune_piece": 352, "ember_piece": 128}
_ERR_PIECE_OFFSHORE_MARKER_IDS = (
    "err:ember_piece:m61_46_48_00:AEG099_822_9000:1290",
    "err:ember_piece:m61_50_48_00:AEG099_822_9000:1366",
    "err:ember_piece:m61_51_49_00:AEG099_822_9000:1381",
    "err:ember_piece:m61_53_48_00:AEG099_822_9000:1389",
    "err:ember_piece:m61_53_48_00:AEG099_822_9001:1390",
    "err:rune_piece:m60_37_54_00:AEG099_821_9000:613",
    "err:rune_piece:m60_37_54_00:AEG099_821_9001:614",
    "err:rune_piece:m60_37_54_00:AEG099_821_9003:616",
    "err:rune_piece:m60_37_54_00:AEG099_821_9004:617",
    "err:rune_piece:m60_37_54_00:AEG099_821_9005:618",
    "err:rune_piece:m60_37_54_00:AEG099_821_9006:619",
    "err:rune_piece:m60_37_55_00:AEG099_821_9000:621",
    "err:rune_piece:m60_38_45_00:AEG099_821_9002:629",
    "err:rune_piece:m60_39_41_00:AEG099_821_9000:661",
    "err:rune_piece:m60_39_41_00:AEG099_821_9001:662",
    "err:rune_piece:m60_39_42_00:AEG099_821_9000:663",
    "err:rune_piece:m60_39_44_00:AEG099_821_9001:667",
    "err:rune_piece:m60_39_44_00:AEG099_821_9002:668",
    "err:rune_piece:m60_39_46_00:AEG099_821_9000:669",
    "err:rune_piece:m60_40_40_00:AEG099_821_9000:697",
    "err:rune_piece:m60_42_40_00:AEG099_821_9000:766",
    "err:rune_piece:m60_42_40_00:AEG099_821_9001:767",
    "err:rune_piece:m60_42_40_00:AEG099_821_9002:768",
    "err:rune_piece:m60_45_34_00:AEG099_821_9000:866",
    "err:rune_piece:m60_45_34_00:AEG099_821_9001:867",
    "err:rune_piece:m60_46_36_00:AEG099_821_9000:879",
    "err:rune_piece:m60_46_36_00:AEG099_821_9001:880",
    "err:rune_piece:m60_47_41_00:AEG099_821_9000:906",
    "err:rune_piece:m60_48_41_00:AEG099_821_9000:939",
    "err:rune_piece:m60_49_41_00:AEG099_821_9002:983",
    "err:rune_piece:m60_49_41_00:AEG099_821_9003:984",
    "err:rune_piece:m60_49_41_00:AEG099_821_9004:985",
    "err:rune_piece:m60_49_41_00:AEG099_821_9005:986",
    "err:rune_piece:m60_51_36_00:AEG099_821_9004:1035",
    "err:rune_piece:m60_51_36_00:AEG099_821_9005:1036",
    "err:rune_piece:m60_51_36_00:AEG099_821_9006:1037",
    "err:rune_piece:m60_51_36_00:AEG099_821_9007:1038",
    "err:rune_piece:m60_51_36_00:AEG099_821_9008:1039",
    "err:rune_piece:m60_51_36_00:AEG099_821_9009:1040",
    "err:rune_piece:m60_51_36_00:AEG099_821_9010:1041",
    "err:rune_piece:m60_51_43_00:AEG099_821_9001:1055",
    "err:rune_piece:m60_51_43_00:AEG099_821_9002:1056",
    "err:rune_piece:m60_52_41_00:AEG099_821_9002:1087",
    "err:rune_piece:m60_52_41_00:AEG099_821_9004:1089",
    "err:rune_piece:m60_52_42_00:AEG099_821_9001:1091",
    "err:rune_piece:m60_52_42_00:AEG099_821_9002:1092",
    "err:rune_piece:m60_53_39_00:AEG099_821_9000:1106",
)
ERR_PIECE_EXCLUDED_INVALID_WORLD_MARKERS = {
    marker_id: "World asset projects into deep water or an unreachable offshore void"
    for marker_id in _ERR_PIECE_OFFSHORE_MARKER_IDS
}

# The ERR handoff contains these public weapon rows and their m31_08 interior
# lot family, but interior maps cannot be projected directly onto the overworld
# tile pyramid. Anchor the verified acquisition route to its Seethewater Cave
# entrance instead of silently omitting the weapons or inventing interior map
# coordinates.
ERR_INTERIOR_ENTRANCE_MARKERS = (
    {
        "id": "err:interior:lake-of-rot:stoneshield-claws",
        "layer": "underground", "x": 2018.5, "y": 4829.9,
        "kind": "weapon", "kinds": ["weapon"],
        "label": "Stoneshield Claws",
        "description": "Found on a corpse in the Lake of Rot.",
        "loot": [{
            "id": "err:weapon:32400000", "name": "Stoneshield Claws",
            "category": "weapon", "quantity": 1,
        }],
        "lot_id": 12010450,
        "acquisition_label": "Corpse in the Lake of Rot",
        "acquisition_source_type": "map_pickup",
        "source": "verified_interior_region_anchor",
        "precision": "map_area",
    },
    {
        "id": "err:interior:serpentine-depths:flamelost-war-sword",
        "layer": "lands_between", "x": 2407.1, "y": 2778.2,
        "kind": "weapon", "kinds": ["weapon"],
        "label": "Flamelost War Sword",
        "description": (
            "Inside Serpentine Depths, reached through Seethewater Cave. "
            "Drops from a Flamelost Knight spirit after the Flamelost Knights encounter."
        ),
        "loot": [{
            "id": "err:weapon:2130000", "name": "Flamelost War Sword",
            "category": "weapon", "quantity": 1,
        }],
        "lot_id": 31080700,
        "acquisition_label": "Flamelost Knight spirit · Serpentine Depths",
        "acquisition_source_type": "enemy_drop",
        "source": "verified_interior_entrance_anchor",
    },
    {
        "id": "err:interior:serpentine-depths:flamelost-war-spear",
        "layer": "lands_between", "x": 2407.1, "y": 2778.2,
        "kind": "weapon", "kinds": ["weapon"],
        "label": "Flamelost War Spear",
        "description": (
            "Inside Serpentine Depths, reached through Seethewater Cave. "
            "Drops from a Flamelost Knight spirit after the Flamelost Knights encounter."
        ),
        "loot": [{
            "id": "err:weapon:16190000", "name": "Flamelost War Spear",
            "category": "weapon", "quantity": 1,
        }],
        "lot_id": 31080710,
        "acquisition_label": "Flamelost Knight spirit · Serpentine Depths",
        "acquisition_source_type": "enemy_drop",
        "source": "verified_interior_entrance_anchor",
    },
    {
        "id": "err:interior:serpentine-depths:flamelost-greatblades",
        "layer": "lands_between", "x": 2407.1, "y": 2778.2,
        "kind": "weapon", "kinds": ["weapon"],
        "label": "Flamelost Greatblades",
        "description": (
            "Inside Serpentine Depths, reached through Seethewater Cave. "
            "Drops from a Flamelost Knight spirit after the Flamelost Knights encounter."
        ),
        "loot": [{
            "id": "err:weapon:4090000", "name": "Flamelost Greatblades",
            "category": "weapon", "quantity": 1,
        }],
        "lot_id": 31080720,
        "acquisition_label": "Flamelost Knight spirit · Serpentine Depths",
        "acquisition_source_type": "enemy_drop",
        "source": "verified_interior_entrance_anchor",
    },
)
_SAFE_ASSET_KEY = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_./-]{0,190}$")


def release_root():
    configured = getattr(settings, "ER_ERR_SITE_RELEASE_ROOT", "")
    base = Path(configured) if configured else (
        Path(settings.BASE_DIR) / "app" / "runtime_data" / "er_err_site"
    )
    return (base.resolve() / RELEASE_ID).resolve()


def _name_key(value):
    return " ".join(str(value or "").casefold().replace("’", "'").split())


def _marker_quality(marker):
    """Prefer extracted acquisition evidence over a display-only reference."""
    return (
        bool(marker.get("loot")),
        marker.get("lot_id") is not None,
        marker.get("source") != "reference",
        bool(marker.get("description")),
    )


def _merge_marker_evidence(primary, duplicate):
    merged = dict(primary)
    aliases = dict.fromkeys((
        *primary.get("marker_aliases", ()), duplicate.get("id"),
        *duplicate.get("marker_aliases", ()),
    ))
    aliases.pop(None, None)
    aliases.pop(primary.get("id"), None)
    if aliases:
        merged["marker_aliases"] = list(aliases)
    kinds = []
    for value in (
        *(primary.get("kinds") or []), primary.get("kind"),
        *(duplicate.get("kinds") or []), duplicate.get("kind"),
    ):
        if value and value not in kinds:
            kinds.append(value)
    if kinds:
        merged["kinds"] = kinds
        if not merged.get("kind"):
            merged["kind"] = kinds[0]

    loot = []
    seen_loot = set()
    for item in (*(primary.get("loot") or []), *(duplicate.get("loot") or [])):
        identity = (
            item.get("id"), _name_key(item.get("name")),
            item.get("category"), item.get("quantity"),
        )
        if identity not in seen_loot:
            seen_loot.add(identity)
            loot.append(item)
    merged["loot"] = loot
    if not merged.get("description") and duplicate.get("description"):
        merged["description"] = duplicate["description"]
    return merged


def _deduplicate_map_markers(markers, tolerance=0.25):
    """Collapse rounded reference/extraction overlaps, not distinct locations."""
    grouped = {}
    order = []
    for marker in markers:
        if not isinstance(marker, dict):
            continue
        key = (marker.get("layer"), _name_key(marker.get("label")))
        candidates = grouped.setdefault(key, [])
        match_index = None
        try:
            x, y = float(marker["x"]), float(marker["y"])
        except (KeyError, TypeError, ValueError):
            x = y = None
        if x is not None:
            for index, candidate in enumerate(candidates):
                # Piece assets are individually collectible placements. Two can
                # legitimately share nearly the same X/Z position at different
                # elevations, so their stable marker IDs must remain distinct.
                if (
                    marker.get("source") == "msb_asset_pickup"
                    or candidate.get("source") == "msb_asset_pickup"
                ):
                    continue
                try:
                    distance = math.hypot(
                        x - float(candidate["x"]), y - float(candidate["y"]),
                    )
                except (KeyError, TypeError, ValueError):
                    continue
                if distance <= tolerance:
                    match_index = index
                    break
        if match_index is None:
            candidates.append(marker)
            order.append((key, len(candidates) - 1))
            continue

        existing = candidates[match_index]
        if _marker_quality(marker) > _marker_quality(existing):
            candidates[match_index] = _merge_marker_evidence(marker, existing)
        else:
            candidates[match_index] = _merge_marker_evidence(existing, marker)
    return [grouped[key][index] for key, index in order]


@lru_cache(maxsize=2)
def map_marker_aliases(game):
    markers = map_payload(game).get("markers", [])
    canonical_ids = {row["id"] for row in markers}
    return {
        alias: row["id"] for row in markers
        for alias in row.get("marker_aliases", ())
        if alias not in canonical_ids
    }


def _promote_blessing_markers(value):
    """Give Realm of Shadow blessing pickups dedicated map filters."""
    promoted = set()
    for marker in value.get("markers", []):
        if not isinstance(marker, dict) or marker.get("layer") != "shadow_realm":
            continue
        names = {
            _name_key(marker.get("label")),
            *(_name_key(item.get("name")) for item in marker.get("loot", [])),
        }
        match = next(
            (details for name, details in BLESSING_MARKER_KINDS.items() if name in names),
            None,
        )
        if not match:
            continue
        kind_id, _label = match
        marker["kind"] = kind_id
        marker["kinds"] = [
            kind for kind in marker.get("kinds", [])
            if kind != "item" and kind != kind_id
        ] + [kind_id]
        promoted.add(kind_id)
    existing = {
        str(kind.get("id") or "") for kind in value.get("kinds", [])
        if isinstance(kind, dict)
    }
    labels = dict(BLESSING_MARKER_KINDS.values())
    for kind_id in promoted:
        if kind_id not in existing:
            value.setdefault("kinds", []).append({
                "id": kind_id, "label": labels[kind_id],
                "icon": "", "count": 0,
            })
    return value


def _promote_exact_item_marker_kinds(value):
    stable_id_overrides = (
        _err_map_acquisition_supplement().get("item_kind_overrides", {})
    )
    for marker in value.get("markers", []):
        if not isinstance(marker, dict):
            continue
        names = {
            _name_key(marker.get("label")),
            *(
                _name_key(item.get("name"))
                for item in marker.get("loot", [])
                if isinstance(item, dict)
            ),
        }
        kind_id = next(
            (
                stable_id_overrides.get(str(item.get("id") or ""))
                for item in marker.get("loot", [])
                if isinstance(item, dict)
                and stable_id_overrides.get(str(item.get("id") or ""))
            ),
            None,
        ) or next(
            (
                override for name, override
                in EXACT_ITEM_MARKER_KIND_OVERRIDES.items()
                if name in names
            ),
            None,
        )
        if not kind_id:
            continue
        marker["kind"] = kind_id
        marker["kinds"] = [
            kind for kind in marker.get("kinds", [])
            if kind not in {"item", kind_id}
        ] + [kind_id]
        for item in marker.get("loot", []):
            if (
                isinstance(item, dict)
                and (
                    str(item.get("id") or "") in stable_id_overrides
                    or _name_key(item.get("name"))
                    in EXACT_ITEM_MARKER_KIND_OVERRIDES
                )
            ):
                item["category"] = stable_id_overrides.get(
                    str(item.get("id") or ""), kind_id,
                )
    return value


@lru_cache(maxsize=1)
def _err_map_acquisition_supplement():
    try:
        value = json.loads(
            ERR_MAP_ACQUISITION_SUPPLEMENT.read_text(encoding="utf-8")
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if (
        not isinstance(value, dict)
        or value.get("release") != "ERR 2.3.6.3"
        or not isinstance(value.get("markers"), list)
        or not isinstance(value.get("item_kind_overrides"), dict)
    ):
        return {}
    return value


@lru_cache(maxsize=1)
def _err_armor_acquisition_supplement():
    """Load regulation-linked armor drops with verified world placements."""
    try:
        value = json.loads(
            ERR_ARMOR_ACQUISITION_SUPPLEMENT.read_text(encoding="utf-8")
        )
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if (
        not isinstance(value, dict)
        or value.get("schema") != "questlog.err.armor-acquisition-markers.v1"
        or value.get("release") != "ERR 2.3.7.1"
        or not isinstance(value.get("markers"), list)
    ):
        return {}
    return value


@lru_cache(maxsize=1)
def _err_map_evidence_update():
    """Load the reviewed evidence payload without projecting interior maps."""
    try:
        content = ERR_MAP_EVIDENCE_UPDATE.read_bytes()
        value = json.loads(content.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if (
        hashlib.sha256(content).hexdigest() != ERR_MAP_EVIDENCE_SHA256
        or not isinstance(value, dict)
        or value.get("schema_version") != 1
        or value.get("game") != "elden_ring_reforged"
        or value.get("version") != "2.3.6.3"
        or not isinstance(value.get("boss_anchor_updates"), list)
        or not isinstance(value.get("interior_drop_updates"), list)
    ):
        return {}
    return value


@lru_cache(maxsize=1)
def _err_boss_map_replacement():
    """Load the complete, identity-keyed ERR 2.3.6.3 boss-marker feed."""
    try:
        content = ERR_BOSS_MAP_REPLACEMENT.read_bytes()
        value = json.loads(content.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if (
        hashlib.sha256(content).hexdigest() != ERR_BOSS_MAP_REPLACEMENT_SHA256
        or not isinstance(value, dict)
        or value.get("game") != "err"
        or value.get("version") != "2.3.6.3"
        or value.get("canvas") != 10496
        or not isinstance(value.get("markers"), list)
        or len(value["markers"]) != 252
    ):
        return {}
    ids = set()
    boss_keys = set()
    for marker in value["markers"]:
        if not isinstance(marker, dict):
            return {}
        marker_id = str(marker.get("id") or "")
        boss_key = str(marker.get("boss_key") or "")
        layer = str(marker.get("layer") or "")
        if (
            not marker_id
            or marker_id in ids
            or not boss_key
            or boss_key in boss_keys
            or marker.get("kind") != "boss"
            or marker.get("kinds") != ["boss"]
            or layer not in {"lands_between", "underground", "shadow_realm"}
            or not str(marker.get("url") or "").startswith(
                "/soulslike/database/elden-ring-reforged/?category=bosses&"
            )
        ):
            return {}
        try:
            x = float(marker.get("x"))
            y = float(marker.get("y"))
        except (TypeError, ValueError):
            return {}
        if not all(math.isfinite(v) and 0 <= v <= 10496 for v in (x, y)):
            return {}
        ids.add(marker_id)
        boss_keys.add(boss_key)
    return value


def _err_replacement_boss_markers(existing_markers):
    """Prepare player-facing replacements and repair known layer metadata."""
    feed = _err_boss_map_replacement()
    if not feed:
        return ()
    anchors = {
        str(marker.get("id") or ""): marker
        for marker in existing_markers
        if isinstance(marker, dict) and marker.get("layer") == "underground"
    }
    replacements = []
    for source in feed["markers"]:
        marker = {
            key: source.get(key)
            for key in (
                "id", "boss_key", "name", "label", "location", "region",
                "tier", "kind", "kinds", "layer", "x", "y", "source", "url",
            )
        }
        location = str(marker.get("location") or marker.get("region") or "this area")
        name = str(marker.get("name") or marker.get("label") or "Boss")
        if marker.get("region") == "Underground":
            anchor_id = ERR_UNDERGROUND_BOSS_AREA_ANCHORS.get(location)
            anchor = anchors.get(anchor_id)
            if not anchor:
                return ()
            marker.update({
                "layer": "underground",
                "x": anchor["x"],
                "y": anchor["y"],
                "source": "verified_underground_area_anchor",
            })
        area_level = marker.get("source") in {
            "region_fallback_anchor",
            "shadow_map_fallback_anchor",
            "verified_underground_area_anchor",
        }
        marker.update({
            "description": (
                f"Area marker for this boss encounter in {location}; "
                "the exact arena position is not available."
                if area_level else f"Boss encounter in {location}."
            ),
            "how_to_get": (
                f"Use the linked boss details to find {name} within {location}."
                if area_level else f"Find {name} in {location}."
            ),
            "area_level": area_level,
            "loot": [],
        })
        replacements.append(marker)
    return tuple(replacements)


def _err_world_boss_markers_from_evidence():
    """Project only evidence tied to the verified m60/m61 atlas grids."""
    markers = []
    for row in _err_map_evidence_update().get("boss_anchor_updates", []):
        if not isinstance(row, dict):
            continue
        match = _ERR_WORLD_MAP_ID.fullmatch(str(row.get("map_id") or ""))
        position = row.get("map_local_position")
        if not match or not isinstance(position, list) or len(position) < 3:
            continue
        try:
            local_x = float(position[0])
            local_z = float(position[2])
        except (TypeError, ValueError):
            continue
        if not math.isfinite(local_x) or not math.isfinite(local_z):
            continue
        grid_x = int(match.group("grid_x"))
        grid_z = int(match.group("grid_z"))
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        layer = (
            "lands_between" if match.group("family") == "60"
            else "shadow_realm"
        )
        location = ERR_BOSS_PLAYER_LOCATIONS.get(
            name,
            "The Lands Between" if layer == "lands_between" else "Realm of Shadow",
        )
        slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
        markers.append({
            "id": f"err:boss:evidence:{slug}",
            "layer": layer,
            "x": round((grid_x - 32) * 256 + local_x + 1152, 3),
            "y": round(64 * 256 - (grid_z * 256 + local_z) + 128, 3),
            "kind": "boss",
            "kinds": ["boss"],
            "label": name,
            "description": f"Boss encounter in {location}.",
            "location": location,
            "how_to_get": f"Defeat {name} at this location.",
            "loot": [],
            "source": "verified_exact_msb_character_anchor",
        })
    return markers


def _item_record_patch_markers(game, existing_markers):
    """Anchor verified interior pickups without inventing atlas coordinates."""
    stable_id = (
        "err:goods:2150" if game == "err" else "er:goods:2150"
    )
    patch = item_record_patches().get(stable_id)
    if not patch:
        return ()
    acquisition = patch.get("acquisition") or {}
    anchor = next((
        marker for marker in existing_markers
        if isinstance(marker, dict)
        and marker.get("id") == "reference:r-M00-subterranean-shunning-grounds"
    ), None)
    if not anchor:
        return ()
    return ({
        "id": f"{stable_id}:m35_00_00_00:AEG099_990_9001",
        "layer": anchor.get("layer") or "lands_between",
        "x": anchor.get("x"),
        "y": anchor.get("y"),
        "kind": "item",
        "kinds": ["item"],
        "label": patch["name"],
        "description": (
            "Found in the lower sewers of the Subterranean Shunning-Grounds "
            "beneath Leyndell."
        ),
        "how_to_get": (
            "Explore the lower sewer section and collect Mohg's Shackle "
            "from the ground; it is not inside a chest."
        ),
        "loot": [{
            "id": stable_id,
            "name": patch["name"],
            "category": "item",
            "quantity": acquisition["quantity"],
        }],
        "lot_id": acquisition["item_lot_id"],
        "acquisition_label": "Subterranean Shunning-Grounds lower sewer pickup",
        "acquisition_source_type": "map_pickup",
        "source": "verified_interior_area_anchor",
        "area_level": True,
        "precision": "interior_local_coordinate",
        "source_map_id": acquisition["map_id"],
        "source_local_position": deepcopy(acquisition["local_position"]),
        "treasure_part": acquisition["treasure_part"],
        "acquisition_flag": acquisition["acquisition_flag"],
        "in_chest": acquisition["in_chest"],
    },)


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
    err_piece_markers.cache_clear()
    _err_map_acquisition_supplement.cache_clear()
    _err_armor_acquisition_supplement.cache_clear()
    _err_map_evidence_update.cache_clear()
    _err_boss_map_replacement.cache_clear()
    map_payload.cache_clear()


@lru_cache(maxsize=1)
def err_piece_markers():
    """Load the validated ERR piece-placement supplement, when installed."""
    path = release_root() / "err" / "piece_markers.json"
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return ()
    if (
        not isinstance(value, dict)
        or value.get("schema_version") != 5
        or value.get("game") != "err"
        or value.get("build") != "2.3.5.3"
        or value.get("source_sha256") != ERR_PIECE_SOURCE_SHA256
        or value.get("excluded_interior_markers")
        != ERR_PIECE_EXCLUDED_INTERIOR_COUNTS
        or value.get("excluded_invalid_world_markers")
        != ERR_PIECE_EXCLUDED_INVALID_WORLD_MARKERS
        or not isinstance(value.get("markers"), list)
        or len(value["markers"]) != sum(ERR_PIECE_WORLD_COUNTS.values())
    ):
        return ()
    markers = []
    counts = {"rune_piece": 0, "ember_piece": 0}
    for row in value["markers"]:
        if not isinstance(row, dict) or row.get("kind") not in ERR_PIECE_KINDS:
            return ()
        kind = row["kind"]
        name, stable_id = ERR_PIECE_ITEMS[kind]
        marker_id = str(row.get("id") or "")
        try:
            x, y = float(row["x"]), float(row["y"])
        except (KeyError, TypeError, ValueError):
            return ()
        if (
            row.get("layer") not in {
                "lands_between", "underground", "shadow_realm",
            }
            or not math.isfinite(x) or not math.isfinite(y)
            or not (0 <= x < 10496 and 0 <= y < 10496)
            or not marker_id.startswith(f"err:{kind}:")
            or len(marker_id) > 190
        ):
            return ()
        counts[kind] += 1
        markers.append({
            "id": marker_id,
            "layer": row["layer"],
            "x": x,
            "y": y,
            "kind": kind,
            "kinds": [kind],
            "label": name,
            "description": str(row.get("description") or "")[:300],
            "location": str(row.get("location") or "")[:300],
            "nearest_grace": str(row.get("nearest_grace") or "")[:160],
            "how_to_get": str(row.get("how_to_get") or "")[:500],
            "loot": [{
                "id": stable_id, "name": name,
                "category": "item", "quantity": 1,
            }],
            "source": "msb_asset_pickup",
        })
    if counts != ERR_PIECE_WORLD_COUNTS:
        return ()
    return tuple(markers)


def item_icon_url(game, category, name):
    """Return a same-origin URL only for a staged, allowlisted public icon."""
    game = str(game or "")
    category = str(category or "")
    if game not in SUPPORTED_GAMES or category not in SAFE_CATEGORIES:
        return ""
    if game == "err":
        from .err_23101 import icon_key as current_icon
        if key := current_icon(category, _name_key(name)):
            return f"/api/soulslike/site-media/{game}/{key}/"
        from .err_map_2391 import icon_key
        key = icon_key(category, _name_key(name))
        if key:
            return f"/api/soulslike/site-media/{game}/{key}/"
    lookup_name = name
    if category == "spell":
        lookup_name = SPELL_ICON_ALIASES.get(game, {}).get(
            _name_key(name), name,
        )
    entry = (
        release_manifest().get("icons", {}).get(game, {}).get(category, {})
        .get(_name_key(lookup_name))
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
    if game == "err" and asset_key.startswith(("err-2.3.10.1/", "err-2.3.11.3/")):
        from .err_23101 import public_asset as current_asset
        return current_asset(asset_key)
    if game == "err" and asset_key.startswith("err-2.3.9.1/"):
        from .err_map_2391 import icon_asset
        return icon_asset(asset_key)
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
    if game == "err":
        from .err_23101 import map_payload as current_map
        return current_map()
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
    markers = value.setdefault("markers", [])
    if game == "err":
        # These reference markers have been superseded by verified rewards
        # and exchanges in the current acquisition data.
        obsolete_rewards = {
            ("reference:i1052", "Anvil Hammer"),
            ("reference:i1054", "Ancient Meteoric Ore Greatsword"),
            ("reference:i1384", "Ruins Greatsword"),
            ("reference:i1523", "Barbed Staff-Spear"),
            ("reference:i614", "Crimsonburst Dried Tear"),
        }
        markers[:] = [
            marker for marker in markers
            if (marker.get("id"), marker.get("label")) not in obsolete_rewards
        ]
        existing_ids = {
            str(marker.get("id") or "") for marker in markers
            if isinstance(marker, dict)
        }
        additions = [
            dict(marker) for marker in ERR_INTERIOR_ENTRANCE_MARKERS
            if marker["id"] not in existing_ids
        ]
        markers.extend(additions)
        piece_additions = [dict(marker) for marker in err_piece_markers()]
        markers.extend(piece_additions)
        supplement = _err_map_acquisition_supplement()
        markers.extend(
            {
                **marker,
                "loot": [dict(item) for item in marker.get("loot", [])],
            }
            for marker in supplement.get("markers", [])
            if isinstance(marker, dict)
        )
        markers.extend(_err_world_boss_markers_from_evidence())
        boss_replacements = _err_replacement_boss_markers(markers)
        if boss_replacements:
            markers[:] = [
                marker for marker in markers
                if "boss" not in (marker.get("kinds") or [marker.get("kind")])
            ]
            markers.extend(boss_replacements)
        existing_kinds = {
            str(kind.get("id") or "") for kind in value.get("kinds", [])
            if isinstance(kind, dict)
        }
        for kind_id, label in ERR_PIECE_KINDS.items():
            if kind_id not in existing_kinds:
                value.setdefault("kinds", []).append({
                    "id": kind_id, "label": label, "icon": "",
                    "count": 0,
                })
        if additions:
            weapon_kind = next(
                (kind for kind in value.get("kinds", [])
                 if isinstance(kind, dict) and kind.get("id") == "weapon"),
                None,
            )
            if weapon_kind is not None:
                weapon_kind["count"] = int(weapon_kind.get("count") or 0) + len(additions)
    markers.extend({
        **marker,
        "loot": [dict(item) for item in marker.get("loot", [])],
    } for marker in armor_world_markers(game))
    if armor_world_markers(game) and not any(
        isinstance(kind, dict) and kind.get("id") == "armor"
        for kind in value.get("kinds", [])
    ):
        value.setdefault("kinds", []).append({
            "id": "armor", "label": "Armor", "icon": "", "count": 0,
        })
    markers.extend({
        **marker,
        "loot": [dict(item) for item in marker.get("loot", [])],
    } for marker in talisman_world_markers(game))
    if talisman_world_markers(game) and not any(
        isinstance(kind, dict) and kind.get("id") == "talisman"
        for kind in value.get("kinds", [])
    ):
        value.setdefault("kinds", []).append({
            "id": "talisman", "label": "Talismans", "icon": "", "count": 0,
        })
    # The weapon handoff is the authoritative regulation-backed acquisition
    # layer. Replace legacy weapon pins for covered names so a pickup is not
    # shown twice with conflicting evidence.
    weapon_names = {
        str(item.get("name") or "").casefold()
        for marker in weapon_world_markers(game)
        for item in marker.get("loot", [])
    }
    if weapon_names:
        markers[:] = [
            marker for marker in markers
            if not any(
                str(item.get("category") or "") == "weapon"
                and str(item.get("name") or "").casefold() in weapon_names
                for item in marker.get("loot", []) if isinstance(item, dict)
            )
        ]
        markers.extend({
            **marker,
            "loot": [dict(item) for item in marker.get("loot", [])],
        } for marker in weapon_world_markers(game))
    markers.extend(_item_record_patch_markers(game, markers))
    if game == "err" and weapon_release_versions(game)["acquisition_version"] == "2.3.8.1":
        # The regulation-only handoff explicitly reuses this existing merchant
        # anchor. Its c1000 interior joins are player/dummy parts, not new map
        # geometry. Never project those parts or infer enemy interior pins.
        shield = weapon_record(game, "Scripture Wooden Shield")
        merchant = next((row for row in markers if row.get("id") ==
                         "err:dungeon:81413600"), None)
        shop = next((row for row in (shield or {}).get("acquisitions", ())
                     if row.get("source_type") == "shop" and row.get("shop_row_id") == 100588), None)
        if merchant and shop:
            markers.append({
                "id": "err:weapon:30080000:shop:100588",
                "layer": merchant["layer"], "x": merchant["x"], "y": merchant["y"],
                "kind": "weapon", "kinds": ["weapon"],
                "label": shield["name"],
                "description": f"Purchase from the Coastal Cave entrance Nomadic Merchant for {shop['price']} runes.",
                "loot": [{"id": shield["stable_id"], "name": shield["name"],
                          "category": "weapon", "quantity": shop["quantity"]}],
                "acquisition_source_type": "shop", "acquisition_label": "Coastal Cave entrance Nomadic Merchant",
                "shop_row_id": 100588, "source": "err_2_3_8_1_map_delta",
                "source_marker_id": merchant["id"], "shared_map_anchor": True,
                "confidence": "verified_merchant_anchor", "acquisition_version": "2.3.8.1",
            })
        value["weapon_release_versions"] = weapon_release_versions(game)
    for marker in value.get("markers", []):
        marker_id = str(marker.get("id") or "")
        if marker_id == ROUNDTABLE_HOLD_MAP_ANCHOR["marker_id"]:
            marker.update({
                "layer": ROUNDTABLE_HOLD_MAP_ANCHOR["layer"],
                "x": ROUNDTABLE_HOLD_MAP_ANCHOR["x"],
                "y": ROUNDTABLE_HOLD_MAP_ANCHOR["y"],
                "description": "Roundtable Hold fast-travel destination",
            })
        elif marker_id in ROUNDTABLE_HOLD_RELOCATED_MARKER_IDS:
            marker["x"] = round(
                float(marker.get("x") or 0) + ROUNDTABLE_HOLD_MAP_OFFSET["x"], 2
            )
            marker["y"] = round(
                float(marker.get("y") or 0) + ROUNDTABLE_HOLD_MAP_OFFSET["y"], 2
            )
            marker.update(ROUNDTABLE_HOLD_WEAPON_MARKER_COPY.get(marker_id, {}))
    if game == "err":
        from .err_site_2391 import map_markers
        markers.extend(map_markers())
        from .err_map_2391 import add_atlas_content
        add_atlas_content(value)
        value["atlas_base_regulation_version"] = value.get("regulation_version")
        value["regulation_version"] = value["map_marker_release"]
    _promote_exact_item_marker_kinds(value)
    value["markers"] = _deduplicate_map_markers(value.get("markers", []))
    if game == "err":
        by_id = {marker["id"]: marker for marker in value["markers"]}
        for ident in MATERIAL_PICKUPS:
            corrected = material_pickup_marker(ident)
            marker = by_id.get(corrected["id"])
            if marker and marker.get("lot_id") == corrected["lot_id"]:
                marker.update({key: corrected[key] for key in (
                    "chest", "acquisition_source_type", "acquisition_label", "description", "loot",
                )})

    if game == "elden_ring":
        from .er_base_map import annotate_markers
        annotate_markers(value["markers"])
    _promote_blessing_markers(value)
    kind_counts = {
        kind_id: sum(
            1 for marker in value["markers"]
            if not marker.get("search_only")
            if kind_id in (marker.get("kinds") or [marker.get("kind")])
        )
        for kind_id in (
            str(kind.get("id") or "") for kind in value.get("kinds", [])
            if isinstance(kind, dict) and kind.get("id")
        )
    }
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
            kind["count"] = kind_counts.get(str(kind.get("id") or ""), 0)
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
    if game not in SUPPORTED_GAMES or not needle:
        return []
    if category not in SAFE_CATEGORIES and category not in {"crystal", "spirit"}:
        return []
    labels = {"lands_between": "The Lands Between", "shadow_realm": "Realm of Shadow"}
    rows = []
    seen = set()
    for marker in map_payload(game).get("markers", []):
        loot_match = any(
            loot.get("category") == category and _name_key(loot.get("name")) == needle
            for loot in marker.get("loot", [])
        )
        reference_match = (
            marker.get("source") == "reference"
            and _name_key(marker.get("label")) == needle
            and (
                category not in {"crystal", "spirit"}
                or marker.get("kind") == category
                or (category == "crystal" and marker.get("kind") == "tear")
            )
        )
        crystal_match = (
            category == "crystal" and marker.get("kind") in {"crystal", "tear"}
            and _name_key(marker.get("label")) == needle
        )
        if not loot_match and not reference_match and not crystal_match:
            continue
        identity = (marker.get("layer"), marker.get("lot_id"), marker.get("x"), marker.get("y"))
        if identity in seen:
            continue
        seen.add(identity)
        rows.append({
            "marker_id": marker.get("id"),
            "map_kind": marker.get("kind"),
            "label": marker.get("acquisition_label") or (
                f"{labels.get(marker.get('layer'), 'World')} treasure"
            ),
            "source_type": marker.get("acquisition_source_type") or "map_pickup",
            "source_id": marker.get("lot_id") or marker.get("shop_row_id"),
            "description": marker.get("description") or "",
            "quantity": next((
                loot.get("quantity", 1) for loot in marker.get("loot", [])
                if loot.get("category") == category and _name_key(loot.get("name")) == needle
            ), 1),
            "map_layer": marker.get("layer"), "map_x": marker.get("x"),
            "map_y": marker.get("y"),
        })
    return rows
