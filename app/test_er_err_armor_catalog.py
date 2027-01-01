import json

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.er_err_armor_release import armor_release, armor_world_markers
from app.questlog_web.er_err_site_release import map_item_acquisitions
from app.questlog_web.views_pages import api_sl_armor
from app.questlog_web.views_er_err_catalog import (
    _prepared_map_locations,
    catalog_rows,
    catalog_url_for_name,
)


class ErErrArmorCatalogTests(SimpleTestCase):
    def test_every_err_armor_has_a_detail_route(self):
        rows = catalog_rows("err", "armor")

        self.assertEqual(len(rows), 771)
        self.assertTrue(all(row.get("route_key") for row in rows))
        self.assertTrue(all(row.get("regulation_verified") for row in rows))
        self.assertTrue(all(catalog_url_for_name("err", "armor", row["name"]) for row in rows))
        er_rows = catalog_rows("elden_ring", "armor")
        self.assertEqual(len(er_rows), 587)
        self.assertTrue(all(
            catalog_url_for_name("elden_ring", "armor", row["name"])
            for row in er_rows
        ))

    def test_battlemage_drop_uses_regulation_linked_map_evidence(self):
        acquisitions = map_item_acquisitions("err", "armor", "Battlemage Robe")

        self.assertEqual(len(acquisitions), 4)
        self.assertTrue(all(row["source_type"] == "enemy_drop" for row in acquisitions))
        self.assertIn(370400251, {row["source_id"] for row in acquisitions})
        self.assertTrue(any(row["map_x"] == 3243.05 for row in acquisitions))

        robe = next(
            row for row in catalog_rows("err", "armor")
            if row["name"] == "Battlemage Robe"
        )
        map_rows = _prepared_map_locations("err", "armor", robe)
        self.assertEqual(len(map_rows), 4)
        self.assertIn("kinds=armor", map_rows[0]["map_url"])

    def test_handoff_release_is_complete_and_retains_lore(self):
        self.assertEqual(len(armor_release("elden_ring")["records"]), 587)
        self.assertEqual(len(armor_release("err")["records"]), 771)
        robe = next(
            row for row in catalog_rows("err", "armor")
            if row["name"] == "Battlemage Robe"
        )
        self.assertIn("Raya Lucaria Academy", robe["caption"])
        self.assertEqual(robe["acquisition_summary"], "11 exact locations")

    def test_only_world_space_placements_become_map_markers(self):
        self.assertEqual(len(armor_world_markers("elden_ring")), 6627)
        self.assertEqual(len(armor_world_markers("err")), 8158)
        self.assertTrue(all(row["kind"] == "armor" for row in armor_world_markers("err")))

    def test_player_dummy_shop_fanout_is_not_a_world_location(self):
        self.assertFalse(any(
            row.get("source_map_id") and row.get("source_local_position") == [0.0, 0.0, 0.0]
            and row.get("acquisition_source_type") == "merchant"
            and row["label"] in {
                "Knight Helm", "Knight Armor", "Knight Gauntlets", "Knight Greaves",
            }
            for row in armor_world_markers("err")
        ))

    def test_armor_api_uses_handoff_without_legacy_database(self):
        response = api_sl_armor(RequestFactory().get(
            "/api/soulslike/armor/", {"game": "err", "q": "Battlemage Robe"},
        ))
        payload = json.loads(response.content)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(payload["regulation_version"], "2.3.11.3")
        self.assertEqual(payload["armor"][0]["name"], "Battlemage Robe")
        self.assertIn("armor-1000100-battlemage-robe", payload["armor"][0]["detail_url"])

    def test_haima_crown_uses_its_own_exact_drop_marker(self):
        rows = map_item_acquisitions("err", "armor", "Haima Glintstone Crown")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["source_id"], 370400703)

    def test_zero_lot_sentinel_does_not_create_bare_head_markers(self):
        head = next(
            row for row in armor_release("elden_ring")["records"]
            if row["name"] == "Head"
        )
        self.assertEqual(head["exact_locations"], [])
        self.assertEqual(
            head["location_coverage"]["excluded_invalid_zero_lot_locations"],
            932,
        )
        self.assertFalse(any(
            row["label"] == "Head" for row in armor_world_markers("elden_ring")
        ))
