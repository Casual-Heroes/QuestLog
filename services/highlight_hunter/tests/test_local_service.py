from __future__ import annotations

import json
import http.cookiejar
import os
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from services.highlight_hunter.config import load_config
from services.highlight_hunter.engine import Engine
from services.highlight_hunter.drive import DriveClient
from services.highlight_hunter.files import discover_completed_files, safe_video_path
from services.highlight_hunter.review import ReviewServer, ensure_review_token
from services.highlight_hunter.state import State, now
from services.highlight_hunter.worker import Worker, _md5
from services.highlight_hunter.questlog import QuestLogClient


def config(root, **values):
    defaults = dict(
        state_path=root / "state.sqlite3", output_dir=root / "clips",
        questlog_url="https://questlog.example", questlog_token="token",
        creator_username="creator", capture_adapter="manual",
        streamerbot_url="http://127.0.0.1:7474", streamerbot_action="",
        streamerbot_notify_action="", drive_access_token="token",
        drive_client_id="", drive_client_secret="", drive_refresh_token="",
        drive_root_folder_id="rootfolder123", feed_limit=5, score_threshold=65,
        cooldown_seconds=90, stable_file_seconds=1, minimum_file_bytes=12,
        retention_days=30, trash_grace_days=14, permanent_delete_enabled=False,
        review_host="127.0.0.1", review_port=8765,
        processing_timeout_seconds=21600,
    )
    defaults.update(values)
    defaults["output_dir"].mkdir(exist_ok=True)
    return SimpleNamespace(**defaults)


class ConfigTests(unittest.TestCase):
    def test_service_state_reads_beyond_250_clips(self):
        client = QuestLogClient("https://questlog.example", "test")
        client._request = mock.Mock(side_effect=[
            {"clips": [{"id": i} for i in range(1, 251)], "next_after_id": 250},
            {"clips": [{"id": 251}], "next_after_id": None},
        ])
        self.assertEqual(len(client.state()["clips"]), 251)
        self.assertIn("after_id=250", client._request.call_args.args[1])

    def test_permissions_on_later_pages_are_revoked(self):
        client = DriveClient("test")
        client._request = mock.Mock(side_effect=[
            (200, {}, b'{"permissions":[],"nextPageToken":"second"}'),
            (200, {}, b'{"permissions":[{"id":"public","type":"anyone"}]}'),
            (204, {}, b""),
        ])
        self.assertEqual(client.remove_public_access("drive_file_12345"), 1)
        self.assertIn("pageToken=second", client._request.call_args_list[1].args[1])
        self.assertEqual(client._request.call_args_list[2].args[0], "DELETE")

    def test_config_rejects_remote_review_bind_and_non_https_questlog(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / "clips").mkdir()
            source = root / "config.json"
            source.write_text(json.dumps({
                "output_dir": str(root / "clips"), "questlog_url": "http://example.com",
                "creator_username": "creator", "review_host": "0.0.0.0",
            }))
            with self.assertRaisesRegex(ValueError, "HTTPS"):
                load_config(source)
            data = json.loads(source.read_text())
            data["questlog_url"] = "https://example.com"
            source.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, "loopback"):
                load_config(source)

    def test_example_contains_no_secret_values(self):
        source = Path(__file__).resolve().parents[1] / "config.example.json"
        data = json.loads(source.read_text())
        self.assertFalse(any(
            "token" in key or "secret" in key or key.endswith("client_id")
            for key in data
        ))

    def test_json_cannot_supply_service_or_drive_secrets(self):
        with tempfile.TemporaryDirectory() as temp, mock.patch.dict(os.environ, {}, clear=True):
            root = Path(temp)
            (root / "clips").mkdir()
            source = root / "config.json"
            source.write_text(json.dumps({
                "output_dir": str(root / "clips"),
                "questlog_url": "https://questlog.example",
                "creator_username": "creator",
                "questlog_token": "must-not-load",
                "drive_access_token": "must-not-load",
                "drive_client_secret": "must-not-load",
            }))
            loaded = load_config(source)
            self.assertEqual(loaded.questlog_token, "")
            self.assertEqual(loaded.drive_access_token, "")
            self.assertEqual(loaded.drive_client_secret, "")

    def test_drive_upload_rejects_non_google_resumable_url(self):
        with tempfile.TemporaryDirectory() as temp:
            video = Path(temp) / "clip.mp4"
            video.write_bytes(b"video")
            with self.assertRaisesRegex(RuntimeError, "invalid Drive resumable"):
                DriveClient("token").upload("https://evil.example/upload", video)

    def test_drive_takedown_removes_all_anonymous_permissions(self):
        client = DriveClient("token")
        client._request = mock.Mock(side_effect=[
            (200, {}, json.dumps({"permissions": [
                {"id": "public-reader", "type": "anyone", "role": "reader"},
                {"id": "owner", "type": "user", "role": "owner"},
            ]}).encode()),
            (204, {}, b""),
        ])
        self.assertEqual(client.remove_public_access("drive_file_12345"), 1)
        self.assertEqual(client._request.call_args_list[1].args[0], "DELETE")
        self.assertIn(
            "/files/drive_file_12345/permissions/public-reader",
            client._request.call_args_list[1].args[1],
        )


class EngineTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = config(self.root)
        self.state = State(self.config.state_path)
        self.engine = Engine(self.state, self.config)

    def tearDown(self):
        self.state.close()
        self.temp.cleanup()

    def test_one_active_session_deduplication_cooldown_and_restart_recovery(self):
        session_id = self.engine.start_session("Test stream", "session_one")
        with self.assertRaisesRegex(ValueError, "active session"):
            self.engine.start_session("Second", "session_two")
        first, captured = self.engine.ingest_signal({
            "id": "sig_one", "kind": "streamer_marker", "strength": 1,
            "dedupe_key": "moment-one", "title": "First moment",
        })
        self.assertTrue(captured)
        duplicate, duplicate_capture = self.engine.ingest_signal({
            "id": "sig_two", "kind": "streamer_marker", "strength": 1,
            "dedupe_key": "moment-one",
        })
        self.assertEqual(duplicate, first)
        self.assertFalse(duplicate_capture)
        second, second_capture = self.engine.ingest_signal({
            "kind": "streamer_marker", "strength": 1, "dedupe_key": "moment-two",
        })
        self.assertFalse(second_capture)
        self.assertEqual(self.state.one("SELECT state FROM candidates WHERE id=?", (second,))["state"], "candidate")
        self.state.close()
        self.state = State(self.config.state_path)
        self.engine = Engine(self.state, self.config)
        self.assertEqual(self.state.one("SELECT id FROM sessions WHERE status='active'")["id"], session_id)

    def test_decision_requires_captured_clip_and_is_immutable(self):
        self.engine.start_session("Test", "session_one")
        candidate, _ = self.engine.ingest_signal({
            "kind": "streamer_marker", "strength": 1, "dedupe_key": "one",
        })
        with self.assertRaisesRegex(ValueError, "captured"):
            self.engine.decide(candidate, True)
        self.state.execute(
            "UPDATE candidates SET state='captured',local_path=?,duration_seconds=30,captured_at_ms=? WHERE id=?",
            (str(self.config.output_dir / "clip.mp4"), int(time.time() * 1000), candidate),
        )
        self.engine.decide(candidate, False, title="No thanks")
        self.assertEqual(self.state.one("SELECT state FROM candidates WHERE id=?", (candidate,))["state"], "rejected")
        with self.assertRaisesRegex(ValueError, "captured"):
            self.engine.decide(candidate, True)

    def test_feedback_changes_future_transparent_score(self):
        self.engine.start_session("Test", "session_one")
        candidate, _ = self.engine.ingest_signal({
            "kind": "chat_burst", "strength": .5, "dedupe_key": "one",
        })
        self.state.execute("UPDATE candidates SET state='approved' WHERE id=?", (candidate,))
        later, _ = self.engine.ingest_signal({
            "kind": "chat_burst", "strength": .5, "dedupe_key": "two",
        })
        row = self.state.one("SELECT explanation FROM candidates WHERE id=?", (later,))
        self.assertIn("prior decisions +2", row["explanation"])

    def test_creator_can_override_source_and_phrase_rules(self):
        self.config.source_scores = {"transcript": 80}
        self.config.keyword_scores = {"perfect parry": 12}
        self.engine.start_session("Test", "session_one")
        candidate, captured = self.engine.ingest_signal({
            "kind": "transcript", "strength": 0,
            "text": "That was a perfect parry", "dedupe_key": "custom-rule",
        })
        row = self.state.one("SELECT score,explanation FROM candidates WHERE id=?", (candidate,))
        self.assertTrue(captured)
        self.assertEqual(row["score"], 92)
        self.assertIn("your phrase rules +12", row["explanation"])

    def test_completed_session_syncs_before_clean_rollover(self):
        class SessionQuestLog:
            def __init__(self):
                self.started = []
                self.completed = []

            def start_session(self, row, feed_limit=5):
                self.started.append(row["id"])

            def complete_session(self, row):
                self.completed.append(row["id"])

        remote = SessionQuestLog()
        engine = Engine(self.state, self.config, remote)
        engine.start_session("First", "session_one")
        self.assertEqual(remote.started, ["session_one"])
        engine.complete_session()
        self.assertEqual(remote.completed, ["session_one"])
        engine.start_session("Second", "session_two")
        self.assertEqual(remote.started, ["session_one", "session_one", "session_two"])
        self.assertEqual(
            self.state.one("SELECT id FROM sessions WHERE status='active'")["id"],
            "session_two",
        )

    def test_old_unrelated_video_cannot_match_new_capture_request(self):
        self.engine.start_session("Test", "session_one")
        candidate, _ = self.engine.ingest_signal({
            "kind": "streamer_marker", "strength": 1, "dedupe_key": "new-request",
        })
        video = self.config.output_dir / "old.mp4"
        video.write_bytes(b"\0\0\0\x18ftypisom" + b"x" * 100)
        old = now() - 3600
        os.utime(video, (old, old))
        discover_completed_files(self.state, self.config, now())
        discover_completed_files(self.state, self.config, now() + 1)
        with mock.patch("services.highlight_hunter.engine.discover_completed_files") as discover:
            discover.return_value = [{
                "path": str(video), "size": video.stat().st_size,
                "mtime_ns": video.stat().st_mtime_ns, "duration": 30,
                "sha256": "a" * 64,
            }]
            self.assertEqual(self.engine.match_files(), [])
        self.assertEqual(
            self.state.one("SELECT state FROM candidates WHERE id=?", (candidate,))["state"],
            "capture_requested",
        )


class FileWatcherTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = config(self.root)
        self.state = State(self.config.state_path)

    def tearDown(self):
        self.state.close()
        self.temp.cleanup()

    def test_rejects_escape_symlink_and_invalid_header(self):
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"\0\0\0\x18ftypisom" + b"x" * 20)
        with self.assertRaises(ValueError):
            safe_video_path(self.config.output_dir, outside)
        link = self.config.output_dir / "link.mp4"
        link.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, "Symlink"):
            safe_video_path(self.config.output_dir, link)
        invalid = self.config.output_dir / "bad.mp4"
        invalid.write_bytes(b"not a video file")
        discover_completed_files(self.state, self.config, 100)
        discover_completed_files(self.state, self.config, 101)
        self.assertEqual(discover_completed_files(self.state, self.config, 103), [])

    def test_completed_file_requires_stable_size_and_valid_container(self):
        video = self.config.output_dir / "clip.mp4"
        video.write_bytes(b"\0\0\0\x18ftypisom" + b"x" * 100)
        self.assertEqual(discover_completed_files(self.state, self.config, 100), [])
        self.assertEqual(discover_completed_files(self.state, self.config, 101), [])
        completed = discover_completed_files(self.state, self.config, 103)
        self.assertEqual(len(completed), 1)
        self.assertEqual(completed[0]["path"], str(video.resolve()))


class FakeQuestLog:
    def __init__(self, clips=None, deliveries=None):
        self.clips = clips or []
        self.delivery_rows = deliveries or []
        self.transitions = []
        self.delivery_updates = []
        self.audits = []

    def transition_clip(self, clip_id, state, payload=None):
        self.transitions.append((clip_id, state, payload or {}))
        return {"ok": True}

    def deliveries(self):
        return {"deliveries": self.delivery_rows}

    def update_delivery(self, delivery_id, delivered, error=None):
        self.delivery_updates.append((delivery_id, delivered, error))

    def state(self):
        return {"clips": self.clips}

    def retention_audit(self, payload):
        self.audits.append(payload)

    def authorize_cleanup(self, payload):
        return {"result": {"cleanup_token": "lease-token", "expires_at": now() + 300}}


