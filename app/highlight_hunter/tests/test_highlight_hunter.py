from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from app.highlight_hunter.core import (
    TRANSITIONS, authorize_cleanup, public_active_feed, public_clip, safe_playback_url, set_pin,
    transition_clip,
)
from app.highlight_hunter.schema import DDL
from app.highlight_hunter.views import api_highlight_clip_create


class Result:
    def __init__(self, row=None, rows=None, rowcount=1, scalar=None):
        self.row = row
        self.rows = rows or []
        self.rowcount = rowcount
        self.value = scalar

    def mappings(self):
        return self

    def first(self):
        return self.row

    def all(self):
        return self.rows

    def scalar(self):
        return self.value


class Database:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def execute(self, statement, values=None):
        self.calls.append((str(statement), values or {}))
        return self.results.pop(0) if self.results else Result()


def clip_row(state="captured", **values):
    row = {
        "id": 1, "public_id": "public_clip_1", "user_id": 7,
        "service_clip_id": "clip_one", "session_id": 2, "title": "Clip",
        "state": state, "approval_actor": None, "decided_at": None,
        "drive_file_id": None, "drive_size": None, "drive_checksum": None,
        "playback_url": None, "embed_url": None,
        "availability_checked_at": None, "available_at": None,
        "unavailable_reason": None,
    }
    row.update(values)
    return row


class HighlightSchemaTests(SimpleTestCase):
    def test_schema_has_session_clip_delivery_retention_and_uniqueness_contracts(self):
        schema = "\n".join(DDL)
        for table in (
            "creator_highlight_sessions", "creator_highlight_clips",
            "creator_highlight_deliveries", "creator_highlight_retention_audit",
        ):
            self.assertIn(table, schema)
        self.assertIn("uq_highlight_session_service", schema)
        self.assertIn("uq_highlight_session_active", schema)
        self.assertIn("active_slot TINYINT NULL DEFAULT 1", schema)
        self.assertIn("feed_limit TINYINT NOT NULL DEFAULT 5", schema)
        self.assertIn("uq_highlight_clip_service", schema)
        self.assertIn("uq_highlight_delivery", schema)
        self.assertIn("pinned TINYINT(1)", schema)
        self.assertIn("storage_expired_at", schema)
        self.assertIn("cleanup_token VARCHAR(64)", schema)

    def test_routes_are_canonical(self):
        self.assertEqual(reverse("questlog_web_highlight_review"), "/creator/highlights/")
        self.assertEqual(reverse("questlog_web_highlight_clip", args=["abc"]), "/clips/abc/")
        self.assertEqual(reverse("questlog_web_api_highlight_clip_create"), "/api/v1/highlights/clips/")
        self.assertEqual(
            reverse("questlog_web_api_public_creator_highlights", args=["Ryven"]),
            "/api/creators/Ryven/highlights/",
        )
        self.assertEqual(
            reverse("questlog_web_api_highlight_cleanup_authorize"),
            "/api/v1/highlights/cleanup-authorize/",
        )


class HighlightSecurityTests(SimpleTestCase):
    def test_only_canonical_google_drive_urls_are_public(self):
        self.assertEqual(
            safe_playback_url("https://drive.google.com/file/d/abc12345678/view"),
            "https://drive.google.com/file/d/abc12345678/view",
        )
        for value in (
            "http://drive.google.com/file/d/x/view",
            "https://drive.google.com.evil.example/file",
            "https://user@drive.google.com/file",
            "https:\\drive.google.com\\file",
            "https://drive.google.com/file with-space",
            "javascript:alert(1)",
        ):
            self.assertIsNone(safe_playback_url(value), value)

    def test_external_write_rejects_browser_session_auth(self):
        request = RequestFactory().post(
            "/api/v1/highlights/clips/", data="{}", content_type="application/json"
        )
        principal = SimpleNamespace(is_token=False)
        with patch("app.highlight_hunter.views.resolve_api_principal", return_value=principal):
            response = api_highlight_clip_create(request)
        self.assertEqual(response.status_code, 401)

    def test_cross_creator_pin_fails_closed(self):
        database = Database([Result(scalar=None), Result(rowcount=0)])
        with self.assertRaisesRegex(ValueError, "not found"):
            set_pin(database, 7, "clip_belonging_to_8", True)
        self.assertTrue(all(call[1]["uid"] == 7 for call in database.calls))


