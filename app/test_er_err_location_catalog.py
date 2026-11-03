import inspect
from pathlib import Path
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.views_er_err_catalog import (
    _name_index,
    _raw_catalog_rows,
    _route_index,
    catalog_rows,
    er_err_catalog_detail,
)
from app.questlog_web.views_pages import _present_er_map_marker


class ErErrLocationCatalogTests(SimpleTestCase):
    def setUp(self):
        for cached in (catalog_rows, _raw_catalog_rows, _route_index, _name_index):
            cached.cache_clear()

    def test_each_game_has_its_own_complete_interior_catalog(self):
        er = catalog_rows("elden_ring", "locations")
        err = catalog_rows("err", "locations")

        self.assertEqual(len(er), 49)
        self.assertEqual(len(err), 49)
        self.assertTrue(all(row["route_key"].startswith("location-") for row in er + err))
        self.assertTrue(all(row["locations"] for row in er + err))

    def test_stormfoot_connects_boss_enemies_items_and_map(self):
        stormfoot = next(
            row for row in catalog_rows("elden_ring", "locations")
            if row["name"] == "Stormfoot Catacombs"
        )

        self.assertIn("Erdtree Burial Watchdog", {row["name"] for row in stormfoot["bosses"]})
        self.assertIn("Imp", {row["name"] for row in stormfoot["enemies"]})
        self.assertIn('Prattling Pate "Hello"', {row["name"] for row in stormfoot["items"]})
        self.assertEqual(stormfoot["locations"][0]["world"], "Limgrave")

    def test_reforged_enemy_placements_do_not_replace_elden_ring(self):
        def stormfoot(game):
            return next(row for row in catalog_rows(game, "locations") if row["name"] == "Stormfoot Catacombs")

        er_imp = next(row for row in stormfoot("elden_ring")["enemies"] if row["name"] == "Imp")
        err_imp = next(row for row in stormfoot("err")["enemies"] if row["name"] == "Imp")
        self.assertEqual(er_imp["placement_count"], 16)
        self.assertEqual(err_imp["placement_count"], 17)

    def test_mohgs_shackle_is_one_non_chest_interior_pickup(self):
        for game in ("elden_ring", "err"):
            with self.subTest(game=game):
                location = next(
                    row for row in catalog_rows(game, "locations")
                    if row["name"] == "Subterranean Shunning-Grounds"
                )
                shackle = next(
                    row for row in location["items"]
                    if row["name"] == "Mohg's Shackle"
                )
                self.assertEqual(shackle["placement_count"], 1)
                self.assertEqual(shackle["quantity"], 1)
                self.assertFalse(shackle["in_chest"])

    def test_location_detail_prepares_safe_links(self):
        location = next(
            row for row in catalog_rows("err", "locations")
            if row["name"] == "Stormfoot Catacombs"
        )
        request = RequestFactory().get("/")
        request.web_user = None
        with patch("app.questlog_web.views_er_err_catalog.render") as render_view:
            inspect.unwrap(er_err_catalog_detail)(
                request, "elden-ring-reforged", "locations", location["route_key"]
            )
        item = render_view.call_args.args[2]["item"]

        self.assertTrue(item["map_locations"][0]["map_url"])
        self.assertTrue(all("game=err" in boss["url"] for boss in item["bosses"]))
        self.assertTrue(all("/weapons/" not in row["url"] for row in item["items"] if row["item_type"] == "weapon"))

    def test_exact_map_location_and_guidance_open_location_surfaces(self):
        exact = _present_er_map_marker("elden_ring", {
            "kind": "grace", "label": "Stormfoot Catacombs", "loot": [],
        })
        guidance = _present_er_map_marker("err", {
            "kind": "dungeon", "label": "Catacomb Guidance: Caelid", "loot": [],
        })

        self.assertIn("/elden-ring/locations/location-m30_02_00_00", exact["url"])
        self.assertEqual(
            guidance["url"],
            "/soulslike/database/elden-ring-reforged/?category=locations",
        )

    def test_database_and_detail_template_expose_location_sections(self):
        release = Path("app/questlog_web/soulslike_database_release.py").read_text(encoding="utf-8")
        detail = Path("app/questlog_web/templates/questlog_web/er_err_catalog_detail.html").read_text(encoding="utf-8")

        self.assertIn("('locations', 'Locations & Dungeons')", release)
        self.assertIn("Bosses in {{ item.name }}", detail)
        self.assertIn("Enemies placed in this interior", detail)
        self.assertIn("Fixed pickups and chests", detail)
