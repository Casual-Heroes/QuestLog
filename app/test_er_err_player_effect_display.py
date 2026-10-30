from pathlib import Path

from unittest.mock import patch

from django.test import SimpleTestCase

from app.questlog_web.views_er_err_catalog import (
    _class_starting_loadout,
    _clean_player_data, _duration_label, _player_effect_rows,
    _prepared_map_locations, _structured_mechanic,
)
from app.questlog_web.views_pages import _normalize_spirit_acquisition


class ErErrPlayerEffectDisplayTests(SimpleTestCase):
    def test_nested_attribute_bonus_is_flattened_for_players(self):
        rows = _player_effect_rows({"statFlat": {"arcane": 8}})
        self.assertEqual(rows, ({"label": "Arcane", "value": "+8"},))

    def test_damage_multiplier_names_channel_and_percentage(self):
        rows = _player_effect_rows({"attackPve": {"2": 1.12}})
        self.assertEqual(rows, ({
            "label": "PvE attack power · Fire",
            "value": "×1.12 (+12%)",
        },))

    def test_deeper_structures_never_render_as_python_dictionaries(self):
        rows = _player_effect_rows({
            "status": {"sleep": {"buildup": 30}},
            "schools": ["gravity", "academy"],
        })
        self.assertEqual(rows[0], {
            "label": "Status · Sleep · Buildup", "value": "30",
        })
        self.assertEqual(rows[1], {
            "label": "Schools", "value": "gravity, academy",
        })
        self.assertNotIn("{", " ".join(row["value"] for row in rows))

    def test_enkindling_effect_schema_becomes_one_player_facing_bonus(self):
        rows = _player_effect_rows({
            "stat": "dexterity", "type": "stat_flat", "value": 2,
        })
        self.assertEqual(rows, ({"label": "Dexterity", "value": "+2"},))
        self.assertNotIn("stat flat", str(rows).casefold())

    def test_fortune_mechanic_is_split_into_points_tiers_and_warning(self):
        mechanic = _structured_mechanic(
            "Unique Mechanic - Corrupting Zeal: Repeated casting builds Zeal. "
            "Three tiers: Tier 1 x1.05 attack; Tier 2 x1.1 attack; "
            "Tier 3 x1.2 attack. At Tier 3, feedback damage is dealt to self. "
            "Minor Fortune Effect: +75 Cast Speed only."
        )
        self.assertEqual(mechanic["title"], "Corrupting Zeal")
        self.assertEqual([row["label"] for row in mechanic["tiers"]], [
            "Tier 1", "Tier 2", "Tier 3",
        ])
        self.assertEqual(len(mechanic["warnings"]), 1)
        self.assertEqual(mechanic["minor_note"], "+75 Cast Speed only")

    def test_engine_float_noise_is_removed_from_every_presented_value(self):
        cleaned = _clean_player_data({
            "duration": 179.89999389648438,
            "nested": [1.0499999523162842],
        })
        self.assertEqual(cleaned, {"duration": 179.9, "nested": [1.05]})
        self.assertEqual(_duration_label(179.89999389648438), "3 minutes")

    def test_effect_templates_do_not_render_modifier_dicts_directly(self):
        root = Path(__file__).resolve().parent / "questlog_web" / "templates" / "questlog_web"
        source = "\n".join(
            (root / name).read_text(encoding="utf-8")
            for name in ("er_err_system_detail.html", "er_err_catalog_detail.html")
        )
        self.assertNotIn("for key, value in item.modifiers.items", source)
        self.assertNotIn("for key, value in tier.static_effect.items", source)
        self.assertIn("item.modifier_rows", source)
        self.assertIn("tier.static_effect_rows", source)
        self.assertIn("hero_icon_url", source)
        self.assertIn("item.mechanic.tiers", source)
        self.assertIn("item.duration_label", source)

    @patch("app.questlog_web.views_er_err_catalog.map_item_acquisitions")
    def test_crystal_tear_uses_existing_item_map_placement(self, acquisitions):
        acquisitions.return_value = [{
            "marker_id": "reference:i614",
            "map_kind": "crystal",
            "label": "The Lands Between treasure",
            "description": "Event reward",
            "map_layer": "lands_between",
            "map_x": 3132.1,
            "map_y": 6710.2,
        }]
        rows = _prepared_map_locations(
            "err", "tears", {"name": "Crimsonburst Dried Tear"},
        )
        acquisitions.assert_called_once_with(
            "err", "item", "Crimsonburst Dried Tear",
        )
        self.assertEqual(rows[0]["display_label"], "Event reward")
        self.assertEqual(rows[0]["description"], "Event reward")
        self.assertIn("kinds=crystal", rows[0]["map_url"])
        self.assertIn("marker=reference%3Ai614", rows[0]["map_url"])

    def test_crystal_tear_template_links_verified_map_data(self):
        source = (
            Path(__file__).resolve().parent / "questlog_web" / "templates"
            / "questlog_web" / "er_err_system_detail.html"
        ).read_text(encoding="utf-8")
        self.assertIn("item.map_locations", source)
        self.assertIn("Verified map placement", source)
        self.assertIn("location.map_url", source)

    def test_prisoner_loadout_is_decoded_for_er_and_err(self):
        source = {"regulation_id": 3008}
        vanilla = _class_starting_loadout("elden_ring", source)
        reforged = _class_starting_loadout("err", source)
        self.assertEqual(
            {row["name"] for row in vanilla},
            {
                "Estoc", "Glintstone Staff", "Rift Shield",
                "Prisoner Iron Mask", "Prisoner Clothing",
                "Prisoner Trousers", "Magic Glintblade", "Memory of Grace",
            },
        )
        self.assertIn("Carian Filigreed Crest", {
            row["name"] for row in reforged
        })
        self.assertTrue(all(row["image_url"] for row in reforged))

    def test_named_handoff_fills_unresolved_new_class_equipment(self):
        rows = _class_starting_loadout("err", {
            "regulation_id": 3010,
            "starting_equipment": [{
                "kind": "weapon", "name": "Idus Sword",
                "slot": "right_hand_1",
            }],
            "starting_items": [],
        })
        self.assertIn("Idus Sword", {row["name"] for row in rows})

    def test_class_template_uses_visual_loadout_cards(self):
        source = (
            Path(__file__).resolve().parent / "questlog_web" / "templates"
            / "questlog_web" / "er_err_system_detail.html"
        ).read_text(encoding="utf-8")
        self.assertIn("item.attribute_rows", source)
        self.assertIn("item.starting_loadout", source)
        self.assertIn("gear.image_url", source)
        self.assertNotIn("item.starting_equipment|join", source)
        self.assertNotIn("item.attribute_total", source)
        self.assertNotIn("Total attributes", source)

    @patch("app.questlog_web.views_er_err_catalog.map_item_acquisitions")
    def test_spirit_ash_uses_existing_spirit_map_marker(self, acquisitions):
        acquisitions.return_value = [{
            "marker_id": "reference:i744", "map_kind": "spirit",
            "label": "The Lands Between treasure", "description": "Treasure",
            "map_layer": "underground", "map_x": 4913.3, "map_y": 6858.5,
        }]
        rows = _prepared_map_locations(
            "err", "spirits", {"name": "Mimic Tear Ashes"},
        )
        acquisitions.assert_called_once_with("err", "item", "Mimic Tear Ashes")
        self.assertEqual(rows[0]["display_label"], "Treasure")
        self.assertIn("kinds=spirit", rows[0]["map_url"])

    def test_spirit_template_does_not_present_availability_as_acquisition(self):
        source = (
            Path(__file__).resolve().parent / "questlog_web" / "templates"
            / "questlog_web" / "er_err_system_detail.html"
        ).read_text(encoding="utf-8")
        self.assertIn("Available in {{ item.availability_label }}", source)
        self.assertIn("item.map_locations", source)
        self.assertIn("No verified acquisition route is currently linked", source)

    def test_spirit_catalog_uses_verified_marker_in_acquisition_column(self):
        source = (
            Path(__file__).resolve().parent / "questlog_web" / "templates"
            / "questlog_web" / "soulslike_database.html"
        ).read_text(encoding="utf-8")
        self.assertIn("item.location_verified && item.map_url", source)
        self.assertIn("Open exact marker →", source)
        self.assertIn("item.location_summary", source)
        self.assertNotIn(
            "[...base,escapeHtml(behavior || 'N/A'),"
            "escapeHtml(item.acquisition || 'N/A')]",
            source,
        )

    def test_spirit_availability_is_not_labeled_as_acquisition(self):
        item = _normalize_spirit_acquisition({"acquisition": "Base game"})
        self.assertEqual(item["availability"], "Base game")
        self.assertEqual(item["acquisition"], "")
        real_route = _normalize_spirit_acquisition({
            "acquisition": "Complete Blaidd's questline",
        })
        self.assertEqual(real_route["acquisition"], "Complete Blaidd's questline")
        self.assertNotIn("availability", real_route)
