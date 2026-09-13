from django.test import SimpleTestCase

from app.questlog_web.mortal_shell_2_matchup import build_matchup_context
from app.questlog_web.mortal_shell_2_releases import (
    active_release,
    mortal_shell_2_boss_registry,
)


class MortalShell2MatchupRegressionTests(SimpleTestCase):
    def setUp(self):
        self.release = active_release()
        self.encounter = mortal_shell_2_boss_registry()[0]

    def test_sidearm_ranking_uses_verified_primary_activation_geometry(self):
        matchup = build_matchup_context(self.encounter, {
            "name": "Sidearm regression",
            "character_level": 160,
            "sidearm_weapon_id": "cursed-child",
            "sidearm_weapon_level": 20,
        }, self.release)

        component = matchup["sidearm_hit"]["best_component"]
        self.assertEqual(
            component["leveled_base_damage"],
            component["base_damage"] * component["level_multiplier"],
        )
        self.assertEqual(component["best_damage_move"]["window_count"], 4)
        self.assertEqual(component["best_damage_move"]["total_damage"], 120)
        self.assertFalse(component["best_damage_move"]["sustained_dps_ready"])
        equipped = next(
            row for row in matchup["sidearm_hit"]["ranking"]
            if row["equipped"]
        )
        self.assertEqual(
            equipped["damage"], component["best_damage_move"]["target_total_damage"],
        )

    def test_multiform_weapon_summary_uses_strongest_component(self):
        matchup = build_matchup_context(self.encounter, {
            "name": "Axatana regression",
            "character_level": 160,
            "primary_weapon_id": "axatana",
            "primary_weapon_level": 20,
        }, self.release)

        components = matchup["base_hit"]["components"]
        best = matchup["base_hit"]["best_component"]
        self.assertGreater(len(components), 1)
        self.assertEqual(
            best["strongest_target_damage"],
            max(row["strongest_target_damage"] for row in components),
        )

    def test_rank_summary_matches_sorted_full_attack_results(self):
        matchup = build_matchup_context(self.encounter, {
            "name": "Ranking regression",
            "character_level": 160,
            "primary_weapon_id": "axatana",
            "primary_weapon_level": 20,
        }, self.release)

        result = matchup["base_hit"]
        self.assertIs(result["best_ranked_weapon"], result["ranking"][0])
        self.assertTrue(result["equipped_ranked_weapon"]["equipped"])
        self.assertEqual(
            result["equipped_ranked_weapon"]["rank"],
            next(row["rank"] for row in result["ranking"] if row["equipped"]),
        )
        self.assertGreaterEqual(result["best_ranked_gain_percent"], 0)

    def test_high_new_game_plus_uses_cycle_with_offset_without_clamping(self):
        base = build_matchup_context(self.encounter, {}, self.release, ng_plus=0)
        high = build_matchup_context(self.encounter, {}, self.release, ng_plus=21)

        self.assertEqual(high["boss_progression"]["level"], 21)
        self.assertEqual(
            high["boss"]["health"], base["boss"]["health"] * 4.5,
        )

    def test_scoped_release_exposes_verified_actions_and_shell_routes(self):
        matchup = build_matchup_context(self.encounter, {
            "name": "Coverage regression",
            "shell_id": "Eredrim",
            "primary_weapon_id": "axe-and-dagger",
            "primary_weapon_level": 20,
        }, self.release)

        self.assertTrue(matchup["base_hit"]["available"])
        self.assertTrue(matchup["shell_actions"]["available"])
        self.assertEqual(matchup["shell_actions"]["coverage"], 2)
        self.assertTrue(all(
            action["verified"] for action in matchup["shell_actions"]["actions"]
        ))

    def test_automatic_ranking_does_not_use_charge_only_branches(self):
        matchup = build_matchup_context(self.encounter, {
            "name": "Ordinary action regression",
            "primary_weapon_id": "axe-and-dagger",
            "primary_weapon_level": 20,
        }, self.release)

        selected = matchup["base_hit"]["selected"]
        for component in selected["components"]:
            move = component.get("best_damage_move")
            if move:
                self.assertTrue(move["recommendation_eligible"])
