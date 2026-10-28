from __future__ import annotations

import json
import os
import subprocess
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.http import Http404
from django.template import Engine, Context
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.highlight_hunter.core import (
    TRANSITIONS, authorize_cleanup, public_active_feed, public_clip, record_clip,
    remove_from_feed, safe_playback_url, set_pin, transition_clip, service_clip_page,
    record_retention_audit,
)
from app.highlight_hunter.schema import DDL
from app.highlight_hunter.privacy import (
    HIGHLIGHT_TABLES, HighlightDriveCleanupRequired, delete_highlight_data,
    export_highlight_data,
)
from app.highlight_hunter.views import (
    api_admin_highlight_remove, api_highlight_clip_create,
    api_public_creator_highlights, highlight_clip_page,
)
from app.communities_social.views_profile import api_privacy_delete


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

    def scalars(self):
        return self.rows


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
        self.assertEqual(
            reverse("questlog_web_api_highlight_remove", args=["abc"]),
            "/api/creator/highlights/abc/remove/",
        )
        self.assertEqual(
            reverse("questlog_web_api_admin_highlight_remove", args=["abc"]),
            "/api/admin/highlights/abc/remove/",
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
            "https://docs.google.com/forms/d/abc12345678/view",
            "https://drive.google.com/file/d/abc12345678/view?usp=sharing",
            "https://drive.google.com/file/d/abc12345678/preview#fragment",
            "https://drive.google.com/open?id=abc12345678",
            "https://drive.google.com:443/file/d/abc12345678/view",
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

    def test_non_finite_score_is_rejected(self):
        database = Database([Result(row={"id": 2})])
        with self.assertRaisesRegex(ValueError, "between 0 and 100"):
            record_clip(database, 7, {
                "clip_id": "clip_one", "session_id": "session_one",
                "captured_at_ms": 1, "duration_seconds": 30, "score": "nan",
            })

    def test_creator_takedown_is_owner_scoped(self):
        database = Database([Result(rowcount=1)])
        remove_from_feed(database, "public_clip_1", user_id=7)
        sql, values = database.calls[0]
        self.assertIn("feed_removed_at=COALESCE", sql)
        self.assertIn("AND user_id=:uid", sql)
        self.assertEqual(values["uid"], 7)

    def test_moderator_takedown_writes_admin_audit(self):
        request = RequestFactory().post(
            "/api/admin/highlights/public_clip_1/remove/",
            {"reason": "Viewer privacy request"},
        )
        request.web_user = SimpleNamespace(
            id=99, username="moderator", is_admin=False, is_mod=True,
        )
        context = MagicMock()
        context.__enter__.return_value = MagicMock()
        context.__exit__.return_value = False
        view = api_admin_highlight_remove
        while hasattr(view, "__wrapped__"):
            view = view.__wrapped__
        with patch("app.highlight_hunter.views.get_db_session", return_value=context), \
             patch("app.highlight_hunter.views.schema_available", return_value=True), \
             patch("app.highlight_hunter.views.remove_from_feed") as remove, \
             patch("app.highlight_hunter.views.log_admin_action") as audit:
            response = view(request, "public_clip_1")
        self.assertEqual(response.status_code, 200)
        remove.assert_called_once_with(context.__enter__.return_value, "public_clip_1")
        audit.assert_called_once_with(
            request,
            "remove_highlight_clip",
            target_type="highlight_clip",
            target_id="public_clip_1",
            details={
                "public_id": "public_clip_1",
                "reason": "Viewer privacy request",
            },
        )

    def test_moderator_takedown_survives_audit_failure(self):
        request = RequestFactory().post("/remove/")
        request.web_user = SimpleNamespace(
            id=99, username="moderator", is_admin=True, is_mod=False,
        )
        context = MagicMock()
        context.__enter__.return_value = MagicMock()
        context.__exit__.return_value = False
        view = api_admin_highlight_remove
        while hasattr(view, "__wrapped__"):
            view = view.__wrapped__
        with patch("app.highlight_hunter.views.get_db_session", return_value=context), \
             patch("app.highlight_hunter.views.schema_available", return_value=True), \
             patch("app.highlight_hunter.views.remove_from_feed") as remove, \
             patch("app.highlight_hunter.views.log_admin_action", side_effect=RuntimeError("down")):
            response = view(request, "public_clip_1")
        self.assertEqual(response.status_code, 200)
        remove.assert_called_once()


class HighlightLifecycleTests(SimpleTestCase):
    def test_missing_file_audit_expires_matching_removed_clip(self):
        row = {"id": 1, "pinned": False, "state": "available",
               "feed_removed_at": 123, "drive_file_id": "drive_file_12345"}
        payload = {"clip_id": "clip_one", "action": "missing", "outcome": "completed",
                   "drive_file_id": "drive_file_12345", "evidence": {"drive_file_missing": True}}
        db = Database([Result(row=row)])
        record_retention_audit(db, 7, payload)
        self.assertEqual(json.loads(db.calls[1][1]["evidence"]), {"drive_file_missing": True})
        self.assertIn("state='expired',storage_expired_at=:now", db.calls[2][0])
        self.assertEqual(db.calls[2][1]["uid"], 7)
        self.assertIn("drive_file_id=NULL,playback_url=NULL,embed_url=NULL", db.calls[3][0])
        self.assertIn("Check your Google Drive", db.calls[3][1]["reason"])
        for invalid in (None, dict(row, pinned=True), dict(row, feed_removed_at=None),
                        dict(row, drive_file_id="different_file")):
            db = Database([Result(row=invalid)])
            with self.assertRaises(ValueError):
                record_retention_audit(db, 7, payload)
            self.assertEqual(len(db.calls), 1)

    def test_missing_file_retry_after_server_commit_does_not_write_another_audit(self):
        row = {"id": 1, "pinned": False, "state": "expired", "storage_expired_at": 123,
               "feed_removed_at": 123, "drive_file_id": None}
        db = Database([Result(row=row), Result(scalar=9)])
        record_retention_audit(db, 7, {
            "clip_id": "clip_one", "action": "missing", "outcome": "completed",
            "drive_file_id": "drive_file_12345", "evidence": {"drive_file_missing": True},
        })
        self.assertEqual(len(db.calls), 2)
        self.assertTrue(all(sql.lstrip().startswith("SELECT") for sql, _ in db.calls))

    def test_removed_clip_cleanup_allows_active_session_but_preserves_pin(self):
        for pinned in (False, True):
            row = {"id": 1, "pinned": pinned, "state": "unavailable",
                   "feed_removed_at": 1, "session_status": "active"}
            db = Database([Result(row=row)])
            payload = {"clip_id": "clip_one", "action": "trash",
                       "ownership_verified": True, "folder_verified": True}
            if pinned:
                with self.assertRaises(ValueError):
                    authorize_cleanup(db, 7, payload)
            else:
                self.assertTrue(authorize_cleanup(db, 7, payload)["cleanup_token"])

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
        row = {
            "public_id": "public_clip_1", "title": "Preserved title",
            "duration_seconds": 30, "captured_at_ms": 1, "state": "expired",
            "playback_url": "https://drive.google.com/file/d/drive_file_12345/view",
            "embed_url": "https://drive.google.com/file/d/drive_file_12345/preview",
            "storage_expired_at": 100, "session_public_id": "session",
            "session_title": "Old stream", "session_status": "completed",
            "session_started_at_ms": 1, "creator_username": "owner",
        }
        database = Database([Result(row=row)])
        clip = public_clip(database, "public_clip_1")
        self.assertEqual(clip["title"], "Preserved title")
        self.assertFalse(clip["is_playable"])
        self.assertIn("c.state IN ('available','expired')", database.calls[0][0])
        self.assertIn("c.feed_removed_at IS NULL", database.calls[0][0])
        self.assertNotIn("SELECT c.*", database.calls[0][0])
        self.assertNotIn("user_id", clip)

    def test_removed_clip_permalink_returns_404(self):
        request = RequestFactory().get("/clips/public_clip_1/")
        request.web_user = None
        context = MagicMock()
        context.__enter__.return_value = MagicMock()
        context.__exit__.return_value = False
        with patch("app.highlight_hunter.views.get_db_session", return_value=context), \
             patch("app.highlight_hunter.views.schema_available", return_value=True), \
             patch("app.highlight_hunter.views.public_clip", return_value=None):
            with self.assertRaises(Http404):
                highlight_clip_page.__wrapped__(request, "public_clip_1")

    def test_public_feed_limit_accepts_three_and_rejects_text(self):
        bad = RequestFactory().get("/api/creators/owner/highlights/?limit=abc")
        bad.web_user = None
        self.assertEqual(api_public_creator_highlights.__wrapped__(bad, "owner").status_code, 400)

        request = RequestFactory().get("/api/creators/owner/highlights/?limit=3")
        request.web_user = None
        profile = SimpleNamespace(allow_discovery=True)
        user = SimpleNamespace(
            id=7, username="owner", is_banned=False, is_disabled=False,
            is_hidden=False, allow_discovery=True,
        )
        db = MagicMock()
        db.query.return_value.join.return_value.filter.return_value.first.return_value = (profile, user)
        context = MagicMock()
        context.__enter__.return_value = db
        context.__exit__.return_value = False
        feed = {"clips": [], "session": None, "processing": 0, "unavailable": 0}
        with patch("app.highlight_hunter.views.get_db_session", return_value=context), \
             patch("app.highlight_hunter.views.schema_available", return_value=True), \
             patch("app.highlight_hunter.views.public_feed_status", return_value=feed) as status:
            response = api_public_creator_highlights.__wrapped__(request, "owner")
        self.assertEqual(response.status_code, 200)
        status.assert_called_once_with(db, 7, 3)


class HighlightPrivacyTests(SimpleTestCase):
    def test_erasure_and_state_pagination_execute_on_sqlite(self):
        engine = create_engine("sqlite://")
        with engine.begin() as db:
            db.execute(text("""CREATE TABLE creator_highlight_sessions
                (id INTEGER,user_id INTEGER,status TEXT,updated_at INTEGER)"""))
            db.execute(text("""CREATE TABLE creator_highlight_clips
                (id INTEGER,user_id INTEGER,session_id INTEGER,title TEXT,state TEXT,
                 drive_file_id TEXT,playback_url TEXT,embed_url TEXT,drive_size INTEGER,
                 drive_checksum TEXT,storage_expired_at INTEGER,created_at INTEGER,
                 service_clip_id TEXT,pinned INTEGER,feed_removed_at INTEGER)"""))
            for table in ("creator_highlight_deliveries", "creator_highlight_retention_audit"):
                db.execute(text(f"CREATE TABLE {table} (user_id INTEGER)"))
                db.execute(text(f"INSERT INTO {table} VALUES (7),(8)"))
            db.execute(text("INSERT INTO creator_highlight_sessions VALUES (1,7,'active',1),(2,8,'completed',1)"))
            for i in range(1, 253):
                db.execute(text("""INSERT INTO creator_highlight_clips
                    (id,user_id,session_id,title,state,drive_file_id,created_at,service_clip_id,pinned)
                    VALUES (:id,:uid,1,'Clip','unavailable','drive_file_12345',1,:clip,0)"""),
                    {"id": i, "uid": 8 if i == 252 else 7, "clip": f"clip_{i}"})
            first, cursor = service_clip_page(db, 7)
            second, end = service_clip_page(db, 7, cursor)
            self.assertEqual(len(first), 250)
            self.assertEqual([row["id"] for row in second], [251])
            self.assertIsNone(end)
            with patch("app.highlight_hunter.privacy._available_tables", return_value=HIGHLIGHT_TABLES):
                with self.assertRaises(HighlightDriveCleanupRequired):
                    delete_highlight_data(db, 7)
                self.assertEqual(db.execute(text("SELECT COUNT(*) FROM creator_highlight_clips")).scalar(), 252)
                delete_highlight_data(db, 7, acknowledge_drive_files=True)
            for table in HIGHLIGHT_TABLES:
                self.assertEqual(db.execute(text(f"SELECT COUNT(*) FROM {table} WHERE user_id=7")).scalar(), 0)
                self.assertEqual(db.execute(text(f"SELECT COUNT(*) FROM {table} WHERE user_id=8")).scalar(), 1)
        engine.dispose()

    def test_account_deletion_uis_show_drive_count_and_confirm_anyway(self):
        for path, end, function, confirmation in (
            ("app/communities_social/templates/questlog_web/profile_edit.html",
             "async function uploadProfileBanner", "executeDelete", "DELETE"),
            ("app/communities_social/templates/questlog_web/profile.html",
             "})();", "window.executeDelete", "DELETE"),
            ("app/questlog_web/templates/questlog_web/settings.html",
             "</script>", "executeDeleteAccount", "{{ web_user.username }}"),
        ):
            source = Path(path).read_text()
            start = source.index("function confirmDriveFileErasure")
            javascript = source[start:source.index(end, start)]
            for consent in (False, True):
                harness = """
const assert = require('node:assert/strict');
const bodies = [];
const element = {value: CONFIRMATION, classList: {add(){},remove(){}}, focus(){}};
global.document = {getElementById(){return element;}};
global.window = {location:{}, confirm(message){
  assert.ok(message.includes('2 Drive files'));
  assert.ok(message.includes('https://drive.google.com/file/d/example/view'));
  return CONSENT;
}};
global.alert = () => {};
global.setTimeout = (callback) => callback();
global.csrfFetch = async (url, options) => {
  const body = JSON.parse(options.body); bodies.push(body);
  return body.acknowledge_drive_files
    ? {status:200,json:async()=>({success:true})}
    : {status:409,json:async()=>({code:'highlight_drive_cleanup_required',
        error:'Drive files remain',pending_drive_clips:2,
        pending_drive_files:[{name:'Clip',url:'https://drive.google.com/file/d/example/view'}]})};
};
""".replace("CONFIRMATION", json.dumps(confirmation)).replace("CONSENT", json.dumps(consent))
                harness += javascript
                harness += f"\n{function}().then(() => {{"
                harness += "assert.equal(bodies[0].acknowledge_drive_files,false);"
                harness += f"assert.equal(bodies.length,{2 if consent else 1});"
                if consent:
                    harness += "assert.equal(bodies[1].acknowledge_drive_files,true);assert.equal(window.location.href,'/');"
                harness += "}).catch(error=>{console.error(error);process.exitCode=1;});"
                result = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, path + result.stderr)

    def test_export_includes_all_four_highlight_tables(self):
        database = Database([
            Result(rows=list(HIGHLIGHT_TABLES)),
            Result(rows=[{"public_id": "session"}]),
            Result(rows=[{"public_id": "clip"}]),
            Result(rows=[{"channel": "spark"}]),
            Result(rows=[{"action": "trash"}]),
        ])
        exported = export_highlight_data(database, 7)
        self.assertEqual(set(exported), {"sessions", "clips", "deliveries", "retention_audit"})
        self.assertTrue(all(call[1].get("uid") == 7 for call in database.calls[1:]))

    def test_account_deletion_blocks_until_drive_cleanup_finishes(self):
        database = Database([
            Result(rows=list(HIGHLIGHT_TABLES)),
            Result(rows=[{
                "title": "Boss win", "state": "available",
                "drive_file_id": "abcdefghij12345",
                "playback_url": "https://drive.google.com/file/d/abcdefghij12345/view",
                "session_status": "completed", "session_updated_at": 100,
            }]),
        ])
        with self.assertRaises(HighlightDriveCleanupRequired) as blocked:
            delete_highlight_data(database, 7)
        self.assertEqual(blocked.exception.count, 1)
        self.assertEqual(blocked.exception.files[0]["name"], "Boss win")
        self.assertIn("drive.google.com", blocked.exception.files[0]["url"])
        self.assertEqual(len(database.calls), 2)

    def test_account_deletion_leaves_no_anonymous_drive_cleanup_row(self):
        database = Database([
            Result(rows=list(HIGHLIGHT_TABLES)), Result(rows=[]),
            Result(), Result(), Result(), Result(), Result(),
        ])
        self.assertEqual(delete_highlight_data(database, 7), 0)
        sql = "\n".join(call[0] for call in database.calls)
        for table in HIGHLIGHT_TABLES:
            self.assertIn(table, sql)
        self.assertNotIn("INSERT INTO creator_highlight_retention_audit", sql)
        self.assertNotIn("user_id=0", sql.replace(" ", ""))
        self.assertIn("SET drive_file_id=NULL,playback_url=NULL,embed_url=NULL", sql)

    def test_unavailable_and_stale_clips_require_acknowledgment_then_allow_erasure(self):
        now = 2_000_000
        pending = [
            {"title": "Unavailable", "state": "unavailable",
             "drive_file_id": "abcdefghij11111", "playback_url": None,
             "session_status": "completed", "session_updated_at": now},
            {"title": "Stale session", "state": "available",
             "drive_file_id": "abcdefghij22222", "playback_url": None,
             "session_status": "active", "session_updated_at": now - 86_401},
        ]
        database = Database([Result(rows=list(HIGHLIGHT_TABLES)), Result(rows=pending)])
        with self.assertRaises(HighlightDriveCleanupRequired):
            delete_highlight_data(database, 7)
        database = Database([Result(rows=list(HIGHLIGHT_TABLES)), Result(rows=pending)])
        self.assertEqual(delete_highlight_data(database, 7, acknowledge_drive_files=True), 0)
        sql = "\n".join(call[0] for call in database.calls)
        self.assertIn("drive_file_id=NULL", sql)
        self.assertIn("DELETE FROM creator_highlight_clips", sql)

    def test_acknowledgement_deletes_actionable_drive_references(self):
        pending = [{
            "title": "Still public", "state": "available",
            "drive_file_id": "abcdefghij33333", "playback_url": None,
            "session_status": "completed", "session_updated_at": 100,
        }]
        database = Database([Result(rows=list(HIGHLIGHT_TABLES)), Result(rows=pending)])
        self.assertEqual(
            delete_highlight_data(database, 7, acknowledge_drive_files=True), 0,
        )
        sql = "\n".join(call[0] for call in database.calls)
        self.assertIn("drive_file_id=NULL", sql)
        self.assertIn("DELETE FROM creator_highlight_sessions", sql)

    def test_delete_api_returns_actionable_drive_details(self):
        request = RequestFactory().post(
            "/api/privacy/delete/", data="{}", content_type="application/json",
        )
        request.web_user = SimpleNamespace(id=7)
        db = MagicMock()
        db.query.return_value.filter_by.return_value.first.return_value = SimpleNamespace(id=7)
        context = MagicMock()
        context.__enter__.return_value = db
        context.__exit__.return_value = False
        files = [{"name": "Boss win", "url": "https://drive.google.com/file/d/abcdefghij/view"}]
        view = api_privacy_delete
        while hasattr(view, "__wrapped__"):
            view = view.__wrapped__
        with patch("app.communities_social.views_profile.get_db_session", return_value=context), \
             patch("app.highlight_hunter.privacy.delete_highlight_data",
                   side_effect=HighlightDriveCleanupRequired(files)):
            response = view(request)
        self.assertEqual(response.status_code, 409)
        payload = json.loads(response.content)
        self.assertEqual(payload["pending_drive_clips"], 1)
        self.assertEqual(payload["pending_drive_files"], files)