class FakeDrive:
    def __init__(self, local_path=None):
        self.local_path = local_path
        self.calls = []

    def ensure_folder(self, name, parent=None):
        return "folder_" + name.replace(" ", "_")

    def begin_upload(self, path, parent, candidate, session):
        self.calls.append(("begin", candidate))
        return "https://www.googleapis.com/upload/drive/v3/files?upload_id=test"

    def upload(self, uri, path, offset=0, progress=None):
        size = Path(path).stat().st_size
        if progress:
            progress(size, size)
        return {"id": "drive_file_12345"}

    def metadata(self, file_id):
        candidate = "clip_one"
        session = "session_one"
        return {"id": file_id, "size": str(Path(self.local_path).stat().st_size),
                "md5Checksum": _md5(self.local_path), "ownedByMe": True,
                "trashed": False, "parents": ["folder_session_one"],
                "appProperties": {"questlogClipId": candidate, "questlogSessionId": session},
                "capabilities": {"canDownload": True},
                "videoMediaMetadata": {"durationMillis": "30000"}}

    def make_public(self, file_id):
        self.calls.append(("public", file_id))

    def remove_public_access(self, file_id):
        self.calls.append(("private", file_id))
        return 1

    def public_preview_ready(self, file_id):
        return True, self.metadata(file_id)

    def trash(self, file_id):
        self.calls.append(("trash", file_id))


class WorkerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.config = config(self.root)
        self.video = self.config.output_dir / "clip.mp4"
        self.video.write_bytes(b"\0\0\0\x18ftypisom" + b"x" * 100)
        self.state = State(self.config.state_path)
        current = now() - 40 * 86400
        self.state.execute(
            "INSERT INTO sessions(id,title,status,started_at_ms,created_at,updated_at) VALUES (?,?, 'active',?,?,?)",
            ("session_one", "Test", current * 1000, current, current),
        )
        self.state.execute(
            "INSERT INTO signals(id,session_id,source,kind,occurred_at_ms,strength,payload_json,created_at) VALUES (?,?,?,?,?,?,?,?)",
            ("sig_one", "session_one", "manual", "streamer_marker", current * 1000, 1, "{}", current),
        )

    def tearDown(self):
        self.state.close()
        self.temp.cleanup()

    def candidate(self, state="approved"):
        current = now() - 40 * 86400
        self.state.execute(
            "INSERT INTO candidates(id,session_id,signal_id,dedupe_key,title,score,explanation,source_kind,state,"
            "captured_at_ms,local_path,duration_seconds,size_bytes,sha256,decision_actor,decided_at,created_at,updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("clip_one", "session_one", "sig_one", "one", "Clip", 90, "reason", "streamer_marker", state,
             current * 1000, str(self.video), 30, self.video.stat().st_size, "a" * 64, "owner", current, current, current),
        )

    def test_upload_never_starts_before_approval(self):
        self.candidate("captured")
        questlog = FakeQuestLog()
        worker = Worker(self.state, self.config, questlog)
        worker._drive = lambda: self.fail("Drive must not be opened before approval")
        self.assertIsNone(worker.upload_one())
        self.assertEqual(questlog.transitions, [])

    def test_approved_upload_verifies_identity_then_becomes_available(self):
        self.candidate()
        questlog = FakeQuestLog()
        drive = FakeDrive(self.video)
        worker = Worker(self.state, self.config, questlog)
        worker._drive = lambda: drive
        self.assertEqual(worker.upload_one(), "clip_one")
        self.assertEqual([item[1] for item in questlog.transitions], ["uploading", "processing"])
        self.assertEqual(worker.check_readiness(), ["clip_one"])
        self.assertEqual(questlog.transitions[-1][1], "available")
        self.assertTrue(questlog.transitions[-1][2]["playback_confirmed"])

    def test_processing_timeout_becomes_unavailable_without_publication(self):
        self.candidate("processing")
        self.state.execute(
            "INSERT INTO uploads(candidate_id,state,drive_file_id,folder_id,drive_size,drive_checksum,updated_at) "
            "VALUES (?,?,?,?,?,?,?)",
            ("clip_one", "processing", "drive_file_12345", "folder_session_one",
             self.video.stat().st_size, _md5(self.video), now() - 1000),
        )
        questlog = FakeQuestLog()
        drive = FakeDrive(self.video)
        drive.public_preview_ready = lambda file_id: (False, drive.metadata(file_id))
        worker = Worker(self.state, config(self.root, processing_timeout_seconds=300), questlog)
        worker._drive = lambda: drive
        self.assertEqual(worker.check_readiness(), [])
        self.assertEqual(questlog.transitions[-1][1], "unavailable")
        self.assertEqual(self.state.one("SELECT state FROM candidates WHERE id='clip_one'")["state"], "unavailable")

    def test_cleanup_denies_pinned_clip_without_touching_drive(self):
        self.candidate("available")
        self.state.execute(
            "INSERT INTO uploads(candidate_id,state,drive_file_id,folder_id,trashed_at,updated_at) VALUES (?,?,?,?,?,?)",
            ("clip_one", "available", "drive_file_12345", "folder_session_one", None, now()),
        )
        questlog = FakeQuestLog(clips=[{"service_clip_id": "clip_one", "pinned": True, "state": "available"}])
        worker = Worker(self.state, self.config, questlog)
        worker._drive = lambda: self.fail("Pinned cleanup must not access Drive")
        result = worker.cleanup(execute=True)
        self.assertEqual(result[0]["outcome"], "denied")

    def test_cleanup_requires_server_lease_before_trashing_drive(self):
        self.candidate("available")
        self.state.execute(
            "INSERT INTO uploads(candidate_id,state,drive_file_id,folder_id,trashed_at,updated_at) VALUES (?,?,?,?,?,?)",
            ("clip_one", "available", "drive_file_12345", "folder_session_one", None, now()),
        )
        questlog = FakeQuestLog(clips=[{
            "service_clip_id": "clip_one", "pinned": False, "state": "available",
        }])
        drive = FakeDrive(self.video)
        worker = Worker(self.state, self.config, questlog)
        worker._drive = lambda: drive
        result = worker.cleanup(execute=True)
        self.assertEqual(result[0]["outcome"], "completed")
        self.assertEqual(result[0]["cleanup_token"], "lease-token")
        self.assertIn(("trash", "drive_file_12345"), drive.calls)
        self.assertEqual(questlog.audits[0]["cleanup_token"], "lease-token")
        self.assertEqual(
            self.state.one("SELECT state FROM candidates WHERE id='clip_one'")["state"],
            "expired",
        )

    def test_run_once_automatically_trashes_expired_unpinned_clip_hourly(self):
        self.candidate("available")
        self.state.execute(
            "INSERT INTO uploads(candidate_id,state,drive_file_id,folder_id,trashed_at,updated_at) VALUES (?,?,?,?,?,?)",
            ("clip_one", "available", "drive_file_12345", "folder_session_one", None, now()),
        )
        questlog = FakeQuestLog(clips=[{
            "service_clip_id": "clip_one", "pinned": False, "state": "available",
        }])
        drive = FakeDrive(self.video)
        worker = Worker(self.state, self.config, questlog)
        worker._drive = lambda: drive
        first = worker.run_once()
        self.assertEqual(first["cleanup"][0]["outcome"], "completed")
        self.assertIn(("trash", "drive_file_12345"), drive.calls)
        self.assertEqual(
            self.state.one("SELECT state FROM candidates WHERE id='clip_one'")["state"],
            "expired",
        )
        self.assertEqual(worker.run_once()["cleanup"], [])

    def test_moderator_takedown_revokes_drive_public_access(self):
        self.candidate("available")
        self.state.execute(
            "INSERT INTO uploads(candidate_id,state,drive_file_id,folder_id,updated_at) "
            "VALUES (?,?,?,?,?)",
            ("clip_one", "available", "drive_file_12345", "folder_session_one", now()),
        )
        questlog = FakeQuestLog(clips=[{
            "service_clip_id": "clip_one", "pinned": False, "state": "available",
            "feed_removed_at": now(),
        }])
        drive = FakeDrive(self.video)
        worker = Worker(self.state, self.config, questlog)
        worker._drive = lambda: drive
        self.assertEqual(worker.revoke_takedowns(), ["clip_one"])
        self.assertIn(("private", "drive_file_12345"), drive.calls)
        self.assertEqual(
            self.state.one("SELECT state FROM uploads WHERE candidate_id='clip_one'")["state"],
            "access_revoked",
        )
        result = worker.cleanup(execute=True)
        self.assertEqual(result[0]["outcome"], "completed")
        self.assertIn(("trash", "drive_file_12345"), drive.calls)
        self.assertEqual(questlog.audits[0]["action"], "trash")

    def test_failed_first_revocation_does_not_starve_second(self):
        for status in (404, 403, 500):
            with self.subTest(status=status):
                state = mock.Mock()
                state.all.return_value = [
                    {"id": name, "session_id": "session", "drive_file_id": name,
                     "folder_id": "folder", "upload_state": "access_revoked"}
                    for name in ("first", "second")
                ]
                remote = FakeQuestLog(clips=[
                    {"service_clip_id": name, "feed_removed_at": 1,
                     "pinned": False, "state": "available"}
                    for name in ("first", "second")
                ])
                drive = mock.Mock()
                wrapped = RuntimeError("provider failure")
                wrapped.__cause__ = urllib.error.HTTPError("https://example.com", status, "error", {}, None)
                drive.metadata.side_effect = [wrapped, {
                    "ownedByMe": True, "parents": ["folder"],
                    "appProperties": {"questlogClipId": "second", "questlogSessionId": "session"},
                }]
                worker = Worker(state, self.config, remote)
                worker._drive = lambda: drive
                revoked = worker.revoke_takedowns()
                self.assertIn("second", revoked)
                self.assertEqual("first" in revoked, status == 404)
                drive.remove_public_access.assert_called_once_with("second")
                self.assertTrue(any("last_error" in call.args[0] for call in state.execute.call_args_list))
                metadata = {"ownedByMe": True, "parents": ["folder"],
                            "appProperties": {"questlogClipId": "second", "questlogSessionId": "session"}}
                drive.metadata.side_effect = [wrapped, metadata, metadata]
                results = worker.cleanup(execute=True)
                self.assertEqual([item["outcome"] for item in results], ["failed", "completed"])
                drive.trash.assert_called_once_with("second")

    def test_trashed_file_is_revoked_but_permission_404_is_retryable(self):
        state = mock.Mock()
        state.all.return_value = [{"id": "clip", "session_id": "session",
                                   "drive_file_id": "file", "folder_id": "folder"}]
        remote = FakeQuestLog(clips=[{"service_clip_id": "clip", "feed_removed_at": 1}])
        drive = mock.Mock()
        metadata = {"ownedByMe": True, "parents": ["folder"], "trashed": True,
                    "appProperties": {"questlogClipId": "clip", "questlogSessionId": "session"}}
        drive.metadata.return_value = metadata
        worker = Worker(state, self.config, remote)
        worker._drive = lambda: drive
        self.assertEqual(worker.revoke_takedowns(), ["clip"])
        drive.remove_public_access.assert_called_once_with("file")
        metadata["trashed"] = False
        drive.remove_public_access.side_effect = urllib.error.HTTPError(
            "https://example.com", 404, "permission disappeared", {}, None,
        )
        self.assertEqual(worker.revoke_takedowns(), [])

    def test_notification_failure_does_not_roll_back_spark_delivery(self):
        questlog = FakeQuestLog(deliveries=[
            {"id": 1, "channel": "spark", "public_id": "public_one", "title": "Clip", "idempotency_key": "spark-one"},
            {"id": 2, "channel": "streamerbot", "public_id": "public_one", "title": "Clip", "idempotency_key": "bot-one"},
        ])
        worker = Worker(self.state, self.config, questlog)
        self.assertEqual(worker.deliver_notifications(), [1])
        self.assertEqual(questlog.delivery_updates[0][:2], (1, True))
        self.assertEqual(questlog.delivery_updates[1][:2], (2, False))

    def test_missing_revoked_file_is_audited_once_and_not_retried(self):
        self.candidate("available")
        self.state.execute(
            "INSERT INTO uploads(candidate_id,state,drive_file_id,folder_id,updated_at) VALUES (?,?,?,?,?)",
            ("clip_one", "access_revoked", "drive_file_12345", "folder_session_one", now()),
        )
        remote = FakeQuestLog(clips=[{"service_clip_id": "clip_one", "state": "available",
                                     "pinned": False, "feed_removed_at": 1}])
        drive = mock.Mock()
        error = RuntimeError("Drive error")
        error.__cause__ = urllib.error.HTTPError("https://example.com", 404, "missing", {}, None)
        drive.metadata.side_effect = error
        worker = Worker(self.state, self.config, remote)
        worker._drive = lambda: drive
        # A failed server acknowledgment must keep the local record retryable.
        original_audit = remote.retention_audit
        remote.retention_audit = mock.Mock(side_effect=RuntimeError("offline"))
        self.assertEqual(worker.cleanup(execute=True)[0]["outcome"], "failed")
        self.assertEqual(self.state.one("SELECT state FROM uploads")["state"], "access_revoked")
        remote.retention_audit = original_audit
        self.assertEqual(worker.cleanup(execute=True)[0]["outcome"], "completed")
        self.assertEqual(self.state.one("SELECT state FROM uploads")["state"], "missing")
        self.assertEqual(remote.audits[0]["evidence"], {"drive_file_missing": True})
        self.assertEqual(self.state.one("SELECT COUNT(*) total FROM retention_audit")["total"], 1)
        self.assertEqual(worker.cleanup(execute=True), [])
        self.assertEqual(drive.metadata.call_count, 2)

    def test_worker_shares_one_state_snapshot_and_handles_permanent_delete_error(self):
        remote = FakeQuestLog()
        remote.state = mock.Mock(return_value={"clips": []})
        worker = Worker(self.state, self.config, remote)
        worker.permanent_delete_due = mock.Mock(side_effect=RuntimeError("offline"))
        result = worker.run_once()
        remote.state.assert_called_once()
        worker.permanent_delete_due.assert_called_once_with(remote={})
        self.assertEqual(result["deleted"], [])
        self.assertEqual(result["delete_error"], "RuntimeError")

    def test_state_outage_skips_drive_audits_and_preserves_cleanup_schedule(self):
        remote = FakeQuestLog()
        remote.state = mock.Mock(side_effect=RuntimeError("offline"))
        worker = Worker(self.state, self.config, remote)
        worker._drive = mock.Mock(side_effect=AssertionError("Drive must not be called"))
        self.state.set_setting("last_automatic_cleanup_at", "123")
        with mock.patch.object(worker, "revoke_takedowns") as revoke, \
             mock.patch.object(worker, "cleanup") as cleanup, \
             mock.patch.object(worker, "permanent_delete_due") as permanent:
            result = worker.run_once()
        self.assertEqual(result["state_error"], "RuntimeError")
        revoke.assert_not_called()
        cleanup.assert_not_called()
        permanent.assert_not_called()
        worker._drive.assert_not_called()
        self.assertEqual(remote.audits, [])
        self.assertEqual(self.state.setting("last_automatic_cleanup_at"), "123")


