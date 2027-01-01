import json
from urllib.parse import parse_qs, urlsplit

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.er_err_talisman_release import (
    SOURCE_ARCHIVE_SHA256, talisman_release, talisman_world_markers,
)
from app.questlog_web.views_er_err_catalog import (
    _talisman_acquisition_rows, catalog_rows,
)
from app.questlog_web.views_pages import api_er_err_map, api_sl_talismans


class ErErrTalismanCatalogTests(SimpleTestCase):
    def test_checksum_pinned_releases_cover_every_handoff_record(self):
        self.assertEqual(talisman_release("elden_ring")["source_archive_sha256"], SOURCE_ARCHIVE_SHA256)
        self.assertEqual(len(talisman_release("elden_ring")["records"]), 154)
        self.assertEqual(len(talisman_release("err")["records"]), 168)

    def test_catalog_has_unique_pages_and_regulation_effects(self):
        rows = catalog_rows("err", "talismans")
        self.assertEqual(len(rows), 168)
        self.assertEqual(len({row["route_key"] for row in rows}), 168)
        godfrey = next(row for row in rows if row["name"] == "Godfrey Icon")
        self.assertIn("charged-spell power", godfrey["effect"])
        self.assertTrue(godfrey["regulation_verified"])
        self.assertEqual(
            godfrey["acquisition_summary"],
            "Altus Plateau - Golden Lineage Evergaol",
        )

    def test_godfrey_icon_uses_verified_encounter_coordinate(self):
        for game in ("elden_ring", "err"):
            markers = [
                row for row in talisman_world_markers(game)
                if row["label"] == "Godfrey Icon"
            ]
            self.assertEqual(len(markers), 1)
            self.assertEqual(markers[0]["source_map_id"], "m60_39_50_00")
            # Prefer the defeated enemy anchor, not the player or warp anchor
            # emitted by the same event.
            self.assertEqual(markers[0]["source_local_position"], [-45.619, 709.59, -86.067])
            self.assertEqual(markers[0]["acquisition_source_type"], "event_reward")

    def test_godfrey_icon_names_the_boss_and_hides_utility_shop_noise(self):
        godfrey = next(
            row for row in catalog_rows("err", "talismans")
            if row["name"] == "Godfrey Icon"
        )
        evidence = _talisman_acquisition_rows("err", godfrey)

        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]["source_label"], "Encounter reward")
        self.assertEqual(evidence[0]["label"], "Defeat Godefroy the Grafted")
        self.assertIn("Golden Lineage Evergaol", evidence[0]["description"])
        self.assertNotIn("global/utility", json.dumps(evidence))
        self.assertIn("kinds=talisman", evidence[0]["placements"][0]["map_url"])

    def test_interior_pickups_remain_named_evidence_not_fake_world_pins(self):
        rows = catalog_rows("err", "talismans")
        crimson = next(row for row in rows if row["name"] == "Crimson Amber Medallion +1")
        evidence = _talisman_acquisition_rows("err", crimson)
        self.assertTrue(any(
            placement["map_id"] == "m16_00_00_00"
            for row in evidence for placement in row.get("placements", [])
        ))
        self.assertFalse(any(
            marker["label"] == crimson["name"]
            and marker["source_map_id"] == "m16_00_00_00"
            for marker in talisman_world_markers("err")
        ))

    def test_arrow_reach_links_to_the_merged_pin_and_old_links_still_work(self):
        talisman = next(
            row for row in catalog_rows("err", "talismans")
            if row["regulation_id"] == 2100
        )
        placement = _talisman_acquisition_rows("err", talisman)[0]["placements"][0]
        params = {
            key: values[0]
            for key, values in parse_qs(urlsplit(placement["map_url"]).query).items()
        }
        canonical = "err:treasure:2708"
        self.assertEqual(params["marker"], canonical)

        for marker_id in (canonical, "err:talisman:2100:exact:1042371300:0"):
            with self.subTest(marker_id=marker_id):
                response = api_er_err_map(RequestFactory().get(
                    "/api/soulslike/site-map/err/", {**params, "marker": marker_id},
                ), "err")
                self.assertEqual(response.status_code, 200)
                markers = json.loads(response.content)["markers"]
                self.assertEqual([row["id"] for row in markers], [canonical])
                self.assertIn(
                    "err:talisman:2100:exact:1042371300:0", markers[0]["marker_aliases"],
                )

    def test_talisman_api_uses_complete_release_and_detail_links(self):
        response = api_sl_talismans(RequestFactory().get(
            "/api/soulslike/talismans/", {"game": "err", "q": "Godfrey Icon"},
        ))
        payload = json.loads(response.content)
        self.assertEqual(payload["source_archive_sha256"],
                         "2e4111925afbd5fc920e45f74d1110909080148d922c18ba9070b953b0c75eed")
        self.assertEqual(len(payload["talismans"]), 1)
        row = payload["talismans"][0]
        self.assertIn("/talismans/talisman-3090-godfrey-icon/", row["detail_url"])
        self.assertTrue(row["location_verified"])
        self.assertIn("map", row["map_url"])
