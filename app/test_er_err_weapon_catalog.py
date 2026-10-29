import json
import inspect
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.er_err_site_release import map_item_acquisitions
from app.questlog_web.er_err_weapon_release import (
    SOURCE_ARCHIVE_SHA256, weapon_release, weapon_world_markers,
)
from app.questlog_web.views_er_err_catalog import (
    _weapon_acquisition_rows, api_er_err_reference_catalog, catalog_rows,
    er_err_catalog_detail, weapon_player_profile,
)
from app.questlog_web.soulslike_database_release import soulslike_weapon_detail


class ErErrWeaponCatalogTests(SimpleTestCase):
    def test_checksum_pinned_release_covers_armaments_and_ammunition(self):
        er = weapon_release("elden_ring")
        err = weapon_release("err")
        self.assertEqual(er["source_archive_sha256"], SOURCE_ARCHIVE_SHA256)
        self.assertEqual(len(er["records"]), 548)
        self.assertEqual(len(err["records"]), 602)
        self.assertEqual(er["release_summary"]["armaments"], 480)
        self.assertEqual(er["release_summary"]["ammunition"], 68)
        self.assertEqual(err["release_summary"]["armaments"], 543)
        self.assertEqual(err["release_summary"]["ammunition"], 59)

    def test_every_record_has_a_unique_detail_page(self):
        for game, expected in (("elden_ring", 548), ("err", 602)):
            rows = catalog_rows(game, "weapons")
            self.assertEqual(len(rows), expected)
            self.assertEqual(len({row["route_key"] for row in rows}), expected)
            self.assertTrue(all(row["regulation_verified"] for row in rows))
            arrow = next(row for row in rows if row["name"] == "Arrow")
            self.assertEqual(arrow["kind"], "Ammunition")

    def test_claymore_uses_exact_castle_morne_location(self):
        claymore = next(
            row for row in catalog_rows("err", "weapons")
            if row["name"] == "Claymore"
        )
        evidence = _weapon_acquisition_rows("err", claymore)
        self.assertEqual(claymore["acquisition_summary"], "Weeping Peninsula - Castle Morne")
        self.assertEqual(evidence[0]["source_type"], "treasure")
        self.assertIn("Castle Morne", evidence[0]["label"])
        self.assertIn("kinds=weapon", evidence[0]["placements"][0]["map_url"])
        self.assertNotIn("global/utility", json.dumps(evidence))

    def test_only_projectable_world_locations_become_map_markers(self):
        self.assertEqual(len(weapon_world_markers("elden_ring")), 5133)
        self.assertEqual(len(weapon_world_markers("err")), 6164)
        self.assertTrue(all(row["kind"] == "weapon" for row in weapon_world_markers("err")))
        self.assertFalse(any(
            row.get("acquisition_source_type") == "remembrance_shop"
            for row in weapon_world_markers("err")
        ))
        self.assertFalse(any(
            row.get("label") == "Blasphemous Blade"
            for row in weapon_world_markers("err")
        ))

    def test_player_dummy_shop_fanout_is_not_a_world_location(self):
        sword = next(
            row for row in catalog_rows("err", "weapons")
            if row["name"] == "Reverse-Bladed Sword"
        )
        self.assertFalse(any(
            row["label"] == sword["name"]
            for row in weapon_world_markers("err")
        ))
        evidence = _weapon_acquisition_rows("err", sword)
        self.assertEqual(len(evidence), 1)
        self.assertEqual(evidence[0]["label"], "Purchase from Twin Maiden Husks")
        self.assertIn("Roundtable Hold", evidence[0]["description"])
        self.assertIn("1,200 runes", evidence[0]["description"])
        self.assertFalse(evidence[0]["placements"][0]["map_url"])

    def test_reference_api_exposes_location_and_detail_link(self):
        response = api_er_err_reference_catalog(
            RequestFactory().get("/api/soulslike/reference/err/weapons/"),
            "err", "weapons",
        )
        payload = json.loads(response.content)
        self.assertEqual(payload["count"], 602)
        claymore = next(row for row in payload["weapons"] if row["name"] == "Claymore")
        self.assertIn("/weapons/weapon-3180000-claymore/", claymore["detail_url"])
        self.assertTrue(claymore["location_verified"])
        self.assertEqual(claymore["location_summary"], "Weeping Peninsula - Castle Morne")

    def test_integrated_map_uses_authoritative_weapon_markers(self):
        rows = map_item_acquisitions("err", "weapon", "Claymore")
        self.assertEqual(len(rows), 1)
        self.assertTrue(rows[0]["marker_id"].startswith("err:weapon:3180000:exact:"))
        self.assertEqual(rows[0]["source_type"], "treasure")

    def test_weapon_detail_context_contains_lore_and_acquisition(self):
        request = RequestFactory().get("/")
        request.web_user = None
        with patch("app.questlog_web.views_er_err_catalog.render") as render_view:
            inspect.unwrap(er_err_catalog_detail)(
                request, "elden-ring-reforged", "weapons", "weapon-3180000-claymore",
            )
        item = render_view.call_args.args[2]["item"]
        self.assertIn("large sword", item["caption"])
        self.assertEqual(item["weapon_acquisition_rows"][0]["source_type"], "treasure")
        self.assertTrue(item["image_url"])

    def test_blasphemous_blade_resolves_boss_area_and_roundtable_exchange(self):
        profile = weapon_player_profile("err", "Blasphemous Blade")
        self.assertIn("Some HP is restored", profile["effects"][0])
        self.assertEqual(
            profile["remembrance"]["name"],
            "Remembrance of the Blasphemous",
        )
        self.assertEqual(
            profile["remembrance"]["boss"]["name"],
            "Rykard, Lord of Blasphemy",
        )
        self.assertEqual(profile["remembrance"]["boss"]["location"], "Volcano Manor")
        acquisition = profile["acquisitions"][0]
        self.assertIn("Finger Reader Enia", acquisition["description"])
        self.assertIn("Roundtable Hold", acquisition["placements"][0]["label"])
        self.assertFalse(acquisition["placements"][0]["map_url"])
        self.assertIn("x=2281.7", profile["map_url"])
        self.assertIn("y=2950.1", profile["map_url"])
        self.assertIn("q=Rykard%2C+Lord+of+Blasphemy", profile["map_url"])
        self.assertNotIn("Zamor", json.dumps(profile))

    def test_calculated_weapon_page_uses_full_handoff_profile(self):
        request = RequestFactory().get(
            "/soulslike/database/weapons/Blasphemous%20Blade/?game=err"
        )
        request.web_user = None
        with patch("app.questlog_web.soulslike_database_release.render") as render_view:
            inspect.unwrap(soulslike_weapon_detail)(
                request, "Blasphemous Blade", game_id="err",
            )
        context = render_view.call_args.args[2]
        self.assertIn("Sacred sword of Rykard", context["weapon_lore"])
        self.assertIn("Some HP is restored", context["weapon_effects"][0])
        self.assertEqual(
            context["weapon_remembrance"]["boss"]["location"],
            "Volcano Manor",
        )
        self.assertIn("Roundtable", context["weapon_acquisition"][0]["description"])
