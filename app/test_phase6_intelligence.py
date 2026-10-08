from pathlib import Path
from unittest.mock import patch
from unittest.mock import MagicMock

from django.test import SimpleTestCase
from django.urls import resolve, reverse

from app.questlog_web import views_pages, views_soulslike
from app.questlog_web.views_pages import _sl_build_intelligence_performance
from app.questlog_web.soulslike_intelligence import (
    SCHEMA_VERSION,
    _build_version_performance,
    _delta,
    _present_build_snapshot,
    _revision_boss_outcomes,
    _session_deaths,
    _trend,
    compare_owned_runs,
    owned_run_trends,
)
from app.questlog_web.soulslike_run_snapshots import DDL, SEGMENT_DDL


ROOT = Path(__file__).resolve().parent
TEMPLATES = ROOT / "questlog_web/templates/questlog_web"
VIEWS = ROOT / "questlog_web/views_soulslike.py"
INTELLIGENCE = ROOT / "questlog_web/soulslike_intelligence.py"


def completed_run(token, started_at, *, mode="vanilla", deaths=10, bosses=2):
    boss_rows = [
        {
            "identity": f"key:boss-{index}",
            "boss_key": f"boss-{index}",
            "name": f"Boss {index}",
            "region": "Limgrave",
            "tier": "great_enemy",
            "defeated": True,
            "recorded_deaths": index,
            "observed_attempts": index + 1,
            "time_to_defeat_seconds": 600 * index,
            "time_to_defeat_label": "10m 00s",
        }
        for index in range(1, bosses + 1)
    ]
    return {
        "token": token,
        "build_name": f"Build {token}",
        "game": "elden_ring",
        "game_mode": mode,
        "game_label": "Elden Ring Reforged" if mode == "err" else "Elden Ring",
        "started_at": started_at,
        "ended_at": started_at + 3600,
        "is_active": False,
        "status": "completed",
        "metrics": {
            "deaths": deaths,
            "tracked_play_seconds": 3600,
            "tracked_play_label": "1h 00m",
            "elapsed_journey_seconds": 3600,
            "elapsed_journey_label": "1h 00m",
            "longest_life_seconds": 900,
            "longest_life_label": "15m 00s",
            "survival_seconds": 1800,
            "bosses_defeated": bosses,
            "bosses_total": bosses,
            "boss_completion_percent": 100.0,
            "observed_attempts_cleared_bosses": 5,
            "average_observed_attempts_per_clear": 2.5,
            "major_bosses_defeated": bosses,
            "major_boss_observed_attempts": 5,
            "average_observed_attempts_per_major_clear": 2.5,
            "recorded_deaths_per_clear": round(deaths / bosses, 2),
            "bosses_per_tracked_hour": float(bosses),
            "boss_attributed_deaths": 3,
            "unattributed_deaths": 0,
            "items_found": 5,
            "items_total": 10,
            "hollow_streak": 0,
            "time_in_hollow_seconds": 0,
            "resets": 0,
            "undos": 0,
        },
        "bosses": boss_rows,
        "build": None,
        "build_segments": [],
        "build_provenance": "historical_snapshot_unavailable",
    }


def revision_segment(run, build, *, segment_id, deaths, tracked=3600, bosses=1):
    return {
        "segment_id": segment_id,
        "run_token": run["token"],
        "run_name": run["build_name"],
        "starts_at": run["started_at"] + segment_id,
        "ends_at": run["started_at"] + segment_id + tracked,
        "is_current": False,
        "build": build,
        "metrics": {
            "deaths": deaths,
            "tracked_play_seconds": tracked,
            "bosses_defeated": bosses,
            "boss_attributed_deaths": deaths,
            "observed_attempts_cleared_bosses": deaths + bosses,
            "average_observed_attempts_per_clear": (
                round((deaths + bosses) / bosses, 2) if bosses else None
            ),
            "recorded_deaths_per_clear": (
                round(deaths / bosses, 2) if bosses else None
            ),
            "deaths_per_tracked_hour": round(deaths * 3600 / tracked, 2),
            "bosses_per_tracked_hour": round(bosses * 3600 / tracked, 2),
        },
    }