class HighlightLifecycleTests(SimpleTestCase):
    def test_cleanup_refuses_active_session_feed(self):
        row = {
            "id": 1, "pinned": 0, "state": "available", "storage_expired_at": None,
            "cleanup_token": None, "cleanup_action": None,
            "cleanup_expires_at": None, "session_status": "active",
        }
        database = Database([Result(row=row)])
        with self.assertRaisesRegex(ValueError, "Active-feed"):
            authorize_cleanup(database, 7, {
                "clip_id": "clip_one", "action": "trash",
                "ownership_verified": True, "folder_verified": True,
            })

    def test_cleanup_lease_blocks_concurrent_pin(self):
        database = Database([Result(scalar=9999999999)])
        with self.assertRaisesRegex(ValueError, "completing storage cleanup"):
            set_pin(database, 7, "public_clip_1", True)

    def test_transition_graph_has_no_rejected_or_expired_escape(self):
        self.assertEqual(TRANSITIONS["rejected"], set())
        self.assertEqual(TRANSITIONS["expired"], set())
        self.assertNotIn("available", TRANSITIONS["captured"])
        self.assertEqual(TRANSITIONS["captured"], {"approved", "rejected"})

    def test_upload_is_impossible_without_explicit_approval(self):
        database = Database([Result(row=clip_row("captured"))])
        with self.assertRaisesRegex(ValueError, "cannot move"):
            transition_clip(database, 7, "clip_one", {"state": "uploading"})
        self.assertEqual(len(database.calls), 1)

    def test_rejected_clip_cannot_be_revived(self):
        database = Database([Result(row=clip_row(
            "rejected", approval_actor="owner", decided_at=10,
        ))])
        with self.assertRaisesRegex(ValueError, "cannot move"):
            transition_clip(database, 7, "clip_one", {"state": "approved"})

    def test_available_requires_public_playback_confirmation(self):
        row = clip_row(
            "processing", approval_actor="owner", decided_at=10,
            drive_file_id="drive_file_12345", drive_size=100,
            drive_checksum="a" * 32,
        )
        database = Database([Result(row=row)])
        with self.assertRaisesRegex(ValueError, "playback confirmation"):
            transition_clip(database, 7, "clip_one", {
                "state": "available", "availability_checked_at": 100,
            })

    def test_available_enqueues_notifications_once(self):
        row = clip_row(
            "processing", approval_actor="owner", decided_at=10,
            drive_file_id="drive_file_12345", drive_size=100,
            drive_checksum="a" * 32,
        )
        database = Database([Result(row=row), Result(), Result(), Result()])
        result = transition_clip(database, 7, "clip_one", {
            "state": "available", "availability_checked_at": 100,
            "playback_confirmed": True,
        })
        self.assertEqual(result["state"], "available")
        inserts = [call for call in database.calls if "creator_highlight_deliveries" in call[0]]
        self.assertEqual(len(inserts), 2)
        self.assertEqual({call[1]["channel"] for call in inserts}, {"spark", "streamerbot"})

    def test_latest_five_is_active_playable_newest_first(self):
        rows = [{
            "public_id": f"clip_{index}", "title": "Clip", "duration_seconds": 30,
            "captured_at_ms": 100 - index, "state": "available",
            "playback_url": "https://drive.google.com/file/d/drive_file_12345/view",
            "embed_url": "https://drive.google.com/file/d/drive_file_12345/preview",
            "available_at": 1, "storage_expired_at": None,
            "session_public_id": "session", "session_title": "Live",
            "session_started_at_ms": 1,
        } for index in range(5)]
        database = Database([Result(rows=rows)])
        clips = public_active_feed(database, 7, 5)
        self.assertEqual(len(clips), 5)
        sql, values = database.calls[0]
        self.assertIn("s.status='active'", sql)
        self.assertIn("c.state='available'", sql)
        self.assertIn("ORDER BY c.captured_at_ms DESC,c.public_id DESC", sql)
        self.assertEqual(values["limit"], 5)
        self.assertNotIn("drive_file_id", clips[0])

    def test_expired_permalink_preserves_metadata_without_playback(self):
        row = clip_row(
            "expired", title="Preserved title",
            playback_url="https://drive.google.com/file/d/drive_file_12345/view",
            embed_url="https://drive.google.com/file/d/drive_file_12345/preview",
            storage_expired_at=100, session_public_id="session",
            session_title="Old stream", session_status="completed",
            session_started_at_ms=1,
        )
        database = Database([Result(row=row)])
        clip = public_clip(database, "public_clip_1")
        self.assertEqual(clip["title"], "Preserved title")
        self.assertFalse(clip["is_playable"])
        self.assertIn("c.state IN ('available','expired')", database.calls[0][0])


class HighlightTemplateTests(SimpleTestCase):
    def test_public_page_has_featured_feed_states_and_non_interrupting_poll(self):
        root = Path(__file__).resolve().parents[2]
        source = (
            root / "communities_social/templates/questlog_web/creator_public_profile.html"
        ).read_text()
        self.assertIn("Latest stream moments", source)
        self.assertIn("A new highlight is processing", source)
        self.assertIn("No playable highlights yet", source)
        self.assertIn("Highlight feed is offline", source)
        self.assertIn("New highlight available", source)
        self.assertIn("if (document.hidden) return", source)
        self.assertNotIn("location.reload()", source)

    def test_review_page_says_unapproved_video_stays_local(self):
        source = (
            Path(__file__).resolve().parents[1]
            / "templates/questlog_web/highlight_review_queue.html"
        ).read_text()
        self.assertIn("Unapproved video remains on your streaming computer", source)
        self.assertIn("Approval stays local", source)
