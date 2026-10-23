from types import SimpleNamespace
from unittest.mock import MagicMock

from django.test import SimpleTestCase

from app.questlog_web.legacy_history import (
    archive_legacy_history_source,
    legacy_history_for_user,
    record_legacy_history,
    remove_legacy_history_source,
)
from app.questlog_web.legacy_history_schema import DDL


class LegacyHistoryContractTests(SimpleTestCase):
    def test_record_uses_stable_evidence_upsert_without_awarding_points(self):
        db = MagicMock()

        record_legacy_history(
            db,
            user_id=7,
            record_type="run",
            source_type="soulslike_run",
            source_id="abc123",
            title="The build that finally worked",
            occurred_at=1_786_737_600,
            game_name="Elden Ring",
            is_public=True,
        )

        statement, params = db.execute.call_args.args
        sql = str(statement)
        self.assertIn("ON DUPLICATE KEY UPDATE", sql)
        self.assertIn("occurred_at=VALUES(occurred_at)", sql)
        self.assertEqual(params["source_id"], "abc123")
        self.assertEqual(params["legacy_points"], 0)
        self.assertNotIn("web_legacy_events", sql)
        self.assertNotIn("web_users", sql)

    def test_unknown_record_type_is_rejected(self):
        with self.assertRaises(ValueError):
            record_legacy_history(
                MagicMock(), user_id=1, record_type="likes",
                source_type="post", source_id="1", title="Nope",
                occurred_at=1,
            )

    def test_profile_history_is_human_readable(self):
        db = MagicMock()
        db.begin_nested.return_value.__enter__.return_value = None
        db.execute.return_value.fetchall.return_value = [
            (
                "lfg", "Led Friday Night Raid", "We finally cleared it.",
                "Final Fantasy XIV", "", "/lfg/abc123/", 0,
                1_786_737_600, 1, "lfg_group",
            )
        ]

        result = legacy_history_for_user(db, 7)

        self.assertEqual(result["total"], 1)
        self.assertEqual(result["items"][0]["label"], "Group completed")
        self.assertEqual(result["items"][0]["title"], "Led Friday Night Raid")
        self.assertEqual(result["items"][0]["url"], "/lfg/abc123/")

    def test_schema_has_one_receipt_per_user_and_evidence(self):
        self.assertIn(
            "UNIQUE KEY uq_web_legacy_record_evidence (user_id, source_type, source_id)",
            DDL,
        )
        self.assertIn("idx_web_legacy_record_profile", DDL)

    def test_cancelled_activity_receipt_can_be_removed_without_touching_ledgers(self):
        db = MagicMock()
        db.execute.return_value.rowcount = 1

        removed = remove_legacy_history_source(
            db,
            user_id=7,
            source_type="community_event",
            source_id="63",
        )

        statement, params = db.execute.call_args.args
        sql = str(statement)
        self.assertEqual(removed, 1)
        self.assertIn("DELETE FROM web_legacy_records", sql)
        self.assertNotIn("web_legacy_events", sql)
        self.assertEqual(params["source_id"], "63")

    def test_deleted_source_keeps_private_snapshot_without_broken_link(self):
        db = MagicMock()
        db.execute.return_value.rowcount = 1

        archived = archive_legacy_history_source(
            db,
            user_id=7,
            source_type="soulslike_build",
            source_id="err:12",
        )

        statement, params = db.execute.call_args.args
        sql = str(statement)
        self.assertEqual(archived, 1)
        self.assertIn("SET is_public=0, record_url=NULL", sql)
        self.assertEqual(params["source_id"], "err:12")


class LegacyHistoryLifecycleHookTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        app_root = __import__("pathlib").Path(__file__).resolve().parent
        cls.discovery = (
            app_root / "discovery_library" / "views_discovery.py"
        ).read_text(encoding="utf-8")
        cls.pages = (
            app_root / "questlog_web" / "views_pages.py"
        ).read_text(encoding="utf-8")

    def test_event_edit_and_cancel_refresh_or_remove_receipt(self):
        self.assertIn("_record_community_event_legacy(db, community, event)", self.discovery)
        self.assertIn("source_type='community_event'", self.discovery)
        self.assertIn("remove_legacy_history_source", self.discovery)

    def test_build_delete_archives_receipt_on_web_and_desktop(self):
        self.assertEqual(self.pages.count("archive_legacy_history_source("), 2)
        self.assertIn("source_id=f'{game}:{bid}'", self.pages)