class Phase6ComparisonContractTests(SimpleTestCase):
    def test_revision_evidence_uses_batched_catalog_and_indexed_deaths(self):
        source = INTELLIGENCE.read_text(encoding='utf-8')
        start = source.index('def _load_run_build_segments(')
        end = source.index('\ndef _load_run(', start)
        adapter = source[start:end]

        self.assertIn('snapshot_summaries(', adapter)
        self.assertIn('deaths_by_key = Counter(', adapter)
        self.assertIn('deaths_by_name = Counter(', adapter)
        self.assertNotIn('recorded_deaths = sum(', adapter)

    def test_run_deaths_do_not_reset_with_the_current_sitting(self):
        self.assertEqual(_session_deaths({
            "death_count": 1319,
            "session_death_count": 0,
            "session_death_baseline": 1319,
        }), 1319)

    def test_contract_is_versioned_and_automatically_orders_runs(self):
        newer = completed_run("newer", 200, deaths=5)
        earlier = completed_run("earlier", 100, deaths=10)

        with patch(
            "app.questlog_web.soulslike_intelligence._load_run",
            side_effect=[newer, earlier],
        ):
            comparison, error = compare_owned_runs(None, 7, "newer", "earlier")

        self.assertIsNone(error)
        self.assertEqual(comparison["schema_version"], SCHEMA_VERSION)
        self.assertEqual(comparison["left"]["token"], "earlier")
        self.assertEqual(comparison["right"]["token"], "newer")
        deaths = next(
            item for item in comparison["deltas"] if item["metric"] == "deaths"
        )
        self.assertEqual(deaths["change"], -5.0)
        self.assertEqual(deaths["direction"], "better")

    def test_different_game_modes_are_not_compared(self):
        with patch(
            "app.questlog_web.soulslike_intelligence._load_run",
            side_effect=[
                completed_run("er", 100),
                completed_run("err", 200, mode="err"),
            ],
        ):
            comparison, error = compare_owned_runs(None, 7, "er", "err")

        self.assertIsNone(comparison)
        self.assertEqual(error, "game_mode_mismatch")

    def test_two_live_checkpoints_are_not_treated_as_run_comparison(self):
        left = completed_run("left", 100)
        right = completed_run("right", 200)
        for run in (left, right):
            run["ended_at"] = None
            run["is_active"] = True
            run["status"] = "active"
        with patch(
            "app.questlog_web.soulslike_intelligence._load_run",
            side_effect=[left, right],
        ):
            comparison, error = compare_owned_runs(
                None, 7, "left", "right",
            )

        self.assertIsNone(comparison)
        self.assertEqual(error, "both_runs_active")

    def test_zero_baseline_does_not_invent_a_percentage(self):
        result = _delta("deaths", "Deaths", 0, 4, lower_is_better=True)

        self.assertIsNone(result["percent_change"])
        self.assertEqual(result["change"], 4.0)

    def test_missing_build_history_is_explained_not_substituted(self):
        with patch(
            "app.questlog_web.soulslike_intelligence._load_run",
            side_effect=[
                completed_run("one", 100),
                completed_run("two", 200),
            ],
        ):
            comparison, error = compare_owned_runs(None, 7, "one", "two")

        self.assertIsNone(error)
        self.assertFalse(comparison["build_comparison"]["available"])
        self.assertIn(
            "Current build data is never substituted",
            comparison["definitions"]["build_snapshot"],
        )

    def test_observed_attempt_definition_discloses_the_inference(self):
        source = INTELLIGENCE.read_text(encoding="utf-8")

        self.assertIn("Boss-attributed deaths plus one successful clear", source)
        self.assertIn("does not claim to see attempts", source)
        self.assertNotIn("openai", source.lower())

    def test_untouched_catalog_bosses_do_not_flood_the_comparison(self):
        earlier = completed_run("one", 100, bosses=1)
        newer = completed_run("two", 200, bosses=1)
        for run in (earlier, newer):
            run["bosses"][0]["defeated"] = False
            run["bosses"][0]["recorded_deaths"] = 0
            run["bosses"][0]["observed_attempts"] = 0
        with patch(
            "app.questlog_web.soulslike_intelligence._load_run",
            side_effect=[earlier, newer],
        ):
            comparison, error = compare_owned_runs(None, 7, "one", "two")

        self.assertIsNone(error)
        self.assertEqual(comparison["boss_matches"], [])

    def test_multi_run_direction_and_consistency_are_deterministic(self):
        result = _trend([12, 8, 6], lower_is_better=True)

        self.assertTrue(result["available"])
        self.assertEqual(result["direction"], "improving")
        self.assertEqual(result["change"], -6.0)
        self.assertEqual(result["average"], 8.7)
        self.assertGreater(result["standard_deviation"], 0)

    def test_trend_slope_preserves_runs_with_missing_telemetry(self):
        result = _trend([2, None, 4])

        self.assertEqual(result["samples"], 2)
        self.assertEqual(result["slope_per_run"], 1.0)

    def test_trend_contract_groups_repeat_bosses_and_build_coverage(self):
        runs = [
            completed_run("one", 100, deaths=10),
            completed_run("two", 200, deaths=5),
            completed_run("three", 300, deaths=4),
        ]
        runs[0]["bosses"][0]["recorded_deaths"] = 5
        runs[1]["bosses"][0]["recorded_deaths"] = 3
        runs[2]["bosses"][0]["recorded_deaths"] = 1
        query = MagicMock()
        query.scalars.return_value.all.return_value = ["three", "two", "one"]
        db = MagicMock()
        db.execute.return_value = query

        with patch(
            "app.questlog_web.soulslike_intelligence._load_run",
            side_effect=runs,
        ):
            result = owned_run_trends(db, 7, window=3)

        self.assertEqual(result["schema_version"], "soulslike.run-trends.v1")
        self.assertEqual(result["run_count"], 3)
        self.assertEqual(result["trends"]["deaths"]["direction"], "improving")
        self.assertTrue(result["repeat_bosses"])
        self.assertEqual(result["repeat_bosses"][0]["direction"], "improving")
        self.assertEqual(result["coverage"]["build_snapshot_runs"], 0)

    def test_stat_correlations_require_three_proven_varying_runs(self):
        runs = [
            completed_run("one", 100, deaths=12),
            completed_run("two", 200, deaths=8),
            completed_run("three", 300, deaths=4),
        ]
        for index, run in enumerate(runs):
            strength = 10 + index * 10
            run["build"] = {
                "archetype": "Vigor / Strength",
                "stats": {
                    "strength": strength,
                    "dexterity": 10,
                    "intelligence": 10,
                    "faith": 10,
                    "arcane": 10,
                },
            }
        query = MagicMock()
        query.scalars.return_value.all.return_value = ["three", "two", "one"]
        db = MagicMock()
        db.execute.return_value = query

        with patch(
            "app.questlog_web.soulslike_intelligence._load_run",
            side_effect=runs,
        ):
            result = owned_run_trends(db, 7, window=3)

        strength_deaths = next(
            item for item in result["stat_correlations"]
            if item["stat"] == "strength" and item["outcome"] == "deaths"
        )
        self.assertEqual(strength_deaths["sample_size"], 3)
        self.assertEqual(strength_deaths["coefficient"], -1.0)
        self.assertEqual(strength_deaths["association"], "favorable")
        self.assertIn("does not prove cause", result["definitions"]["correlation"])

    def test_two_runs_do_not_create_a_stat_correlation(self):
        runs = [
            completed_run("one", 100, deaths=12),
            completed_run("two", 200, deaths=4),
        ]
        for index, run in enumerate(runs):
            run["build"] = {
                "archetype": "Vigor / Strength",
                "stats": {"strength": 10 + index * 10},
            }
        query = MagicMock()
        query.scalars.return_value.all.return_value = ["two", "one"]
        db = MagicMock()
        db.execute.return_value = query

        with patch(
            "app.questlog_web.soulslike_intelligence._load_run",
            side_effect=runs,
        ):
            result = owned_run_trends(db, 7, window=2)

        self.assertEqual(result["stat_correlations"], [])

    def test_exact_build_version_separates_player_trend_from_build_change(self):
        runs = [
            completed_run("one", 100, deaths=12),
            completed_run("two", 200, deaths=8),
            completed_run("three", 300, deaths=6),
        ]
        builds = [
            (1, "aaaaaa111111", 30),
            (1, "aaaaaa111111", 30),
            (2, "bbbbbb222222", 40),
        ]
        for run, (version, fingerprint, strength) in zip(runs, builds):
            run["build"] = {
                "build_id": 77,
                "snapshot_version": version,
                "snapshot_fingerprint": fingerprint,
                "name": "Bonk history",
                "level": 100,
                "class_name": "Vagabond",
                "rh1_name": "Greatsword",
                "lh1_name": "",
                "archetype": "Strength / Dexterity",
                "stats": {
                    "strength": strength,
                    "dexterity": 20,
                    "intelligence": 10,
                    "faith": 10,
                    "arcane": 10,
                },
            }
        runs[0]["build_segments"] = [
            revision_segment(runs[0], runs[0]["build"], segment_id=1, deaths=12),
        ]
        runs[1]["build_segments"] = [
            revision_segment(runs[1], runs[1]["build"], segment_id=2, deaths=8),
            revision_segment(runs[1], runs[2]["build"], segment_id=3, deaths=6),
        ]

        result = _build_version_performance(runs)

        self.assertEqual(result["version_count"], 2)
        self.assertEqual(result["comparable_version_count"], 1)
        self.assertEqual(result["versions"][0]["signal"], "improving")
        self.assertEqual(result["conclusion"]["status"], "improving")
        self.assertEqual(result["transitions"][0]["death_change"], -2)
        self.assertEqual(
            result["transitions"][0]["story"]["title"],
            "You did better with Version 2",
        )
        self.assertTrue(any(
            point["label"] == "Death rate"
            for point in result["transitions"][0]["story"]["points"]
        ))
        self.assertTrue(any(
            change["field"] == "strength"
            for change in result["transitions"][0]["changes"]
        ))
        self.assertIn(
            "does not prove the build caused it",
            result["transitions"][0]["summary"],
        )

    def test_unversioned_snapshots_group_only_when_payload_is_exact(self):
        runs = [
            completed_run("one", 100),
            completed_run("two", 200),
            completed_run("three", 300),
        ]
        for run, fingerprint in zip(runs, ("same", "same", "different")):
            run["build"] = {
                "build_id": 77,
                "snapshot_version": None,
                "snapshot_fingerprint": fingerprint,
                "name": "Captured build",
                "stats": {},
                "archetype": "",
            }
            run["build_segments"] = [revision_segment(
                run, run["build"], segment_id=run["started_at"], deaths=5,
            )]

        result = _build_version_performance(runs)

        self.assertEqual(result["version_count"], 2)
        self.assertEqual(result["comparable_version_count"], 1)
        self.assertNotIn("Captured setup", result["versions"][0]["version_label"])
        self.assertIn("starting setup", result["versions"][0]["version_label"])

    def test_captured_revision_without_metrics_is_not_called_mixed(self):
        run = completed_run("active", 100)
        run["ended_at"] = None
        run["is_active"] = True
        builds = [
            {
                "build_id": 77,
                "snapshot_version": 1,
                "snapshot_fingerprint": "before",
                "name": "Radahn Fantasy",
                "rh1_name": "Fury of Azash",
                "stats": {},
            },
            {
                "build_id": 77,
                "snapshot_version": 2,
                "snapshot_fingerprint": "after",
                "name": "Death Knight",
                "rh1_name": "Meteoric Ore Blade",
                "stats": {},
            },
        ]
        run["build_segments"] = [
            revision_segment(
                run, builds[0], segment_id=1, deaths=0, tracked=3600, bosses=0,
            ),
            revision_segment(
                run, builds[1], segment_id=2, deaths=0, tracked=3600, bosses=0,
            ),
        ]
        for segment in run["build_segments"]:
            for metric in (
                "deaths_per_tracked_hour",
                "recorded_deaths_per_clear",
                "average_observed_attempts_per_clear",
                "bosses_per_tracked_hour",
            ):
                segment["metrics"][metric] = None

        result = _build_version_performance([run])

        self.assertEqual(len(result["transitions"]), 1)
        self.assertEqual(result["transitions"][0]["direction"], "insufficient")
        self.assertEqual(result["conclusion"]["status"], "insufficient")
        self.assertEqual(
            result["conclusion"]["title"],
            "The latest revision is too early to judge",
        )

    def test_brief_revision_is_not_compared_to_long_history(self):
        run = completed_run("active", 100)
        before = {
            "build_id": 77,
            "snapshot_version": 1,
            "snapshot_fingerprint": "before",
            "name": "Long-running build",
            "stats": {},
        }
        after = {
            "build_id": 77,
            "snapshot_version": 2,
            "snapshot_fingerprint": "after",
            "name": "New test build",
            "stats": {},
        }
        run["build_segments"] = [
            revision_segment(
                run, before, segment_id=1, deaths=100, tracked=36000, bosses=5,
            ),
            revision_segment(
                run, after, segment_id=2, deaths=0, tracked=17 * 60, bosses=0,
            ),
        ]

        result = _build_version_performance([run])

        self.assertEqual(result["transitions"][0]["direction"], "insufficient")
        self.assertFalse(
            result["transitions"][0]["comparison_evidence_ready"]
        )
        self.assertEqual(result["conclusion"]["status"], "insufficient")
        self.assertEqual(result["played_version_count"], 2)
        self.assertEqual(result["unplayed_version_count"], 0)

    def test_boss_evidence_stays_on_each_side_of_the_respec(self):
        before = {
            "bosses": [{
                "identity": "key:margit",
                "name": "Margit",
                "recorded_deaths": 7,
                "cleared": False,
            }]
        }
        after = {
            "bosses": [{
                "identity": "key:margit",
                "name": "Margit",
                "recorded_deaths": 2,
                "cleared": True,
            }]
        }

        outcomes = _revision_boss_outcomes(before, after)

        self.assertEqual(outcomes[0]["before_deaths"], 7)
        self.assertEqual(outcomes[0]["after_deaths"], 2)
        self.assertTrue(outcomes[0]["cleared_after"])
        self.assertEqual(outcomes[0]["signal"], "cleared_after_respec")

    def test_version_transition_does_not_bridge_a_run_with_missing_build_evidence(self):
        runs = [
            completed_run("one", 100),
            completed_run("unknown", 200),
            completed_run("three", 300),
        ]
        for run, version in ((runs[0], 1), (runs[2], 2)):
            run["build"] = {
                "build_id": 77,
                "snapshot_version": version,
                "snapshot_fingerprint": f"version-{version}",
                "name": "Build",
                "stats": {},
                "archetype": "",
            }
            run["build_segments"] = [revision_segment(
                run, run["build"], segment_id=version, deaths=5,
            )]

        result = _build_version_performance(runs)

        self.assertEqual(result["version_count"], 2)
        self.assertEqual(result["transitions"], [])


