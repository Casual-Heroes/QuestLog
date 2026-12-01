"""Player-facing exact-location helpers for ER/ERR equipment releases."""

from __future__ import annotations

import math


SITE_OFFSET = {"x": 1152.0, "y": 128.0}
LOCATION_LABELS = {
    "reviewed_event": "Event or quest reward",
    "treasure": "Treasure pickup",
    "enemy_drop": "Enemy drop",
    "merchant": "Merchant",
    "talk_reward": "NPC reward",
    "event_reward": "Encounter reward",
    "npc_map_lot": "NPC or invasion reward",
    "existing_site_reference": "Verified location",
    "remembrance_shop": "Remembrance exchange",
}


def is_player_dummy_merchant(location):
    """Reject merchant joins that resolve to the player's c1000 map parts.

    The regulation handoff can associate a shop range opened by talk 1300 with
    every c1000 player/spawn part in the game.  Those parts are technical map
    anchors, not merchants, and their mostly-zero local coordinates otherwise
    turn one Roundtable Hold shop row into hundreds of world-map pins.
    """
    if str(location.get("location_type") or "") != "merchant":
        return False
    part_name = str(location.get("part_name") or "").casefold()
    model = str(location.get("model") or "").casefold()
    part_type = str(location.get("part_type") or "").casefold()
    return (
        model == "c1000"
        or part_name == "c1000"
        or part_name.startswith("c1000_")
        or part_type in {"player", "spawnpoint"}
    )


def projected_coordinate(location):
    if location.get("hide_acquisition_pin"):
        return None
    # Remembrance shop rows identify the Finger Reader Enia exchange inside
    # Roundtable Hold. Their packed m60_* coordinates are not Lands Between
    # world positions and must never become map pins.
    if location.get("location_type") == "remembrance_shop":
        return None
    site_xy = location.get("site_xy")
    if isinstance(site_xy, list) and len(site_xy) >= 2:
        try:
            x, y = float(site_xy[0]), float(site_xy[1])
        except (TypeError, ValueError):
            return None
        layer = str(location.get("layer") or "lands_between")
    else:
        projection = location.get("site_projection") or {}
        try:
            x = float(projection["x_l0"]) + SITE_OFFSET["x"]
            y = float(projection["y_l0"]) + SITE_OFFSET["y"]
        except (KeyError, TypeError, ValueError):
            return None
        layer = {
            "M00": "lands_between", "M01": "underground",
            "M10": "shadow_realm",
        }.get(str(projection.get("tile_set") or ""), "lands_between")
    if not math.isfinite(x) or not math.isfinite(y):
        return None
    return {"layer": layer, "x": round(x, 2), "y": round(y, 2)}


def _event_anchor_score(location):
    score = 0
    score += {
        "Enemy": 100, "DummyEnemy": 80, "Asset": 40,
        "Player": 10, "SpawnPoint": 0,
    }.get(
        str(location.get("part_type") or ""), 5,
    )
    # Event evidence often includes the player character, the defeated enemy,
    # and a warp/spawn anchor. Prefer the enemy that actually identifies the
    # encounter; entity-id equality with a lot is not an acquisition signal.
    if str(location.get("model") or "") == "c1000":
        score -= 50
    if location.get("part_name"):
        score += 1
    return score


def player_exact_locations(record):
    """Return distinct acquisition locations, collapsing technical event anchors."""
    result, event_groups, seen = [], {}, set()
    for location in record.get("exact_locations") or []:
        if is_player_dummy_merchant(location):
            continue
        if location.get("location_type") == "event_reward":
            key = (
                location.get("map_id"), location.get("event_id"),
                location.get("lot_id"),
            )
            previous = event_groups.get(key)
            if previous is None or _event_anchor_score(location) > _event_anchor_score(previous):
                event_groups[key] = location
            continue
        coordinate = projected_coordinate(location) or {}
        identity = (
            location.get("location_type"), coordinate.get("layer"),
            coordinate.get("x"), coordinate.get("y"), location.get("map_id"),
            tuple(location.get("local_xyz") or []), location.get("lot_id"),
            location.get("shop_row_id"),
        )
        if identity not in seen:
            seen.add(identity)
            result.append(location)
    for location in event_groups.values():
        coordinate = projected_coordinate(location) or {}
        identity = (
            "event_reward", coordinate.get("layer"), coordinate.get("x"), coordinate.get("y"),
            location.get("lot_id"), location.get("event_id"),
        )
        if identity not in seen:
            seen.add(identity)
            result.append(location)
    return tuple(result)


def player_map_locations(record):
    result, seen = [], set()
    for location in player_exact_locations(record):
        coordinate = projected_coordinate(location)
        if not coordinate:
            continue
        identity = (
            location.get("location_type"), coordinate["layer"],
            coordinate["x"], coordinate["y"], location.get("lot_id"),
            location.get("shop_row_id"),
        )
        if identity in seen:
            continue
        seen.add(identity)
        result.append(location)
    return tuple(result)


def equipment_world_markers(records, game, category):
    markers = []
    for record in records:
        for index, location in enumerate(player_map_locations(record)):
            coordinate = projected_coordinate(location)
            source_type = str(location.get("location_type") or "exact_location")
            label = location.get("interior_acquisition_label") or LOCATION_LABELS.get(
                source_type, "Verified acquisition",
            )
            if source_type == "treasure" and location.get("lot_weight", 0) < location.get("lot_total", 0):
                label = "Chance from a fixed pickup"
            source_id = (
                location.get("lot_id") or location.get("shop_row_id")
                or location.get("event_id") or location.get("source_marker_id") or 0
            )
            markers.append({
                "id": location.get("marker_id") or f"{game}:{category}:{record['id']}:exact:{source_id}:{index}",
                **coordinate, "kind": category, "kinds": [category],
                "label": record["name"],
                "description": location.get("how_to_get") or (
                    f"{label} inside {location['location_name']}."
                    if location.get("interior_acquisition_label") and location.get("location_name")
                    else f"{label} for {record['name']}."
                ),
                "loot": [{
                    "id": record["stable_id"], "name": record["name"],
                    "category": category, "quantity": 1,
                }],
                "lot_id": location.get("lot_id"),
                "acquisition_label": label,
                "acquisition_source_type": source_type,
                "source": f"{category}_exact_location_handoff",
                "source_map_id": location.get("map_id"),
                "source_local_position": list(location.get("local_xyz") or []),
                "confidence": location.get("confidence") or "exact",
            })
    return tuple(markers)