@unittest.skipUnless(
    os.getenv("HIGHLIGHT_HUNTER_MYSQL_TEST_URL"),
    "Set HIGHLIGHT_HUNTER_MYSQL_TEST_URL to a dedicated *_test database",
)
class HighlightMySQLIntegrationTests(SimpleTestCase):
    def test_takedown_join_and_account_deletion_execute_on_mysql(self):
        url = os.environ["HIGHLIGHT_HUNTER_MYSQL_TEST_URL"]
        if not (make_url(url).database or "").endswith("_test"):
            self.skipTest("Refusing to modify a database not ending in _test")
        engine = create_engine(url)
        from app.highlight_hunter.schema import ensure_schema

        with engine.begin() as db:
            ensure_schema(db)
            for table in (
                "creator_highlight_deliveries", "creator_highlight_retention_audit",
                "creator_highlight_clips", "creator_highlight_sessions",
            ):
                db.execute(text(f"DELETE FROM {table} WHERE user_id=987654321"))
            db.execute(text("""
                INSERT INTO creator_highlight_sessions
                  (public_id,user_id,service_session_id,title,status,feed_limit,
                   started_at_ms,active_slot,created_at,updated_at)
                VALUES ('mysql_session',987654321,'mysql_session','Test','completed',5,
                        1,NULL,1,1)
            """))
            session_id = db.execute(text("""
                SELECT id FROM creator_highlight_sessions
                WHERE user_id=987654321 AND service_session_id='mysql_session'
            """)).scalar_one()
            db.execute(text("""
                INSERT INTO creator_highlight_clips
                  (public_id,user_id,session_id,service_clip_id,title,duration_seconds,
                   captured_at_ms,state,drive_file_id,storage_expired_at,created_at,updated_at)
                VALUES ('mysql_clip',987654321,:session,'mysql_clip','Test',30,1,
                        'expired','drive_file_12345',1,1,1)
            """), {"session": session_id})
            clip_id = db.execute(text("""
                SELECT id FROM creator_highlight_clips
                WHERE user_id=987654321 AND service_clip_id='mysql_clip'
            """)).scalar_one()
            db.execute(text("""
                INSERT INTO creator_highlight_deliveries
                  (user_id,clip_id,channel,idempotency_key,state,attempts,created_at,updated_at)
                VALUES (987654321,:clip,'spark','mysql-delivery','pending',0,1,1)
            """), {"clip": clip_id})
            remove_from_feed(db, "mysql_clip", user_id=987654321)
            self.assertEqual(db.execute(text("""
                SELECT feed_removed_at FROM creator_highlight_clips
                WHERE user_id=987654321 AND public_id='mysql_clip'
            """)).scalar_one() > 0, True)
            delete_highlight_data(db, 987654321)
            for table in HIGHLIGHT_TABLES:
                remaining = db.execute(text(
                    f"SELECT COUNT(*) FROM {table} WHERE user_id=987654321"
                )).scalar_one()
                self.assertEqual(remaining, 0, table)
            self.assertEqual(db.execute(text("""
                SELECT COUNT(*) FROM creator_highlight_retention_audit
                WHERE user_id=0 AND evidence_json LIKE '%drive_file_12345%'
            """)).scalar_one(), 0)