class Phase6ComparisonSurfaceTests(SimpleTestCase):
    def test_build_intelligence_route_is_owner_api(self):
        api_path = reverse(
            "api_sl_build_intelligence", kwargs={"build_id": 77}
        )

        self.assertEqual(
            api_path,
            "/api/v1/intelligence/soulslike/builds/77/compare/",
        )
        self.assertIs(resolve(api_path).func, views_pages.api_sl_build_intelligence)

    def test_builder_puts_revision_comparison_beside_history(self):
        source = (TEMPLATES / "soulslike_builder.html").read_text(
            encoding="utf-8"
        )

        history_at = source.index('id="build-history-button"')
        intelligence_at = source.index('id="build-intelligence-button"')
        save_at = source.index('data-builder-action="save-build"')
        self.assertLess(history_at, intelligence_at)
        self.assertLess(intelligence_at, save_at)
        self.assertIn('id="build-intelligence-panel"', source)
        self.assertIn("soulslike.build-comparison.v1", Path(
            ROOT / "questlog_web/views_pages.py"
        ).read_text(encoding="utf-8"))
        self.assertIn("without ending your run", source)

    def test_build_performance_filters_to_exact_revision_pair(self):
        trends = {
            "build_version_performance": {
                "versions": [
                    {"build_id": 77, "version_key": "version:1"},
                    {"build_id": 77, "version_key": "version:2"},
                    {"build_id": 88, "version_key": "version:2"},
                ],
                "transitions": [
                    {
                        "build_id": 77,
                        "from_version_key": "version:1",
                        "to_version_key": "version:2",
                        "direction": "better",
                    },
                    {
                        "build_id": 88,
                        "from_version_key": "version:1",
                        "to_version_key": "version:2",
                        "direction": "worse",
                    },
                ],
            }
        }

        result = _sl_build_intelligence_performance(trends, 77, 1, 2)

        self.assertEqual(result["status"], "better")
        self.assertTrue(result["has_head_to_head_evidence"])
        self.assertEqual(len(result["versions"]), 2)
        self.assertEqual(len(result["transitions"]), 1)

    def test_build_performance_explains_when_only_newer_revision_was_played(self):
        trends = {
            "build_version_performance": {
                "versions": [
                    {
                        "build_id": 77,
                        "version_key": "version:3",
                        "tracked_play_seconds": 0,
                        "total_deaths": 0,
                        "bosses_defeated": 0,
                        "has_recorded_activity": False,
                    },
                    {
                        "build_id": 77,
                        "version_key": "version:4",
                        "tracked_play_seconds": 16773,
                        "total_deaths": 62,
                        "bosses_defeated": 1,
                        "last_used_at": 1786940002,
                        "has_recorded_activity": True,
                    },
                ],
                "transitions": [{
                    "build_id": 77,
                    "from_version_key": "version:3",
                    "to_version_key": "version:4",
                    "direction": "insufficient",
                }],
            }
        }

        result = _sl_build_intelligence_performance(trends, 77, 3, 4)

        self.assertEqual(result["status"], "insufficient")
        self.assertIn("Version 4 has play data", result["title"])
        self.assertFalse(result["usage"]["left"]["has_recorded_activity"])
        self.assertEqual(result["usage"]["right"]["tracked_play_seconds"], 16773)
        self.assertEqual(result["usage"]["right"]["last_used_at"], 1786940002)
        self.assertFalse(result["has_head_to_head_evidence"])
        self.assertTrue(result["has_direct_revision_transition"])

    def test_build_performance_compares_used_nonadjacent_revisions(self):
        trends = {
            "build_version_performance": {
                "versions": [
                    {
                        "build_id": 77,
                        "version_key": "version:2",
                        "tracked_play_seconds": 3600,
                        "total_deaths": 10,
                        "bosses_defeated": 1,
                        "average_deaths_per_tracked_hour": 10.0,
                        "average_deaths_per_clear": 10.0,
                        "average_bosses_per_tracked_hour": 1.0,
                        "has_recorded_activity": True,
                    },
                    {
                        "build_id": 77,
                        "version_key": "version:4",
                        "tracked_play_seconds": 7200,
                        "total_deaths": 8,
                        "bosses_defeated": 2,
                        "average_deaths_per_tracked_hour": 4.0,
                        "average_deaths_per_clear": 4.0,
                        "average_bosses_per_tracked_hour": 1.0,
                        "has_recorded_activity": True,
                    },
                ],
                "transitions": [],
            }
        }

        result = _sl_build_intelligence_performance(trends, 77, 2, 4)

        self.assertEqual(result["status"], "better")
        self.assertEqual(len(result["metric_changes"]), 3)
        self.assertTrue(result["has_head_to_head_evidence"])
        self.assertFalse(result["has_direct_revision_transition"])

    def test_versioned_api_and_member_page_routes_resolve(self):
        api_path = reverse("api_sl_run_comparison")
        page_path = reverse(
            "questlog_web_sl_run_comparison", kwargs={"token": "run-one"}
        )

        self.assertEqual(
            api_path, "/api/v1/intelligence/soulslike/runs/compare/"
        )
        self.assertIs(resolve(api_path).func, views_soulslike.api_sl_run_comparison)
        self.assertEqual(
            page_path, "/soulslike/intelligence/compare/run-one/"
        )
        self.assertIs(resolve(page_path).func, views_soulslike.sl_run_comparison)

    def test_trend_api_and_dashboard_routes_resolve(self):
        api_path = reverse("api_sl_run_trends")
        page_path = reverse("questlog_web_sl_intelligence")

        self.assertEqual(
            api_path, "/api/v1/intelligence/soulslike/runs/trends/"
        )
        self.assertIs(resolve(api_path).func, views_soulslike.api_sl_run_trends)
        self.assertEqual(page_path, "/soulslike/intelligence/")
        self.assertIs(resolve(page_path).func, views_soulslike.sl_intelligence)

    def test_comparison_query_is_owner_scoped_and_allows_live_checkpoint(self):
        source = INTELLIGENCE.read_text(encoding="utf-8")

        self.assertIn("AND user_id=:user_id", source)
        self.assertIn('"is_active": row.get("ended_at") is None', source)
        self.assertIn("COALESCE(is_archived, 0) != 2", source)

    def test_completed_runs_expose_compare_action(self):
        detail = (TEMPLATES / "sl_run_detail.html").read_text(encoding="utf-8")
        card = (
            TEMPLATES / "partials/sl_personal_run_card.html"
        ).read_text(encoding="utf-8")

        self.assertIn("/soulslike/intelligence/compare/{{ token }}/", detail)
        self.assertIn("/soulslike/intelligence/compare/{{ run.token }}/", card)
        self.assertIn("QuestLog Intelligence", (
            TEMPLATES / "sl_run_comparison.html"
        ).read_text(encoding="utf-8"))

    def test_run_detail_actions_wrap_without_overlapping_the_title(self):
        detail = (TEMPLATES / "sl_run_detail.html").read_text(encoding="utf-8")

        self.assertIn(
            'class="mb-4"',
            detail,
        )
        self.assertIn(
            "mt-3 flex w-full flex-wrap items-center gap-2",
            detail,
        )
        self.assertIn('aria-label="Run actions"', detail)
        self.assertIn("flex max-w-full items-start gap-2", detail)
        self.assertIn("whitespace-nowrap", detail)
        self.assertIn("linked_build_action.url", detail)
        self.assertIn("linked_build_action.label", detail)

    def test_linked_run_build_uses_owner_and_community_paths(self):
        db = MagicMock()
        db.execute.return_value.mappings.return_value.first.return_value = {
            "share_token": "shared-build",
            "is_public": 1,
        }

        owner = views_soulslike._linked_run_build_action(
            db,
            build_id=9,
            owner_user_id=7,
            game="elden_ring",
            game_mode="err",
            is_owner=True,
        )
        viewer = views_soulslike._linked_run_build_action(
            db,
            build_id=9,
            owner_user_id=7,
            game="elden_ring",
            game_mode="err",
            is_owner=False,
        )

        self.assertEqual(owner["label"], "Open Build")
        self.assertEqual(
            owner["url"],
            "/soulslike/builder/?load=shared-build&game=err",
        )
        self.assertEqual(viewer["label"], "View Community Build")
        self.assertEqual(
            viewer["url"],
            "/soulslike/builder/?view=shared-build&game=err#build-community",
        )

    def test_private_linked_build_is_not_exposed_to_run_viewer(self):
        db = MagicMock()
        db.execute.return_value.mappings.return_value.first.return_value = {
            "share_token": "private-build",
            "is_public": 0,
        }

        action = views_soulslike._linked_run_build_action(
            db,
            build_id=9,
            owner_user_id=7,
            game="elden_ring",
            game_mode="vanilla",
            is_owner=False,
        )

        self.assertIsNone(action)

    def test_api_requires_the_signed_in_owner(self):
        source = VIEWS.read_text(encoding="utf-8")
        start = source.index("def api_sl_run_comparison(request):")
        end = source.index("def sl_run_comparison(request, token):", start)
        api = source[start:end]

        self.assertIn("request.web_user.id", api)
        self.assertIn("compare_owned_runs", api)

    def test_intelligence_dashboard_exposes_longitudinal_sections(self):
        source = (TEMPLATES / "sl_intelligence.html").read_text(
            encoding="utf-8"
        )

        self.assertIn("Are you actually getting better?", source)
        self.assertIn("Deaths by run", source)
        self.assertIn("Repeat encounters", source)
        self.assertIn("Build cohorts", source)
        self.assertIn("Deaths per boss clear", source)
        self.assertIn("Boss clears per tracked hour", source)
        self.assertIn("Observed attempts per major clear", source)
        self.assertIn("Early correlations", source)
        self.assertIn("Build revision timeline", source)
        self.assertIn("What changed, and did you play it?", source)
        self.assertIn("Journey against journey", source)
        self.assertIn("Revision against revision", source)
        self.assertIn('view=journey#run-progress', source)
        self.assertIn('view=revisions#build-revisions', source)
        self.assertIn('id="build-revisions"', source)
        self.assertIn('selected_intelligence_view', source)
        self.assertIn('Boss activity around this change', source)
        self.assertIn('The story', source)
        self.assertIn('Compare full loadouts', source)
        self.assertIn('sl_build_revision_spec.html', source)
        self.assertIn("associations, not causes", source)
        self.assertIn("Coverage check", source)
        self.assertIn("death_chart_points", source)

    def test_intelligence_defaults_to_the_active_or_latest_game_mode(self):
        source = VIEWS.read_text(encoding="utf-8")
        start = source.index("def sl_intelligence(request):")
        end = source.index("# ── OBS Overlays", start)
        view = source[start:end]

        self.assertIn("requested_game == 'nrftw'", view)
        self.assertIn("requested_game == 'mortal_shell_2'", view)
        self.assertIn(
            "game IN ('elden_ring', 'nrftw', 'mortal_shell_2', 'crimson_desert')", view,
        )
        self.assertIn("CASE WHEN ended_at IS NULL THEN 0 ELSE 1 END", view)
        self.assertIn("preferred.get('resolved_mode')", view)
        self.assertIn("intelligence_view", view)
        self.assertIn("include_revision_detail", view)