class ReviewServerTests(unittest.TestCase):
    def test_review_server_requires_token(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            cfg = config(root, review_port=port)
            state = State(cfg.state_path)
            engine = Engine(state, cfg)
            server = ReviewServer(state, cfg, engine)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            time.sleep(.1)
            with self.assertRaises(urllib.error.HTTPError) as denied:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2)
            self.assertEqual(denied.exception.code, 403)
            token = ensure_review_token(state)
            cookie_jar = http.cookiejar.CookieJar()
            opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cookie_jar))
            with opener.open(f"http://127.0.0.1:{port}/?token={token}", timeout=2) as response:
                self.assertEqual(response.status, 200)
                self.assertNotIn("token=", response.geturl())
                self.assertIn(b"Video stays on this computer", response.read())
            engine.start_session("Webhook test", "webhook_session")
            request = urllib.request.Request(
                f"http://127.0.0.1:{port}/signal", method="POST",
                data=json.dumps({
                    "kind": "streamer_marker", "strength": 1,
                    "dedupe_key": "webhook-one",
                }).encode(),
                headers={"Content-Type": "application/json", "X-Highlight-Review-Token": token},
            )
            with urllib.request.urlopen(request, timeout=2) as response:
                self.assertEqual(response.status, 202)
                self.assertTrue(json.loads(response.read())["capture_requested"])
            state.close()


if __name__ == "__main__":
    unittest.main()
