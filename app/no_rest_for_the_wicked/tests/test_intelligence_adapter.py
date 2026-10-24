from pathlib import Path
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from app.questlog_web.soulslike_intelligence import (
    _present_build_snapshot,
    _run_game_key,
    _run_mode,
    compare_owned_runs,
    owned_run_trends,
)


APP_ROOT = Path(__file__).resolve().parents[2]


def wicked_run(token, started_at):
    return {
        "token": token,
        "build_name": f"Wicked {token}",
        "game": "nrftw",
        "game_mode": "early_access",
        "game_label": "No Rest for the Wicked",
        "started_at": started_at,
        "ended_at": started_at + 3600,
        "is_active": False,
        "status": "completed",
        "metrics": {
            "deaths": 3,
            "tracked_play_seconds": 3600,
            "elapsed_journey_seconds": 3600,
            "longest_life_seconds": 900,
            "bosses_defeated": 1,
            "average_observed_attempts_per_clear": 2,
            "average_observed_attempts_per_major_clear": 2,
            "recorded_deaths_per_clear": 3,
            "bosses_per_tracked_hour": 1,
            "items_found": 1,
        },
        "bosses": [],
        "build": None,
        "build_segments": [],
    }


class NrftwIntelligenceAdapterTests(SimpleTestCase):
    def test_nrftw_has_its_own_ruleset_and_catalog_key(self):
        row = {"game": "nrftw", "game_mode": "early_access"}

        self.assertEqual(_run_mode(row), "early_access")
        self.assertEqual(_run_game_key(row), "no_rest_for_the_wicked")

    def test_two_nrftw_journeys_can_use_the_shared_run_contract(self):
        with patch(
            "app.questlog_web.soulslike_intelligence._load_run",
            side_effect=[wicked_run("one", 100), wicked_run("two", 200)],
        ):
            comparison, error = compare_owned_runs(None, 7, "one", "two")

        self.assertIsNone(error)
        self.assertEqual(comparison["left"]["game"], "nrftw")
        self.assertEqual(comparison["right"]["game_mode"], "early_access")

    def test_nrftw_has_its_own_longitudinal_trend_scope(self):
        query = MagicMock()
        query.scalars.return_value.all.return_value = []
        db = MagicMock()
        db.execute.return_value = query

        result = owned_run_trends(
            db, 7, game="nrftw", game_mode="early_access", window=3,
        )

        self.assertEqual(result["game"], "nrftw")
        self.assertEqual(result["game_mode"], "early_access")
        self.assertEqual(result["game_label"], "No Rest for the Wicked")
        self.assertEqual(db.execute.call_args.args[1]["game"], "nrftw")

    def test_intelligence_dashboard_can_select_nrftw(self):
        template = (
            APP_ROOT / "questlog_web/templates/questlog_web/sl_intelligence.html"
        ).read_text(encoding="utf-8")

        self.assertIn('option value="nrftw"', template)
        self.assertIn("No Rest for the Wicked", template)

    @patch(
        "app.no_rest_for_the_wicked.releases.load_release_dataset",
        return_value={
            "items": [
                {"id": "101", "name": "Claymore"},
                {"id": "202", "name": "Wooden Shield"},
            ],
        },
    )
    @patch(
        "app.no_rest_for_the_wicked.releases.valid_item_id",
        return_value=True,
    )
    @patch(
        "app.no_rest_for_the_wicked.releases.item_name",
        side_effect=lambda item: item["name"],
    )
    def test_nrftw_snapshot_presents_real_attributes_and_equipment(
        self, _item_name, _valid_item_id, _load_release_dataset,
    ):
        result = _present_build_snapshot(
            None,
            {
                "snapshot": "22928553-test",
                "sets": [{"weapon": "101", "offhand": "202"}],
                "character": {
                    "level": 30,
                    "attributes": {
                        "strength": 30,
                        "dexterity": 12,
                        "intelligence": 10,
                        "faith": 10,
                        "focus": 18,
                    },
                },
            },
            version=2,
            captured_at=500,
            game="no_rest_for_the_wicked",
            include_detail=True,
            fallback_name="Strength test",
        )

        self.assertEqual(result["name"], "Strength test")
        self.assertEqual(result["level"], 30)
        self.assertEqual(result["rh1_name"], "Claymore")
        self.assertEqual(result["lh1_name"], "Wooden Shield")
        self.assertEqual(result["archetype"], "Strength / Focus")
        self.assertEqual(result["detail"]["playstyle"], "leveling")
        self.assertEqual(
            [item["name"] for item in result["detail"]["weapons"]],
            ["Claymore", "Wooden Shield"],
        )

    def test_nrftw_saves_advance_active_run_revision_boundaries(self):
        snapshots = (
            APP_ROOT / "questlog_web/soulslike_run_snapshots.py"
        ).read_text(encoding="utf-8")
        wicked = (
            APP_ROOT / "no_rest_for_the_wicked/views.py"
        ).read_text(encoding="utf-8")

        self.assertIn('"no_rest_for_the_wicked"', snapshots)
        self.assertIn('session_game = "nrftw"', snapshots)
        self.assertIn("advance_active_run_build_segments(", wicked)
        self.assertIn("game_key=NRFTW_BUILD_GAME_KEY", wicked)