class HighlightTemplateTests(SimpleTestCase):
    def test_review_dashboard_renders_missing_file_warning_even_without_recent_clips(self):
        template = Path("app/highlight_hunter/templates/questlog_web/highlight_review_queue.html").read_text()
        engine = Engine(loaders=[("django.template.loaders.locmem.Loader", {
            "questlog_web/base_web.html": "{% block content %}{% endblock %}",
            "review.html": template,
        })])
        context = {"web_user": SimpleNamespace(username="owner"), "highlight_schema_ready": True,
                   "highlight_queue": [], "highlight_missing_drive_count": 2}
        rendered = engine.get_template("review.html").render(Context(context))
        self.assertIn("2 Drive files could not be verified", rendered)
        self.assertIn("delete these Highlight Hunter files manually", rendered)
        context["highlight_missing_drive_count"] = 0
        self.assertNotIn("could not be verified", engine.get_template("review.html").render(Context(context)))

    def test_public_page_has_featured_feed_states_and_non_interrupting_poll(self):
        root = Path(__file__).resolve().parents[2]
        source = (
            root / "communities_social/templates/questlog_web/creator_public_profile.html"
        ).read_text()
        self.assertIn("Latest stream moments", source)
        self.assertIn("A new highlight is processing", source)
        self.assertIn("No playable highlights yet", source)
        self.assertIn("Highlight feed is offline", source)
        self.assertIn("Your highlight shelf is ready", source)
        self.assertIn("highlight_feed.clips or highlight_feed.session or is_own_creator", source)
        self.assertIn("New highlight available", source)
        self.assertIn("if (document.hidden) return", source)
        self.assertNotIn("location.reload()", source)

    def test_review_page_says_unapproved_video_stays_local(self):
        source = (
            Path(__file__).resolve().parents[1]
            / "templates/questlog_web/highlight_review_queue.html"
        ).read_text()
        self.assertIn("Unapproved video remains on that computer", source)
        self.assertIn("Approval stays local", source)
        self.assertIn("Nothing is broken", source)
        self.assertIn("Clip Reel for OBS / Meld", source)
        self.assertIn("This QuestLog page is the audit and publishing history", source)

    def test_public_clip_exposes_moderator_takedown_control(self):
        source = (
            Path(__file__).resolve().parents[1]
            / "templates/questlog_web/highlight_clip.html"
        ).read_text()
        self.assertIn("web_user.is_admin or web_user.is_mod", source)
        self.assertIn("questlog_web_api_admin_highlight_remove", source)
        self.assertIn("Admin takedown", source)
