"""Run against the website and the extracted, separately pinned lookup release."""
from copy import deepcopy
import gzip
import json
from pathlib import Path
from unittest import TestCase
from urllib.parse import parse_qs, urlsplit

from app.corvus_gateway import catalog_lookup as lookup
from app.questlog_web import er_base_map as base
from app.questlog_web.er_err_equipment_locations import projected_coordinate
from app.questlog_web.er_err_site_release import map_payload, map_marker_aliases
from app.questlog_web.er_err_weapon_release import weapon_record
from app.questlog_web.views_er_err_catalog import _weapon_acquisition_rows, _equipment_location_summary

GAME = "elden_ring"
KEY = "er:weapon:4000000"


class BaseMapTests(TestCase):
    def test_website_and_api_agree(self):
        sword = weapon_record(GAME, "Greatsword")
        self.assertIn("Caelid", _equipment_location_summary(GAME, sword))
        rows = _weapon_acquisition_rows(GAME, sword)
        self.assertIn("wagon", rows[0]["description"])
        self.assertIn("Caelem Ruins", rows[0]["placements"][0]["label"])
        rec = lookup.public_record(GAME, "weapons", KEY)
        evidence = rec["location_evidence"]
        self.assertEqual(len(evidence["acquisitions"]), 1)
        pin, = evidence["acquisitions"]
        self.assertEqual((pin["map_x"], pin["map_y"]), (5025.68, 6233.75))
        self.assertEqual(map_marker_aliases(GAME)["reference:i1074"], pin["marker_id"])
        self.assertEqual(pin["source_id"], 1047400920)
        for term in ("caelid", "northwest", "wagon", "chest", "caelem ruins"):
            self.assertIn(term, evidence["acquisition_summary"].lower())
        self.assertEqual(evidence["locations"], rec["data"]["exact_locations"])
        for row in (lookup.raw_record(GAME, "weapons", KEY),
                    lookup.analysis_record(GAME, "weapons", 4000000)):
            self.assertEqual(row["exact_locations"], evidence["locations"])
        self.assertEqual(lookup.public_record("err", "weapons", "err:weapon:4000000")
                         ["location_evidence"]["acquisition_summary"], "Found in Caelid · Caelem Ruins")

    def test_all_equipment_and_urls(self):
        markers = {m["id"]: m for m in map_payload(GAME)["markers"]}
        aliases = map_marker_aliases(GAME)
        counts = {}
        for entry in lookup._index(GAME)["records"]:
            category = entry["category"]
            if category not in ("weapons", "armor", "talismans"):
                continue
            counts[category] = counts.get(category, 0) + 1
            row = lookup.raw_record(GAME, category, entry["key"])
            for loc in row["exact_locations"]:
                xy = projected_coordinate(loc)
                if xy:
                    self.assertTrue(base._valid(xy["x"], xy["y"]), entry["key"])
            public = lookup.public_record(GAME, category, entry["key"])
            evidence = public["location_evidence"]
            for pin in evidence["acquisitions"]:
                if pin.get("map_x") is not None:
                    self.assertTrue(base._valid(pin["map_x"], pin["map_y"]))
                    self.assertIn(pin["marker_id"], markers)
            q = parse_qs(urlsplit(evidence["map_url"]).query)
            if q.get("marker"):
                ident = q["marker"][0]
                self.assertIn(aliases.get(ident, ident), markers, entry["key"])
            if q.get("x"):
                self.assertTrue(base._valid(float(q["x"][0]), float(q["y"][0])))
        self.assertEqual(counts, {"weapons": 548, "armor": 587, "talismans": 154})

    def test_all_parent_tile_variants(self):
        counts = {}
        for name in ("weapon", "armor", "talisman"):
            path = Path(base.__file__).parent / "data" / f"er_{name}_site_v1_17_3.json.gz"
            records = json.loads(gzip.decompress(path.read_bytes()))["records"]
            for row in records:
                for loc in row["exact_locations"]:
                    xy = projected_coordinate(loc)
                    if not xy or base._valid(xy["x"], xy["y"]):
                        continue
                    original = deepcopy(loc)
                    base.prepare_equipment([{"exact_locations": [loc]}])
                    result = projected_coordinate(loc)
                    self.assertIsNotNone(result, original["map_id"])
                    self.assertEqual(xy["layer"], result["layer"])
                    self.assertTrue(base._valid(result["x"], result["y"]))
                    self.assertEqual(original["local_xyz"], loc["local_xyz"])
                    kind = loc["map_id"][-2:]
                    counts[kind] = counts.get(kind, 0) + 1
                    if row["name"] == "Greataxe":
                        self.assertAlmostEqual(result["x"], 4197.5, delta=.1)
                        self.assertAlmostEqual(result["y"], 7277.5, delta=.1)
        self.assertEqual(counts, {"01": 15, "02": 265, "12": 48})

    def test_invalid_evidence_and_layer_isolation(self):
        original = weapon_record(GAME, "Greatsword")["exact_locations"][0]
        for change in ({"part_name": "m60_12_11_00-other"}, {"map_id": "m61_11_10_02"},
                       {"local_xyz": []}, {"local_xyz": [0, 0, float("nan")]}):
            loc = deepcopy(original)
            loc.update(change)
            loc["site_projection"]["x_l0"] = -4958
            base.prepare_equipment([{"exact_locations": [loc]}])
            self.assertIsNone(projected_coordinate(loc))
        self.assertNotIn("Caelem", base.nearby("shadow_realm", 5025.7, 6233.7))
        self.assertEqual(base.nearby("unknown", 5025.7, 6233.7), "")
        self.assertEqual(base.nearby("lands_between", -1, 6000), "")
