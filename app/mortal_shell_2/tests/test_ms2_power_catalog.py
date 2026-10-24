import json
import unittest
from pathlib import Path

from app.mortal_shell_2.ms2_action_catalog import (
    CATALOG_PATH,
    load_ms2_action_catalog,
)


class MortalShellPowerCatalogTests(unittest.TestCase):
    def setUp(self):
        load_ms2_action_catalog.cache_clear()
        self.catalog = load_ms2_action_catalog()
        self.actions = self.catalog["actions"]

    def test_three_non_epic_starter_powers(self):
        starters = [a for a in self.actions if a["unlock"]["type"] == "starter"]
        self.assertEqual(len(starters), 3)
        self.assertTrue(all(a["rarity"] in {"common", "rare"} for a in starters))

    def test_mythic_is_absent_until_authored(self):
        self.assertFalse(any(a["rarity"] == "mythic" for a in self.actions))

    def test_only_explicit_pilot_actions_are_live_verified(self):
        live = [
            a["capability_id"] for a in self.actions
            if a["release_state"] == "production_verified"
        ]
        self.assertEqual(live, [
            "ms2.second_wind", "ms2.greater_second_wind",
        ])

    def test_instant_fate_remains_a_corrected_production_test(self):
        instant_fate = next(
            action for action in self.actions
            if action["capability_id"] == "ms2.instant_fate"
        )
        self.assertEqual(
            instant_fate["release_state"],
            "production_test_native_path_corrected",
        )

    def test_native_help_catalog_is_not_replaced_by_settings_mayhem(self):
        helpful = {
            action["capability_id"] for action in self.actions
            if action["alignment"] == "help"
        }
        self.assertEqual(len(helpful), 30)
        self.assertTrue({
            "ms2.second_wind", "ms2.greater_second_wind",
            "ms2.mothers_pulse", "ms2.bottomless_resolve",
            "ms2.damage_blessing", "ms2.iron_skin", "ms2.cleanse",
            "ms2.riposte_rally", "ms2.shell_fury",
            "ms2.shell_ability_refresh",
        }.issubset(helpful))

    def test_unlock_price_is_separate_from_activation_price(self):
        paid = [a for a in self.actions if "hp_cost" in a["unlock"]]
        self.assertTrue(paid)
        self.assertTrue(all("activation_hp_cost" in a for a in paid))
        self.assertTrue(all(a["unlock"]["hp_cost"] > 0 for a in paid))

    def test_catalog_contains_no_free_form_execution_fields(self):
        def keys(value):
            if isinstance(value, dict):
                return set(value) | set().union(*(keys(item) for item in value.values()))
            if isinstance(value, list):
                return set().union(*(keys(item) for item in value)) if value else set()
            return set()
        catalog_keys = {key.lower() for key in keys(self.actions)}
        for forbidden in ("console_command", "lua", "memory_address", "object_path", "prompt"):
            self.assertNotIn(forbidden, catalog_keys)

    def test_all_76_test_actions_have_user_facing_descriptions(self):
        self.assertEqual(len(self.actions), 76)
        self.assertNotIn(
            "ms2.harden_refresh",
            {action["capability_id"] for action in self.actions},
        )
        self.assertNotIn(
            "ms2.gloom_guard",
            {action["capability_id"] for action in self.actions},
        )
        for action in self.actions:
            with self.subTest(capability_id=action["capability_id"]):
                self.assertTrue(str(action.get("description") or "").strip())
                self.assertNotIn("_", action["label"])

    def test_martyrs_edge_uses_strikes_not_cleanup_timeout_as_its_lifetime(self):
        action = next(
            row for row in self.actions
            if row["capability_id"] == "ms2.frost_infusion"
        )
        self.assertTrue(action["duration_is_cleanup_only"])
        self.assertEqual(
            action["effect_lifetime_label"],
            "Next 4 connected primary-weapon strikes",
        )
        self.assertIn(
            "next four connected primary-weapon strikes", action["description"]
        )
        self.assertIn("without consuming Resolve", action["description"])

    def test_catalog_is_the_checked_in_contract(self):
        self.assertEqual(
            CATALOG_PATH,
            Path(__file__).resolve().parents[2] / "questlink/contracts/ms2_actions_v1.json",
        )


if __name__ == "__main__":
    unittest.main()
