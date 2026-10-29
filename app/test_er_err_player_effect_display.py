from pathlib import Path

from django.test import SimpleTestCase

from app.questlog_web.views_er_err_catalog import (
    _clean_player_data, _duration_label, _player_effect_rows,
    _structured_mechanic,
)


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