class Phase6RunBuildSnapshotTests(SimpleTestCase):
    def test_missing_combat_stats_are_not_invented_for_analysis(self):
        with patch(
            "app.questlog_web.soulslike_intelligence.snapshot_detail",
            return_value={
                "name": "Old build",
                "description": "",
                "level": 1,
                "class_name": "",
                "rh1_name": "",
                "lh1_name": "",
                "stats": [],
            },
        ):
            result = _present_build_snapshot(
                None, {"name": "Old build"}, version=1, captured_at=100,
            )

        self.assertEqual(result["archetype"], "")
        self.assertIsNone(result["stats"]["strength"])

    def test_run_snapshot_schema_is_immutable_and_session_scoped(self):
        self.assertIn("CREATE TABLE IF NOT EXISTS sl_run_build_snapshots", DDL)
        self.assertIn("PRIMARY KEY (session_id)", DDL)
        self.assertIn("payload_json LONGTEXT NOT NULL", DDL)
        self.assertNotIn("ON UPDATE", DDL)

    def test_run_revision_segment_schema_keeps_counter_boundaries(self):
        self.assertIn("CREATE TABLE IF NOT EXISTS sl_run_build_segments", SEGMENT_DDL)
        self.assertIn("death_count_start", SEGMENT_DDL)
        self.assertIn("listener_seconds_end", SEGMENT_DDL)
        self.assertIn("bosses_defeated_end", SEGMENT_DDL)

    def test_web_and_desktop_creation_pin_the_build(self):
        source = VIEWS.read_text(encoding="utf-8")

        self.assertEqual(source.count("capture_run_build_snapshot("), 3)
        self.assertIn("captured_at=now", source)

    def test_backfill_uses_only_history_that_predates_run(self):
        source = (
            ROOT / "questlog_web/soulslike_run_snapshots.py"
        ).read_text(encoding="utf-8")

        self.assertIn("created_at<=:started_at", source)
        self.assertIn("capture_source, captured_at", source)
        self.assertIn("'history_backfill'", source)
        self.assertNotIn("SELECT * FROM sl_er_builds", source[
            source.index("def backfill_proven_run_snapshots"):])
