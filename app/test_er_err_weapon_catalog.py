import json
import inspect
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.er_err_site_release import map_item_acquisitions
from app.questlog_web.er_err_weapon_release import (
    SOURCE_ARCHIVE_SHA256, weapon_release, weapon_world_markers,
    weapon_record, weapon_release_versions,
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
        self.assertEqual(len(err["records"]), 603)
        self.assertEqual(er["release_summary"]["armaments"], 480)
        self.assertEqual(er["release_summary"]["ammunition"], 68)
        # The matched atlas ships individual records without a release_summary.
        rows = catalog_rows("err", "weapons")
        self.assertEqual(sum(row["kind"] == "Weapon" for row in rows), 544)
        self.assertEqual(sum(row["kind"] == "Ammunition" for row in rows), 59)
        longsword, = [row for row in rows if row["regulation_id"] == 67000000]
        self.assertEqual((longsword["name"], longsword["kind"], longsword["weapon_type"]),
                         ("Fire Knight's Longsword", "Weapon", "Light Greatsword"))

    def test_err_acquisition_upgrade_does_not_relabel_er_or_calculators(self):
        self.assertEqual(weapon_release("elden_ring")["version"], "1.17.3")
        self.assertEqual(weapon_release("err")["source_archive_sha256"],
                         "2e4111925afbd5fc920e45f74d1110909080148d922c18ba9070b953b0c75eed")
        self.assertEqual(weapon_release_versions("err"), {
            "acquisition_version": "2.3.11.3", "calculation_version": "2.3.11.3",
            "calculation_upgrade_pending": False,
        })
        self.assertFalse(weapon_release_versions("elden_ring")["calculation_upgrade_pending"])

    def test_err_shields_swap_only_verified_shop_and_enemy_sources(self):
        scripture = weapon_record("err", "Scripture Wooden Shield")
        iron = weapon_record("err", "Iron Roundshield")
        self.assertTrue(any(r.get("shop_row_id") == 100588 for r in scripture["acquisitions"]))
        self.assertFalse(any(r.get("source_type") == "enemy_lot" for r in scripture["acquisitions"]))
        self.assertFalse(any(r.get("shop_row_id") == 100588 for r in iron["acquisitions"]))
        self.assertEqual({r["lot_id"] for r in iron["acquisitions"] if r.get("source_type") == "enemy_lot"},
                         {351000001, 351087001, 560000001})
        # Supplied enemy interiors have no atlas projections. Do not fabricate pins.
        self.assertEqual(len(iron["exact_locations"]), 86)
        self.assertFalse(any(r["label"] == "Iron Roundshield" for r in weapon_world_markers("err")))

    def test_scripture_merchant_pin_reuses_verified_existing_anchor(self):
        from app.questlog_web.er_err_site_release import map_payload
        markers = map_payload("err")["markers"]
        anchor = next(r for r in markers if r["id"] == "err:dungeon:81413600")
        pin = next(r for r in markers if r["id"] == "err:weapon:30080000:shop:100588")
        self.assertEqual((pin["layer"], pin["x"], pin["y"]),
                         (anchor["layer"], anchor["x"], anchor["y"]))
        self.assertIn("900 runes", pin["description"])
        self.assertEqual(pin["loot"][0]["id"], "err:weapon:30080000")
        self.assertTrue(map_item_acquisitions("err", "weapon", "Scripture Wooden Shield"))
        profile = weapon_player_profile("err", "Scripture Wooden Shield")
        self.assertIn("900 runes", profile["acquisitions"][0]["description"])
        self.assertIn("kinds=weapon", profile["acquisitions"][0]["placements"][0]["map_url"])

    def test_corvus_uses_updated_shield_evidence_and_explicit_versions(self):
        from app.corvus_gateway.views import _public_record
        for name in ("Scripture Wooden Shield", "Iron Roundshield"):
            row = next(row for row in catalog_rows("err", "weapons") if row["name"] == name)
            record = _public_record("err", {**row, "type": "weapons", "catalog_entity_type": "weapons"})
            self.assertEqual(record["data"]["release_versions"]["acquisition_version"], "2.3.11.3")
            self.assertEqual(record["data"]["release_versions"]["calculation_version"], "2.3.11.3")
            self.assertTrue(record["data"]["acquisitions"])
            self.assertIn("/soulslike/database/", record["canonical_url"])
            if name == "Scripture Wooden Shield":
                self.assertIn("900 runes", record["data"]["acquisitions"][0]["description"])
                self.assertTrue(record["data"]["map_url"])
            else:
                self.assertTrue(all(r["source_type"] == "enemy_drop" for r in record["data"]["acquisitions"]))

    def test_every_record_has_a_unique_detail_page(self):
        for game, expected in (("elden_ring", 548), ("err", 603)):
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
        self.assertEqual(len(weapon_world_markers("err")), 6129)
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
        self.assertEqual(payload["count"], 603)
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
