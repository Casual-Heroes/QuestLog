import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import RequestFactory, SimpleTestCase, override_settings

from app.questlog_web.soulslike_route_studio import (
    DDL,
    GAME_RELEASES,
    normalize_source_domain,
    seed_paired_pilot,
    validate_game_release,
)


class _ScalarResult:
    def __init__(self, value=None):
        self.value = value

    def scalar(self):
        return self.value


class _PilotDb:
    def __init__(self):
        self.jobs = {}

    def execute(self, statement, params=None):
        sql = str(statement)
        params = params or {}
        key = (params.get("game_key"), params.get("game_release"), params.get("title"))
        if "SELECT public_id FROM sl_route_research_jobs" in sql:
            return _ScalarResult(self.jobs.get(key))
        if "INSERT INTO sl_route_research_jobs" in sql:
            self.jobs[key] = params["public_id"]
        return _ScalarResult()


class RouteStudioContractTests(SimpleTestCase):
    def test_supported_games_are_separate_version_pinned_lanes(self):
        self.assertEqual(GAME_RELEASES, {"elden_ring": "1.17", "err": "2.3.4.1"})
        self.assertEqual(validate_game_release("elden_ring", "1.17"), ("elden_ring", "1.17"))
        self.assertEqual(validate_game_release("err", "2.3.4.1"), ("err", "2.3.4.1"))

    def test_cross_game_or_unknown_release_is_rejected(self):
        for game, release in (("elden_ring", "2.3.4.1"), ("err", "1.17"), ("other", "1")):
            with self.subTest(game=game, release=release), self.assertRaises(ValueError):
                validate_game_release(game, release)

    def test_private_source_targets_are_rejected(self):
        for value in ("localhost", "127.0.0.1", "10.0.0.4", "http://169.254.169.254/latest/meta-data", "source.local"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalize_source_domain(value)

    def test_source_domain_is_reduced_to_public_hostname(self):
        self.assertEqual(normalize_source_domain("HTTPS://WWW.Reddit.com/r/Eldenring"), "www.reddit.com")

    def test_schema_has_disabled_research_defaults_and_review_tables(self):
        schema = "\n".join(DDL)
        self.assertIn("external_access_enabled TINYINT(1) NOT NULL DEFAULT 0", schema)
        self.assertIn("model_access_enabled TINYINT(1) NOT NULL DEFAULT 0", schema)
        self.assertIn("publication_state VARCHAR(24) NOT NULL DEFAULT 'draft'", schema)
        self.assertIn("CREATE TABLE IF NOT EXISTS sl_route_reviews", schema)
        self.assertIn("CREATE TABLE IF NOT EXISTS sl_route_audit_events", schema)
        self.assertIn("CONSTRAINT chk_sl_route_job_lane CHECK", schema)
        self.assertIn("CONSTRAINT fk_sl_route_claim_job FOREIGN KEY", schema)
        self.assertIn("game_key VARCHAR(32) NOT NULL", schema)
        self.assertIn("game_release VARCHAR(64) NOT NULL", schema)

    def test_paired_pilot_seed_is_idempotent_and_creates_both_lanes(self):
        database = _PilotDb()
        with patch("app.questlog_web.soulslike_route_studio._append_audit"):
            created = seed_paired_pilot(database, owner_id=1)
            repeated = seed_paired_pilot(database, owner_id=1)
        self.assertEqual(len(created), 2)
        self.assertEqual(repeated, ())
        self.assertEqual({key[0] for key in database.jobs}, {"elden_ring", "err"})

    def test_route_studio_api_requires_admin_authentication(self):
        from app.questlog_web.views_route_studio import api_route_source_create

        request = RequestFactory().post(
            "/api/admin/route-studio/sources/",
            data="{}",
            content_type="application/json",
            HTTP_ACCEPT="application/json",
        )
        request.user = SimpleNamespace(is_authenticated=False, is_superuser=False)
        with patch("app.questlog_web.helpers.get_web_user", return_value=None):
            response = api_route_source_create(request)
        self.assertEqual(response.status_code, 401)

    @override_settings(QUESTLOG_ENVIRONMENT="production")
    def test_schema_installer_refuses_production(self):
        with self.assertRaisesRegex(CommandError, "staging-only"):
            call_command(
                "ensure_soulslike_route_studio",
                confirm="INSTALL-ER-ERR-ROUTE-STUDIO-STAGING",
            )

    @override_settings(QUESTLOG_ENVIRONMENT="staging")
    def test_schema_installer_refuses_wrong_database(self):
        class WrongDatabase:
            def execute(self, statement):
                return _ScalarResult("warden")

        @contextmanager
        def fake_session():
            yield WrongDatabase()

        with patch(
            "app.management.commands.ensure_soulslike_route_studio.get_db_session",
            fake_session,
        ), self.assertRaisesRegex(CommandError, "expected 'warden_staging'"):
            call_command(
                "ensure_soulslike_route_studio",
                confirm="INSTALL-ER-ERR-ROUTE-STUDIO-STAGING",
            )


if __name__ == "__main__":
    unittest.main()
