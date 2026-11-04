import json
from pathlib import Path

from django.test import RequestFactory, SimpleTestCase

from app.crimson_desert.release import (
    BUILD,
    builder_search,
    catalog,
    equipment_by_id,
    release_status,
)
from app.crimson_desert.builds import normalize_snapshot
from app.crimson_desert.views import crimson_desert_builder_catalog
from app.questlog_web.views_soulslike import _normalize_session_game


class CrimsonDesert3479ReleaseTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.items = equipment_by_id()

    def test_release_is_checksum_verified_and_version_pinned(self):
        status = release_status()
        self.assertEqual(BUILD, "1.0.0.3479")
        self.assertTrue(status["catalog_ready"])
        self.assertTrue(status["icons_ready"])
        self.assertEqual(status["candidate_count"], 1460)
        self.assertEqual(status["verified_stat_count"], 1181)
        self.assertEqual(status["refinable_item_count"], 1099)
        self.assertEqual(status["store_item_count"], 780)
        self.assertFalse(status["formula_ready"])

    def test_rich_structured_equipment_is_presented_without_raw_guesswork(self):
        earthsplitter = self.items["15100"]
        self.assertEqual(tuple(earthsplitter["slots"]), ("main_hand","off_hand"))
        self.assertNotIn('slot_is_verified',earthsplitter)
        self.assertTrue(earthsplitter["icon_available"])
        base = next(value for value in earthsplitter["stats_by_tier"] if value["name"] == "Base")
        plus_zero = next(
            value for value in earthsplitter["stats_by_tier"]
            if value["name"] == "Enhance +0"
        )
        self.assertFalse(base["stats"])
        self.assertEqual(
            {(row["key"], row["value"]) for row in plus_zero["stats"]},
            {("DDD", 16), ("CriticalRate", 1)},
        )

    def test_store_socket_and_refinement_relationships_survive_promotion(self):
        feather_pen = self.items["1000390"]
        self.assertEqual(tuple(feather_pen["slots"]), ("tool",))
        # Current authored offers no longer support the historical Var Stable claim.
        self.assertFalse(feather_pen["stores"])
        self.assertEqual(self.items['15100']['stores'][0]['name'],'House Azerian Cannonwright')
        self.assertNotIn('guaranteed_availability',self.items['15100']['stores'][0])

        white_horn = self.items["8501"]
        self.assertEqual(len(white_horn["recipes"]), 14)
        self.assertGreater(len(white_horn["recipes"][0]["materials"]), 0)
        self.assertNotIn("Item 795009", {
            value["name"]
            for recipe in white_horn["recipes"]
            for value in recipe["materials"]
        })

        kings_dagger = self.items["1000756"]
        self.assertEqual(kings_dagger["rarity"], "Mythical")
        self.assertEqual(kings_dagger["prices"][0]["currency"], "Copper")
        self.assertEqual(kings_dagger["prices"][1]["currency"], "Camp Weapons")
        self.assertTrue(kings_dagger["recipes"][0]["prices"])

    def test_builder_search_supports_the_expanded_loadout_groups(self):
        self.assertTrue(builder_search(slot="mount_saddle", limit=5))
        self.assertTrue(builder_search(slot="companion_armor", limit=5))
        self.assertTrue(builder_search(slot="robot_weapon", limit=5))
        self.assertTrue(builder_search(slot="vehicle_armor", limit=5))

    def test_builder_search_filters_rarity_before_applying_the_result_limit(self):
        normal = builder_search(slot="main_hand", tier="0", limit=5)
        mythical = builder_search(slot="main_hand", tier="5", limit=5)
        self.assertTrue(normal)
        self.assertTrue(mythical)
        self.assertTrue(all(row["rarity"] == "Normal" for row in normal))
        self.assertTrue(all(row["rarity"] == "Mythical" for row in mythical))

    def test_database_catalog_filters_equipment_and_items_by_rarity(self):
        normal_weapons = catalog("weapons", tier="0")
        rare_items = catalog("items", tier="2")

        self.assertTrue(normal_weapons)
        self.assertTrue(rare_items)
        self.assertTrue(all(row["rarity"] == "Normal" for row in normal_weapons))
        self.assertTrue(all(row["rarity"] == "Rare" for row in rare_items))

    def test_builder_api_emits_rich_player_safe_fields(self):
        request = RequestFactory().get(
            "/api/soulslike/crimson-desert/builder/catalog/",
            {"id": "8501"},
        )
        response = crimson_desert_builder_catalog(request)
        self.assertEqual(response.status_code, 200)
        payload = json.loads(response.content)
        self.assertEqual(payload["build"], "1.0.0.3479")
        self.assertIn("recipes", payload["item"])
        self.assertIn("show_enhancement_section", payload["item"])
        self.assertIn("rarity", payload["item"])
        self.assertIn("prices", payload["item"])
        self.assertNotIn("field_confidence", payload["item"])

    def test_builder_api_rejects_unknown_rarity(self):
        request = RequestFactory().get(
            "/api/soulslike/crimson-desert/builder/catalog/",
            {"slot": "main_hand", "tier": "9"},
        )
        response = crimson_desert_builder_catalog(request)
        self.assertEqual(response.status_code, 400)

    def test_builder_migrates_the_previous_local_draft(self):
        source = (
            Path(__file__).resolve().parents[1]
            / "templates/questlog_web/crimson_desert_builder.html"
        ).read_text(encoding="utf-8")
        self.assertIn("questlog:crimson-desert:build:1.0.0.2976", source)
        self.assertIn("questlog:crimson-desert:build:1.0.0.2760", source)
        self.assertIn("builder_slot_groups", source)

    def test_builder_uses_the_compact_inventory_workspace(self):
        source = (
            Path(__file__).resolve().parents[1]
            / "templates/questlog_web/crimson_desert_builder.html"
        ).read_text(encoding="utf-8")
        for marker in (
            'class="cdb-workspace"',
            'id="cdb-group-tabs"',
            'id="cdb-game-selector"',
            "soulslike_builder_game_menu.html",
            'id="cdb-slot-grid"',
            'id="cdb-results"',
            'id="cdb-detail"',
            'id="cdb-item-modal"',
            "View in Database",
            "Loadout overview",
        ):
            self.assertIn(marker, source)
        self.assertNotIn("function aggregateStats", source)
        self.assertNotIn("Verified stats", source)

    def test_database_exposes_the_shared_rarity_filter(self):
        source = (
            Path(__file__).resolve().parents[1]
            / "templates/questlog_web/soulslike_crimson_desert.html"
        ).read_text(encoding="utf-8")

        self.assertIn("catalog_rarity_options", source)
        self.assertIn('name="rarity"', source)
        self.assertIn('class="cd-card-action cd-card-builder"', source)
        self.assertIn('data-cd-item-details="{{ row.id }}"', source)
        self.assertIn('id="cd-db-item-modal"', source)
        self.assertIn("api_crimson_desert_builder_catalog", source)
        self.assertIn("Stats by enhancement", source)
        self.assertIn("Default sockets", source)
        self.assertIn("Refinement · ${recipes.length} steps", source)
        self.assertIn("How to get it", source)
        self.assertNotIn("QuestLog mapped this slot", source)
        self.assertIn("rarity={{ catalog_rarity }}", source)
        self.assertIn("{{ row.rarity }}", source)

    def test_hub_copy_stays_focused_on_player_build_goals(self):
        source = (
            Path(__file__).resolve().parents[1]
            / "templates/questlog_web/soulslike_crimson_desert.html"
        ).read_text(encoding="utf-8")

        self.assertIn("Plan your Crimson Desert loadout", source)
        self.assertIn("find the stores and materials you need", source)
        self.assertNotIn("formulas are proven", source)
        self.assertNotIn("boss matchups are not available", source)
        self.assertNotIn("combat calculations are validated", source)

    def test_account_snapshot_keeps_only_catalog_backed_slot_selections(self):
        snapshot = normalize_snapshot({
            "name": "  My   CD build  ",
            "description": "Journey setup",
            "is_public": True,
            "slots": {"main_hand": {"id": "15100", "tier": 999}},
        })
        self.assertEqual(snapshot["name"], "My CD build")
        self.assertTrue(snapshot["is_public"])
        self.assertEqual(snapshot["slots"]["main_hand"]["id"], "15100")
        self.assertLess(
            snapshot["slots"]["main_hand"]["tier"],
            len(self.items["15100"]["stats_by_tier"]),
        )

    def test_crimson_desert_has_a_real_journey_storage_identity(self):
        self.assertEqual(
            _normalize_session_game("crimson_desert", "retail"),
            ("crimson_desert", "retail"),
        )
        source = (
            Path(__file__).resolve().parents[1]
            / "templates/questlog_web/crimson_desert_builder.html"
        ).read_text(encoding="utf-8")
        self.assertIn("api_crimson_desert_build_save", source)
        self.assertIn("/api/soulslike/session/create/", source)
        self.assertIn("Start Journey", source)
