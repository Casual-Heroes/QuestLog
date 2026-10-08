from pathlib import Path

from django.test import SimpleTestCase
from django.urls import resolve, reverse

from app.questlog_web import views_soulslike
from app.questlog_web.soulslike_intelligence import _boss_wall_analysis


def _run(*, defeated=False):
    return {
        "token": "run-one",
        "build_name": "Radahn Fantasy",
        "game": "elden_ring",
        "game_mode": "err",
        "game_label": "Elden Ring Reforged",
        "is_active": not defeated,
        "focused_boss": "Margit",
        "focused_boss_key": "margit",
        "bosses": [{
            "identity": "key:margit",
            "boss_key": "margit",
            "name": "Margit",
            "region": "Limgrave",
            "tier": "great_enemy",
            "is_major": True,
            "defeated": defeated,
            "defeated_at": 500 if defeated else None,
            "recorded_deaths": 6,
            "observed_attempts": 7 if defeated else 6,
        }],
        "build_segments": [{
            "segment_id": 1,
            "starts_at": 100,
            "build": {
                "build_id": 9, "name": "Radahn Fantasy",
                "snapshot_version": 1, "rh1_name": "Meteoric Ore Blade",
            },
            "bosses": [{
                "identity": "key:margit", "name": "Margit",
                "recorded_deaths": 4, "cleared": False,
            }],
        }, {
            "segment_id": 2,
            "starts_at": 300,
            "build": {
                "build_id": 9, "name": "Death Knight",
                "snapshot_version": 2, "rh1_name": "Greatsword",
            },
            "bosses": [{
                "identity": "key:margit", "name": "Margit",
                "recorded_deaths": 2, "cleared": defeated,
            }],
        }],
    }


def _sessions():
    # Durable history is returned newest-first by the loader.
    return [{
        "id": "newer", "started_at": 300, "is_live": True,
        "bosses": [{
            "identity": "margit", "boss_key": "margit", "name": "Margit",
            "deaths": 2, "cleared": False, "observed_attempts": 2,
            "average_survival_seconds": 90,
            "average_survival_label": "1m 30s",
        }],
        "builds": [{"name": "Death Knight", "version": 2}],
    }, {
        "id": "older", "started_at": 100, "is_live": False,
        "bosses": [{
            "identity": "margit", "boss_key": "margit", "name": "Margit",
            "deaths": 4, "cleared": False, "observed_attempts": 4,
            "average_survival_seconds": 45,
            "average_survival_label": "45s",
        }],
        "builds": [{"name": "Radahn Fantasy", "version": 1}],
    }]


class SoulslikeBossWallTests(SimpleTestCase):
    def test_detects_a_real_wall_across_sessions(self):
        result = _boss_wall_analysis(_run(), _sessions())

        self.assertEqual(result["schema_version"], "soulslike.boss-wall.v1")
        self.assertEqual(result["wall_count"], 1)
        self.assertEqual(result["primary_wall"]["name"], "Margit")
        self.assertTrue(result["primary_wall"]["stuck"])
        self.assertEqual(result["primary_wall"]["confidence"], "strong")
        self.assertEqual(result["primary_wall"]["session_count"], 2)
        self.assertEqual(
            result["primary_wall"]["revision_evidence"][0]["signal"],
            "fewer_deaths",
        )

    def test_seventeen_deaths_in_one_session_is_a_major_wall(self):
        run = _run()
        run["bosses"][0]["recorded_deaths"] = 17
        run["bosses"][0]["observed_attempts"] = 17
        sessions = [_sessions()[0]]
        sessions[0]["bosses"][0]["deaths"] = 17
        sessions[0]["bosses"][0]["observed_attempts"] = 17

        result = _boss_wall_analysis(run, sessions)

        self.assertEqual(result["wall_count"], 1)
        self.assertEqual(result["primary_wall"]["severity"], "entrenched_wall")
        self.assertEqual(result["primary_wall"]["severity_label"], "Major wall")
        self.assertEqual(result["primary_wall"]["confidence"], "strong")

    def test_clear_becomes_a_breakthrough_not_an_active_wall(self):
        sessions = _sessions()
        sessions[0]["bosses"][0]["cleared"] = True
        result = _boss_wall_analysis(_run(defeated=True), sessions)

        self.assertEqual(result["wall_count"], 0)
        self.assertIsNone(result["primary_wall"])
        self.assertEqual(result["conclusion"]["status"], "breakthrough")
        self.assertEqual(
            result["conquered"][0]["revision_evidence"][0]["signal"],
            "cleared_after_revision",
        )

    def test_boss_wall_routes_and_member_surface_exist(self):
        api_path = reverse("api_sl_boss_walls")
        page_path = reverse(
            "questlog_web_sl_boss_wall_intelligence",
            kwargs={"token": "run-one"},
        )
        self.assertEqual(
            api_path, "/api/v1/intelligence/soulslike/boss-walls/",
        )
        self.assertIs(resolve(api_path).func, views_soulslike.api_sl_boss_walls)
        self.assertEqual(
            page_path, "/soulslike/intelligence/boss-walls/run-one/",
        )
        self.assertIs(
            resolve(page_path).func,
            views_soulslike.sl_boss_wall_intelligence,
        )
        templates = (
            Path(__file__).parent / "questlog_web/templates/questlog_web"
        )
        run_page = (templates / "sl_run_detail.html").read_text(encoding="utf-8")
        wall_page = (
            templates / "sl_boss_wall_intelligence.html"
        ).read_text(encoding="utf-8")
        self.assertIn("</i>Boss Walls", run_page)
        self.assertIn("What is stopping this run?", wall_page)
        self.assertIn("Across sessions", wall_page)
        self.assertIn("Across build revisions", wall_page)
        self.assertIn("Wall: 5 deaths", wall_page)
        self.assertIn("Major wall: 10 deaths", wall_page)
