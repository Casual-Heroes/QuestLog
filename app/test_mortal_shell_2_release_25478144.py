from unittest.mock import patch
from pathlib import Path

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.mortal_shell_2_reference import (
    character_progression_reference,
    permanent_pickup_reference,
    seal_reference,
    shell_reference_rows,
    tarstone_system_reference,
)
from app.questlog_web.mortal_shell_2_builds import _character_progression_at_level
from app.questlog_web.mortal_shell_2_releases import (
    INTERNAL_BUILD_ID,
    STEAM_BUILD_ID,
    active_release,
    integration_status,
    memory_achievement_reference,
)
from app.questlog_web.soulslike_database_release import (
    _soulslike_database_patch_history,
)


class MortalShell2Build25478144Tests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_new_release_is_active_and_complete(self):
        release = active_release()
        status = integration_status()

        self.assertEqual(STEAM_BUILD_ID, "25478144")
        self.assertEqual(
            INTERNAL_BUILD_ID,
            "++Sparta-Depot+Main+CL93241+1511-CL-0",
        )
        self.assertEqual(release["steam_build_id"], STEAM_BUILD_ID)
        self.assertEqual(release["internal_build_id"], INTERNAL_BUILD_ID)
        self.assertEqual(status["weapon_count"], 16)
        self.assertEqual(status["boss_count"], 52)
        self.assertEqual(status["shell_count"], 9)
        self.assertEqual(status["tarstone_count"], 77)
        self.assertTrue(status["calculator_ready"])
        self.assertTrue(status["memory_achievements_ready"])
        self.assertTrue(status["character_level_costs_ready"])

    def test_unchanged_compact_contracts_are_promoted_to_new_build(self):
        contracts = (
            character_progression_reference(),
            permanent_pickup_reference(),
            seal_reference(),
            tarstone_system_reference(),
        )

        self.assertTrue(all(contracts))
        self.assertTrue(all(
            str(contract["steam_build_id"]) == STEAM_BUILD_ID
            for contract in contracts
        ))

    def test_lazlo_temperament_uses_updated_duration_values(self):
        lazlo = next(
            row for row in shell_reference_rows(active_release())
            if row["source_id"] == "Necrophage"
        )
        temperament = next(
            row for row in lazlo["upgrades"]
            if row["source_id"] == "ID_Lazlo_Temperament"
        )
        durations = []
        for level in temperament["levels"]:
            metric = next(
                row for row in level["metrics"]
                if row["tag"]
                == "UpgradeStat.Shell.Necrophage.Temperament.Duration"
            )
            durations.append(metric["value"])

        self.assertEqual(durations, [0.25, 0.25, 0.25, 5.0])

    def test_character_level_gloom_costs_cover_levels_1_through_160(self):
        costs = character_progression_reference()["level_costs"]

        self.assertTrue(costs["ready"])
        self.assertEqual(len(costs["rows"]), 160)
        self.assertEqual(costs["rows"][0]["cost_from_previous"], 0)
        self.assertEqual(costs["rows"][1]["cost_from_previous"], 1132)
        self.assertEqual(costs["rows"][-1]["cost_from_previous"], 70499)
        self.assertEqual(
            costs["rows"][-1]["cumulative_from_level_1"], 6277882,
        )
        self.assertEqual(
            sum(row["cost_from_previous"] for row in costs["rows"]),
            6277882,
        )
        self.assertIn("FTrunc", costs["rounding"])

        level_two = _character_progression_at_level(
            character_progression_reference(), 2,
        )["level_costs"]
        level_160 = _character_progression_at_level(
            character_progression_reference(), 160,
        )["level_costs"]
        self.assertEqual(level_two["cost_from_previous_display"], "1,132")
        self.assertEqual(level_two["cost_to_next_display"], "1,613")
        self.assertEqual(level_160["cost_to_next"], None)
        self.assertEqual(level_160["total_to_max_display"], "6,277,882")

    def test_memory_achievement_table_has_four_memories_per_shell(self):
        rows = memory_achievement_reference(active_release())
        counts = {}
        for row in rows:
            counts[row["shell"]] = counts.get(row["shell"], 0) + 1

        self.assertEqual(len(rows), 32)
        self.assertEqual(len(counts), 8)
        self.assertEqual(set(counts.values()), {4})

    @patch('app.questlog_web.helpers.get_web_user', return_value=None)
    def test_shell_page_publishes_the_new_memory_names(self, _get_web_user):
        from app.questlog_web.views_pages import mortal_shell_2_shells

        request = self.factory.get('/soulslike/mortal-shell-2/shells/')
        request.session = {}
        response = mortal_shell_2_shells(request)

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Achievement-linked memories')
        self.assertContains(response, 'The Prisoner')

    def test_patch_history_is_generated_from_the_new_build_delta(self):
        history = _soulslike_database_patch_history("mortal_shell_2")

        self.assertTrue(history["ready"])
        self.assertEqual(history["current"], "25478144")
        self.assertEqual(history["compared_with"], "25133113")
        self.assertIn("game build", history["attribution"])
        self.assertIn("Weapon and boss numbers did not change", history["summary"])
        self.assertTrue(any(
            group["label"] == "Harbinger leveling"
            for group in history["groups"]
        ))

    def test_weapon_stats_stay_inside_their_weapon_cards(self):
        source = (
            Path(__file__).resolve().parent
            / "questlog_web/templates/questlog_web/mortal_shell_2_builder.html"
        ).read_text(encoding="utf-8")

        self.assertIn("ms2-weapon-card-primary", source)
        self.assertIn("ms2-weapon-card-sidearm", source)
        self.assertIn('id="primary-metrics" class="ms2-weapon-metrics"', source)
        self.assertIn('id="sidearm-metrics" class="ms2-weapon-metrics"', source)
        self.assertIn("Stats for '+weapon.name", source)
        self.assertNotIn("#ms2-panel-armament>:nth-child", source)
