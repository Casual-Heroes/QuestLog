"""Base Elden Ring 1.17.3 equipment. Never infer a route from proximity."""

from functools import lru_cache
from heapq import nsmallest
import hashlib
import json
import math
from pathlib import Path
import re

from .er_err_equipment_locations import SITE_OFFSET, projected_coordinate

_REFERENCE = "47703f2271dacc7d69b4e1bec3c3d88237a05d309fd04baa522c6b7b4342a9b2"
_TILES = {"M00": "lands_between", "M10": "shadow_realm"}
_DIRECTIONS = ("east", "southeast", "south", "southwest", "west", "northwest", "north", "northeast")


def _valid(x: float, y: float) -> bool:
    return 0 <= round(x, 2) < 10496 and 0 <= round(y, 2) < 10496


def _parent_point(loc: dict) -> tuple[float, float] | None:
    """Require both the parent transform and the independent child part ID."""
    tile = re.fullmatch(r"m(60|61)_(\d\d)_(\d\d)_(01|02|12)", loc.get("map_id") or "")
    local = loc.get("local_xyz")
    projection = loc.get("site_projection") or {}
    if (not tile or loc.get("site_xy") or not isinstance(local, list) or len(local) != 3
            or not all(type(n) in (int, float) and math.isfinite(n) for n in local)
            or projection.get("formula") != "map_coordinate_calibration.v1"
            or projection.get("tile_set") != {"60": "M00", "61": "M10"}[tile[1]]):
        return None
    scale = 2 ** int(tile[4][-1])
    center = (scale - 1) / 2
    x = int(tile[2]) * scale + center + local[0] / 256
    z = int(tile[3]) * scale + center + local[2] / 256
    child_x, child_z = math.floor(x + 0.5), math.floor(z + 0.5)
    prefix = f"m{tile[1]}_{child_x:02}_{child_z:02}_{tile[4][0]}0-"
    if (child_x // scale != int(tile[2]) or child_z // scale != int(tile[3])
            or not (loc.get("part_name") or "").startswith(prefix)):
        return None
    point = x * 256 - 7040, 16512 - z * 256
    return point if _valid(*point) else None


@lru_cache(maxsize=1)
def _atlas() -> dict:
    raw = Path(__file__).with_name("data").joinpath("er_map_reference_markers_v1.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != _REFERENCE:
        raise ValueError("Base landmark catalog changed")
    result = {}
    for marker in json.loads(raw)["markers"]:
        layer = _TILES.get(marker["master"])
        if layer and marker["cat"] in ("grace", "region") and marker["name"]:
            result.setdefault((layer, marker["cat"]), []).append(marker)
    return result


@lru_cache(maxsize=16384)
def nearby(layer: str, x: float, y: float) -> str:
    """Use the site's 500/600 map-unit limits. These are map bearings only."""
    if not math.isfinite(x) or not math.isfinite(y) or not _valid(x, y):
        return ""

    def closest(kind, radius):
        rows = _atlas().get((layer, kind), ())
        ranked = nsmallest(2, ((math.hypot(x - m["px"], y - m["py"]), m["id"], m) for m in rows))
        if not ranked or ranked[0][0] > radius:
            return None
        if len(ranked) > 1 and ranked[1][0] == ranked[0][0]:
            return None
        return ranked[0][2]

    grace = closest("grace", 500)
    if not grace:
        region = closest("region", 600)
        return f"Near {region['name']}" if region else ""
    dx, dy = x - grace["px"], y - grace["py"]
    octant = math.floor(math.atan2(dy, dx) * 4 / math.pi + 0.5) % 8
    bearing = "near" if math.hypot(dx, dy) <= 1 else _DIRECTIONS[octant] + " of"
    # Qualify the landmark, not the pickup. A grace can lie across a region boundary.
    area = f" ({grace['desc']})" if grace.get("desc") else ""
    return f"{bearing.capitalize()} {grace['name']} Site of Grace{area}"


def prepare_equipment(records: list[dict]) -> None:
    """Change only the in-memory view of the checksum-verified base release."""
    for record in records:
        for loc in record.get("exact_locations") or ():
            xy = projected_coordinate(loc)
            if loc.get("hide_acquisition_pin") or loc.get("location_type") == "remembrance_shop":
                continue
            if not xy and (loc.get("site_projection") or loc.get("site_xy")):
                loc.pop("site_projection", None)
                loc.pop("site_xy", None)
                loc["hide_acquisition_pin"] = True
                continue
            if not xy or xy["layer"] not in _TILES.values():
                continue
            if not _valid(xy["x"], xy["y"]):
                point = _parent_point(loc)
                if not point:
                    loc.pop("site_projection", None)
                    loc.pop("site_xy", None)
                    loc["hide_acquisition_pin"] = True
                    continue
                loc["site_projection"].update(x_l0=point[0] - SITE_OFFSET["x"],
                                              y_l0=point[1] - SITE_OFFSET["y"])
                xy = projected_coordinate(loc)
            if loc.get("location_name") or not (loc.get("map_id") or "").startswith(("m60_", "m61_")):
                continue
            label = nearby(**xy)
            if label:
                loc["location_name"] = label
            # Base lot and chest evidence, corroborated by eldenring.wiki.gg/wiki/Greatsword.
            if (record.get("stable_id") == "er:weapon:4000000" and loc.get("lot_id") == 1047400920
                    and loc.get("part_name") == "m60_47_40_00-AEG100_101_1001"
                    and loc.get("location_type") == "treasure" and xy["layer"] == "lands_between"
                    and math.hypot(xy["x"] - 5025.7, xy["y"] - 6233.7) < 0.25
                    and any(p.get("in_chest") is True and p.get("part_name") == loc["part_name"]
                            and p.get("map_id") == loc.get("map_id")
                            for a in record.get("acquisitions", ()) if a.get("lot_id") == loc["lot_id"]
                            for p in a.get("placements", ()))):
                loc["location_name"] = "Caelid · Northwest of Caelem Ruins Site of Grace"
                loc["how_to_get"] = "Open the chest in the wagon northwest of the Caelem Ruins Site of Grace in Caelid."


def marker_label(marker: dict) -> str:
    if marker.get("kind") not in ("weapon", "armor", "talisman"):
        return ""
    layer, x, y = marker.get("layer"), marker.get("x"), marker.get("y")
    if layer not in _TILES.values() or x is None or y is None:
        return ""
    hint = nearby(layer, x, y)
    if not hint:
        return ""
    if marker.get("id") == "elden_ring:weapon:4000000:exact:1047400920:0" and "wagon" in marker.get("description", ""):
        return "Caelid · Wagon chest northwest of Caelem Ruins Site of Grace"
    action = marker.get("acquisition_label") or "Map pickup"
    return f"{action} · {hint}"


def annotate_markers(markers: list[dict]) -> None:
    for marker in markers:
        if marker.get("source") != "reference" and not str(marker.get("source")).endswith("_exact_location_handoff"):
            continue
        label = marker_label(marker)
        if label:
            marker["acquisition_label"] = label
