"""Versioned ERR spell routes shared by the spell catalog and detail pages."""

from copy import deepcopy
from functools import lru_cache
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlencode

_SOURCE = Path(__file__).parent / "data/err_spell_acquisitions_2_3_9_1.json"
_SHA256 = "bff2789d8ff9d59097ba5687b96bd84ce883c94d37b2e7abf429b823c2d77b48"


@lru_cache(maxsize=1)
def _source():
    data = _SOURCE.read_bytes()
    if sha256(data).hexdigest() != _SHA256:
        raise RuntimeError("ERR spell acquisition checksum mismatch")
    document = json.loads(data)
    if document["version"] != "2.3.9.1":
        raise RuntimeError("ERR spell acquisition release mismatch")
    stale_marker = "err:spell:6340:lot:2044410010"
    document["markers"] = [row for row in document["markers"]
                           if (row["id"], row["label"]) != (stale_marker, "Protection of the Erdtree")]
    methods = document["methods"]["Protection of the Erdtree"]
    document["methods"]["Protection of the Erdtree"] = [row for row in methods
                                                       if row.get("marker") != stale_marker]
    return document


def spell_markers():
    return deepcopy(_source()["markers"])


@lru_cache(maxsize=1)
def _map_markers():
    from app.questlog_web.er_err_site_release import map_payload

    return {marker["id"]: marker for marker in map_payload("err")["markers"]}


def spell_acquisition(name):
    from app.questlog_web.er_err_site_release import map_marker_aliases

    routes = []
    for method in _source()["methods"].get(name, ()):
        label = method["label"]
        route = {
            "source_label": label, "label": method.get("destination") or label,
            "description": method["description"],
            "price": method.get("price"), "currency": method.get("currency"),
            "placements": [],
        }
        if marker_id := method.get("marker"):
            marker = _map_markers().get(map_marker_aliases("err").get(marker_id, marker_id))
            if marker:
                target = (
                    f"Open {route['label']} region map"
                    if marker["kind"] == "region" and marker["label"] != "Roundtable Hold"
                    else f"Show {route['label']} on map"
                )
                params = urlencode({
                    "layer": marker["layer"], "x": marker["x"], "y": marker["y"],
                    "zoom": 6, "focus": 1, "kinds": marker["kind"], "marker": marker["id"],
                    "q": marker["label"],
                })
                route["placements"].append({
                    "label": target,
                    "url": "/soulslike/database/elden-ring-reforged/map/?" + params,
                })
        routes.append(route)
    return {
        "acquisition_routes": routes,
        "map_url": next((p["url"] for route in routes for p in route["placements"]), ""),
    }
