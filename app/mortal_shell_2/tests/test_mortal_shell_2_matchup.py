import json
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase

from app.mortal_shell_2.mortal_shell_2_matchup import build_matchup_context
from app.mortal_shell_2.mortal_shell_2_releases import (
    active_release,
    integration_status,
    mortal_shell_2_boss_registry,
)
from app.mortal_shell_2.mortal_shell_2_reference import (
    character_progression_reference,
    permanent_pickup_reference,
    seal_reference,
    shell_reference_rows,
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

    def test_build_26073152_public_reference_adapters_are_complete(self):
        status = integration_status()

        self.assertEqual(status["steam_build_id"], "26073152")
        self.assertTrue(status["shells_ready"])
        self.assertEqual(len(shell_reference_rows(self.release)), 10)
        self.assertTrue(status["shell_health_progression_ready"])
        self.assertTrue(status["shell_health_stack_rules_ready"])
        self.assertTrue(status["permanent_pickups_ready"])
        self.assertEqual(
            permanent_pickup_reference()["item_count"], 15
        )
        self.assertTrue(status["character_progression_ready"])
        self.assertEqual(character_progression_reference()["maximum_level"], 160)
        self.assertEqual(seal_reference()["seal_count"], 4)

        lazlo = next(
            row for row in shell_reference_rows(self.release)
            if row["source_id"] == "Necrophage"
        )
        temperament = next(
            row for row in lazlo["upgrades"]
            if row["source_id"] == "ID_Lazlo_Temperament"
        )
        durations = [
            next(
                metric["value"] for metric in level["metrics"]
                if metric["tag"]
                == "UpgradeStat.Shell.Necrophage.Temperament.Duration"
            )
            for level in temperament["levels"]
        ]
        self.assertEqual(durations, [0.25, 0.25, 0.25, 5])


class MortalShell2AnonymousAccessTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    @patch('app.questlog_web.helpers.get_web_user', return_value=None)
    def test_anonymous_player_can_open_builder(self, _get_web_user):
        from app.mortal_shell_2.views import mortal_shell_2_builder

        request = self.factory.get(
            '/soulslike/builder/?game=mortal_shell_2'
        )
        request.session = {}
        response = mortal_shell_2_builder(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Mortal Shell II Build Planner')
        self.assertContains(response, 'Save on This Device')
        self.assertContains(response, 'Private builds on this device')

    @patch('app.questlog_web.helpers.get_web_user', return_value=None)
    def test_anonymous_cloud_save_redirects_to_login(self, _get_web_user):
        from app.mortal_shell_2.views import mortal_shell_2_builder

        request = self.factory.post(
            '/soulslike/builder/?game=mortal_shell_2',
            {'game': 'mortal_shell_2'},
        )
        request.session = {}
        response = mortal_shell_2_builder(request)

        self.assertEqual(response.status_code, 302)
        self.assertIn('/login/', response['Location'])

    def test_unverified_cloud_save_returns_to_builder_with_same_query_values(self):
        from inspect import unwrap
        from types import SimpleNamespace
        from urllib.parse import parse_qs, urlsplit
        from app.mortal_shell_2.views import mortal_shell_2_builder

        request = self.factory.post(
            '/soulslike/builder/?game=mortal_shell_2&tag=one&tag=two',
            {'game': 'mortal_shell_2'},
        )
        request.session = {}
        request.web_user = SimpleNamespace(email_verified=False)
        response = unwrap(mortal_shell_2_builder)(request)

        self.assertEqual(response.status_code, 302)
        destination = urlsplit(response['Location'])
        self.assertEqual(destination.path, '/soulslike/builder/')
        self.assertEqual(parse_qs(destination.query), {
            'game': ['mortal_shell_2'], 'tag': ['one', 'two'], 'verify_required': ['1'],
        })

    @patch('app.questlog_web.helpers.get_web_user', return_value=None)
    def test_anonymous_player_can_calculate_matchup(self, _get_web_user):
        from app.mortal_shell_2.views import mortal_shell_2_matchup_preview

        encounter = mortal_shell_2_boss_registry()[0]
        request = self.factory.post(
            '/api/soulslike/mortal-shell-2/matchup-preview/',
            data=json.dumps({
                'boss_id': encounter['source_id'],
                'primary_weapon_id': 'axe-and-dagger',
                'primary_weapon_level': 20,
            }),
            content_type='application/json',
            HTTP_ACCEPT='application/json',
        )
        request.session = {}
        response = mortal_shell_2_matchup_preview(request)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(json.loads(response.content)['base_hit']['available'])
