"""Run standalone with: python -m unittest app.creator_os.tests.test_recording."""
import copy
import json
import secrets
import unittest
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.conf import settings
if not settings.configured:
    settings.configure(DEBUG=True, SECRET_KEY=secrets.token_urlsafe(32), INSTALLED_APPS=[],
        CREATOR_OS_ENABLED=True, ROOT_URLCONF="app.creator_os.recording_urls",
        ALLOWED_HOSTS=["testserver"], MIDDLEWARE=["django.middleware.csrf.CsrfViewMiddleware"],
        CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
    import django
    django.setup()

from django.core.cache import cache
from django.test import Client, RequestFactory, SimpleTestCase, override_settings
from sqlalchemy import create_engine
from app.creator_os import recording as rec
from app.creator_os import recording_views as views


class ClockAndExportTests(unittest.TestCase):
    def setUp(self):
        self.state = rec.new_state({"name": "Test recording", "arm_controls": True}, 100000)

    def test_pause_resume_and_recovery_use_authoritative_elapsed(self):
        rec.apply_command(self.state, {"action": "pause"}, 110000)
        self.assertEqual(rec.elapsed(self.state, 999999), 10000)
        rec.apply_command(self.state, {"action": "resume"}, 200000)
        restored = json.loads(json.dumps(self.state))
        self.assertEqual(rec.elapsed(restored, 205000), 15000)
        self.assertFalse(rec.public_state(restored, 3, 205000)["controls_armed"])

    def test_boss_toggle_creates_one_duration_segment(self):
        rec.apply_command(self.state, {"action": "boss_toggle"}, 101000)
        rec.apply_command(self.state, {"action": "boss_toggle"}, 111000)
        self.assertEqual(len(self.state["entries"]), 1)
        self.assertEqual(self.state["entries"][0]["end_ms"] - self.state["entries"][0]["timestamp_ms"], 10000)
        self.assertIsNone(self.state["active_segment"])

    def test_segment_switch_requires_explicit_stop(self):
        rec.apply_command(self.state, {"action": "segment_start", "category": "story"}, 101000)
        with self.assertRaises(rec.RecordingError):
            rec.apply_command(self.state, {"action": "boss_toggle"}, 102000)
        self.assertEqual(self.state["active_segment"]["category"], "story")

    def test_paused_and_disarmed_external_commands_are_rejected(self):
        for action in ({"action": "disarm"}, {"action": "pause"}):
            state = copy.deepcopy(self.state)
            rec.apply_command(state, action, 101000)
            with self.assertRaises(rec.RecordingError):
                rec.apply_command(state, {"action": "mark", "category": "funny"}, 102000, external=True)

    def test_scope_and_arming_expiry_cannot_be_bypassed(self):
        for command in ({"action": "arm"}, {"action": "edit"}, {"action": "mark", "url": "https://example.org"}):
            with self.assertRaises(rec.RecordingError):
                rec.apply_command(self.state, command, 101000, external=True)
        state = rec.new_state({'arm_controls': True, 'capture_mode': 'timed', 'capture_minutes': 90}, 100000)
        with self.assertRaises(rec.RecordingError):
            rec.apply_command(state, {"action": "mark"}, state["armed_until_ms"], external=True)

    def test_all_frame_rates_and_half_second_are_frame_arithmetic(self):
        for fps in rec.FPS:
            self.assertEqual(rec.resolve_timecode(761000, fps, "01:00:00:00"), "01:12:41:00")
            self.assertEqual(rec.resolve_timecode(500, fps, "00:00:00:00"), f"00:00:00:{fps // 2:02}")
        for tc in ("01:60:00:00", "01:00:60:00", "01:00:00:60", "garbage"):
            with self.assertRaises(rec.RecordingError):
                rec.timecode_frames(tc, 60)

    def test_edl_preserves_duration_colors_and_rejects_unfinished_segments(self):
        rec.apply_command(self.state, {"action": "boss_toggle"}, 101000)
        with self.assertRaises(rec.RecordingError):
            rec.export_recording(self.state, "edl")
        rec.apply_command(self.state, {"action": "boss_toggle"}, 111000)
        edl = rec.export_recording(self.state, "edl")
        self.assertIn("01:00:01:00", edl)
        self.assertIn("ResolveColorRed", edl)
        self.assertIn("|D:600", edl)

    def test_meld_sync_requires_consent_and_follows_recording_edges(self):
        state = rec.new_state({'meld_sync': True, 'arm_controls': True}, 100000)
        self.assertEqual(state['status'], 'paused')
        rec.apply_command(state, {'action': 'meld_state', 'recording': True}, 105000, external=True)
        self.assertEqual(rec.elapsed(state, 110000), 5000)
        rec.apply_command(state, {'action': 'meld_state', 'recording': False}, 115000, external=True)
        self.assertEqual(rec.elapsed(state, 999999), 10000)
        with self.assertRaises(rec.RecordingError):
            rec.apply_command(self.state, {'action': 'meld_state', 'recording': True}, 105000, external=True)

    def test_browser_saves_meld_sync_without_granting_access(self):
        state = rec.new_state({'arm_controls': False}, 100000)
        rec.apply_command(state, {'action': 'metadata', 'meld_sync': True}, 101000)
        restored = json.loads(json.dumps(state))
        self.assertTrue(restored['meld_sync'])
        self.assertEqual(restored['capture_grant_until_ms'], 0)
        self.assertFalse(restored['arm_on_meld_start'])
        rec.apply_command(restored, {'action': 'metadata', 'meld_sync': False}, 102000)
        self.assertFalse(restored['meld_sync'])
        with self.assertRaises(rec.RecordingError):
            rec.apply_command(restored, {'action': 'metadata', 'meld_sync': 'true'}, 103000)
        with self.assertRaises(rec.RecordingError):
            rec.apply_command(restored, {'action': 'metadata', 'meld_sync': True}, 104000, external=True)

    def test_saved_meld_setup_waits_without_running_clock(self):
        state = json.loads(json.dumps(rec.new_state({'meld_sync': True, 'arm_controls': True}, 100000)))
        self.assertEqual(rec.elapsed(state, 200000), 0)
        self.assertEqual(state['status'], 'paused')
        rec.apply_command(state, {'action': 'meld_state', 'recording': True}, 201000, external=True)
        self.assertTrue(rec.public_state(state, 2, 202000)['controls_armed'])
        self.assertEqual(rec.elapsed(state, 202000), 1000)

    def test_meld_edges_cannot_renew_an_expired_or_disarmed_grant(self):
        state = rec.new_state({'meld_sync': True, 'arm_controls': True, 'capture_mode': 'timed'}, 100000)
        expiry = state['capture_grant_until_ms']
        rec.apply_command(state, {'action': 'meld_state', 'recording': True}, expiry + 1, external=True)
        self.assertFalse(rec.public_state(state, 2, expiry + 2)['controls_armed'])
        state = rec.new_state({'meld_sync': True, 'arm_controls': True}, 100000)
        rec.apply_command(state, {'action': 'disarm'}, 101000)
        rec.apply_command(state, {'action': 'meld_state', 'recording': True}, 102000, external=True)
        self.assertFalse(rec.public_state(state, 3, 103000)['controls_armed'])

    def test_until_end_survives_six_hours_and_json_reload_but_end_revokes(self):
        state = json.loads(json.dumps(self.state))
        later = 100000 + 12 * 3600000
        self.assertEqual(state['capture_mode'], 'until_end')
        self.assertTrue(rec.public_state(state, 1, later)['controls_armed'])
        rec.apply_command(state, {'action': 'mark', 'category': 'funny'}, later, external=True)
        rec.apply_command(state, {'action': 'end'}, later + 1000)
        self.assertFalse(rec.public_state(state, 3, later + 2000)['controls_armed'])
        with self.assertRaises(rec.RecordingError):
            rec.apply_command(state, {'action': 'mark'}, later + 3000, external=True)

    def test_timed_window_uses_selected_minutes_and_rearm_starts_new_window(self):
        state = rec.new_state({'arm_controls': True, 'capture_mode': 'timed', 'capture_minutes': 15}, 100000)
        self.assertEqual(state['armed_until_ms'], 100000 + 15 * 60000)
        self.assertFalse(rec.public_state(state, 1, state['armed_until_ms'])['controls_armed'])
        rec.apply_command(state, {'action': 'arm', 'capture_mode': 'timed', 'capture_minutes': 480}, 1000000)
        self.assertEqual(state['armed_until_ms'], 1000000 + 480 * 60000)

    def test_capture_window_validation_and_no_external_policy_changes(self):
        for payload in ({'capture_mode': 'forever'}, {'capture_minutes': 0}, {'capture_minutes': True},
                        {'capture_minutes': 1.5}, {'capture_minutes': 10081}):
            with self.assertRaises(rec.RecordingError):
                rec.new_state(payload, 100000)
        with self.assertRaises(rec.RecordingError):
            rec.apply_command(self.state, {'action': 'mark', 'capture_mode': 'until_end'}, 101000, external=True)

    def test_changing_policy_disarms_until_explicit_arm(self):
        rec.apply_command(self.state, {'action': 'metadata', 'capture_mode': 'timed', 'capture_minutes': 120}, 101000)
        self.assertFalse(rec.public_state(self.state, 2, 101000)['controls_armed'])
        rec.apply_command(self.state, {'action': 'arm'}, 102000)
        self.assertEqual(self.state['armed_until_ms'], 102000 + 120 * 60000)

    def test_until_end_meld_stop_blocks_and_disarm_prevents_edge_rearm(self):
        state = rec.new_state({'meld_sync': True, 'arm_controls': True, 'capture_mode': 'until_end'}, 100000)
        rec.apply_command(state, {'action': 'meld_state', 'recording': True}, 101000, external=True)
        self.assertTrue(rec.public_state(state, 2, 101000)['controls_armed'])
        rec.apply_command(state, {'action': 'meld_state', 'recording': False}, 102000, external=True)
        self.assertFalse(rec.public_state(state, 3, 102000)['controls_armed'])
        rec.apply_command(state, {'action': 'disarm'}, 103000)
        rec.apply_command(state, {'action': 'meld_state', 'recording': True}, 104000, external=True)
        self.assertFalse(rec.public_state(state, 5, 104000)['controls_armed'])

    def test_legacy_timed_state_keeps_its_existing_expiry(self):
        state = rec.new_state({'arm_controls': True, 'capture_mode': 'timed'}, 100000)
        del state['capture_mode'], state['capture_minutes']
        expiry = state['armed_until_ms']
        self.assertEqual(rec.public_state(state, 1, 101000)['capture_mode'], 'timed')
        rec.apply_command(state, {'action': 'metadata', 'notes': 'legacy'}, 101000)
        self.assertEqual(state['armed_until_ms'], expiry)

    def test_boss_end_does_not_stop_an_exploration_segment(self):
        rec.apply_command(self.state, {'action':'segment_start', 'category':'exploration'}, 101000)
        with self.assertRaises(rec.RecordingError):
            rec.apply_command(self.state, {'action':'segment_stop', 'category':'boss'}, 102000)

    def test_csv_formula_and_edl_metadata_injection_are_escaped(self):
        rec.apply_command(self.state, {"action": "mark", "name": "=CMD()\n|C:bad", "notes": "@SUM(A1)"}, 101000)
        self.assertIn("'=CMD()", rec.export_recording(self.state, "csv"))
        self.assertNotIn("\n|C:bad", rec.export_recording(self.state, "edl"))

    def test_delete_duplicate_edit_undo_preserve_entries(self):
        rec.apply_command(self.state, {"action": "mark", "category": "item"}, 101000)
        entry = self.state["entries"][0]["id"]
        rec.apply_command(self.state, {"action": "duplicate", "entry_id": entry}, 102000)
        self.assertEqual(len(self.state["entries"]), 2)
        rec.apply_command(self.state, {"action": "undo"}, 103000)
        self.assertEqual(len(self.state["entries"]), 1)
        rec.apply_command(self.state, {"action": "edit", "entry_id": entry, "name": "Sword"}, 104000)
        rec.apply_command(self.state, {"action": "delete", "entry_id": entry}, 105000)
        rec.apply_command(self.state, {"action": "undo"}, 106000)
        self.assertEqual(self.state["entries"][0]["name"], "Sword")


@override_settings(CREATOR_OS_ENABLED=True, CREATOR_RECORDING_ENABLED=True,
    CREATOR_RECORDING_CAPTURE_ENABLED=True, CREATOR_RECORDING_CAPTURE_CLIENT_KEYS=('capture',), QUESTLOG_LABS_FEATURE_GRANTS={})
class PersistenceAndBoundaryTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        rec.metadata.create_all(self.engine)
        with self.db() as db:
            self.session = rec.create_recording(db, 1, {"name": "Owner", "arm_controls": True}, now_ms=100000)
        self.admin = SimpleNamespace(id=1, username="owner", is_admin=True, is_banned=False, is_disabled=False)
        self.factory = RequestFactory()
        self.rate = patch.object(views, "_rate_limit")
        self.rate.start()

    def tearDown(self):
        self.rate.stop()
        self.engine.dispose()

    @contextmanager
    def db(self):
        with self.engine.begin() as connection:
            yield connection

    def command(self, db, action="mark", *, revision=None, external=False, key=None, **fields):
        if revision is None:
            revision = rec.owned_recording(db, 1, self.session["id"])["revision"]
        return rec.execute_command(db, 1, self.session["id"],
            {"action": action, "expected_revision": revision, **fields},
            key or secrets.token_urlsafe(12), external=external, now_ms=101000)

    def test_replay_and_key_rebinding(self):
        with self.db() as db:
            first = self.command(db, "boss_toggle", key="request_replay")
            replay = self.command(db, "boss_toggle", revision=1, key="request_replay")
            self.assertTrue(replay["replayed"])
            self.assertEqual(first["revision"], replay["revision"])
            with self.assertRaises(rec.RecordingError):
                self.command(db, "mark", revision=1, key="request_replay")

    def test_foreign_owner_and_stale_revision_denied(self):
        with self.db() as db:
            for owner in (2, 999):
                with self.assertRaises(rec.RecordingError):
                    rec.owned_recording(db, owner, self.session["id"])
            with self.assertRaises(rec.RecordingError):
                self.command(db, revision=0, external=True)

    def test_emergency_actions_allow_stale_revision_but_do_not_rearm(self):
        with self.db() as db:
            self.command(db)
            paused = self.command(db, "pause", revision=1)
            self.assertFalse(paused["controls_armed"])
            resumed = self.command(db, "resume")
            self.assertFalse(resumed["controls_armed"])
            ended = self.command(db, "end", revision=1)
            self.assertEqual(ended["status"], "ended")

    def test_browser_action_scope_and_mixed_token_rejection(self):
        for scopes in ({"*"}, {"corvus:read:self"}, {"creator:recording:read", "lfg:act-as"}):
            principal = SimpleNamespace(actor=self.admin, is_token=True, scopes=scopes, client_key="capture")
            with patch.object(views, "resolve_api_principal", return_value=principal):
                self.assertEqual(views.capture_active(self.factory.get("/")).status_code, 403)

    def test_actor_override_rejected_before_resolution(self):
        with patch.object(views, "resolve_api_principal") as resolve:
            response = views.capture_active(self.factory.get("/", HTTP_X_QUESTLOG_ACTOR_USER="2"))
        self.assertEqual(response.status_code, 403)
        resolve.assert_not_called()

    def test_feature_kill_switches(self):
        with override_settings(CREATOR_RECORDING_ENABLED=False), patch.object(views, "get_web_user") as auth:
            self.assertEqual(views.recording_collection(self.factory.get("/")).status_code, 503)
            auth.assert_not_called()
        with override_settings(CREATOR_RECORDING_CAPTURE_ENABLED=False):
            self.assertEqual(views.capture_active(self.factory.get("/")).status_code, 503)

    def test_page_renders_canonical_routes_and_external_assets(self):
        request = self.factory.get('/creatoros/recording/')
        request.csp_nonce = 'nonce-fixture'
        templates = copy.deepcopy(settings.TEMPLATES)
        for template in templates:
            template.setdefault('OPTIONS', {})['context_processors'] = []
        with override_settings(TEMPLATES=templates), patch.object(views, 'get_web_user', return_value=self.admin):
            response = views.recording_page(request)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'creator_os/recording.20261103-durable-notes.js', response.content)
        self.assertIn(b'id="recording-start" class="rec-primary" disabled', response.content)
        self.assertIn(b'id="recording-setup" method="post"', response.content)
        self.assertIn(b'id="history-more"', response.content)
        self.assertIn(b'id="recording-more"', response.content)
        self.assertIn('no-store', response['Cache-Control'])

    def test_approved_workload_and_real_token_boundary(self):
        from app.lfg.lfg_api_auth import APIAuthError, APIPrincipal
        principal = SimpleNamespace(actor=self.admin, is_token=True,
            scopes={'creator:recording:read'}, client_key='unapproved-client')
        with patch.object(views, 'resolve_api_principal', return_value=principal):
            self.assertEqual(views.capture_active(self.factory.get('/')).status_code, 403)
        principal.client_key = 'capture'
        principal.is_token = False
        with patch.object(views, 'resolve_api_principal', return_value=principal):
            self.assertEqual(views.capture_active(self.factory.get('/')).status_code, 401)
        for code in ('invalid_token', 'account_disabled'):
            with patch.object(views, 'resolve_api_principal', side_effect=APIAuthError(code, 'denied', 401)):
                self.assertEqual(views.capture_active(self.factory.get('/')).status_code, 401)
        limited = APIPrincipal(key='capture', actor=self.admin, client_key='capture', is_token=True,
            scopes=frozenset({'creator:recording:read', 'creator:recording:write'}))
        self.assertFalse(limited.has_scope('creator:marker:write'))
        self.assertFalse(limited.has_scope('creator:media:write'))
        self.assertFalse(limited.has_scope('corvus:calculate:self'))

    def test_owner_boundary_through_http_detail(self):
        foreign = SimpleNamespace(**{**self.admin.__dict__, 'id': 2})
        with patch.object(views, 'get_web_user', return_value=foreign), patch.object(views, 'get_db_session', self.db):
            self.assertEqual(views.recording_detail(self.factory.get('/'), self.session['id']).status_code, 404)
            self.assertEqual(views.recording_detail(self.factory.get('/?summary=1'), self.session['id']).status_code, 404)

    def test_retention_preserves_active_receipts_and_pending_moments(self):
        with self.db() as db:
            self.command(db)
            future = 180 * 86400000 + 200000
            rec.prune_history(db, now_ms=future)
            self.assertIsNotNone(db.execute(rec.select(rec.commands)).first())
            self.assertIsNotNone(db.execute(rec.select(rec.outbox)).first())
            self.command(db, 'end')
            rec.prune_history(db, now_ms=future)
            self.assertIsNone(db.execute(rec.select(rec.commands)).first())
            self.assertIsNotNone(db.execute(rec.select(rec.sessions)).first())
            self.assertIsNotNone(db.execute(rec.select(rec.outbox)).first())

    def test_summary_queries_do_not_select_full_history_documents(self):
        from sqlalchemy import event
        statements = []
        event.listen(self.engine, 'before_cursor_execute', lambda conn, cursor, statement, parameters, context, executemany: statements.append(statement))
        with self.db() as db:
            rec.list_recordings(db, 1)
            rec.recording_summary(db, 1, self.session['id'])
        self.assertTrue(statements)
        self.assertTrue(all('state_json' not in sql for sql in statements))

    def test_html_is_data_and_exports_remain_safe(self):
        state = rec.new_state({}, 100000)
        rec.apply_command(state, {'action': 'mark', 'name': '<script>alert(1)</script>', 'notes': '=SUM(A1)'}, 101000)
        self.assertEqual(state['entries'][0]['name'], '<script>alert(1)</script>')
        self.assertIn("'=SUM(A1)", rec.export_recording(state, 'csv'))
        from pathlib import Path
        source = (Path(__file__).parents[1] / 'static/creator_os/recording.20261103-durable-notes.js').read_text()
        self.assertNotIn('innerHTML', source)
        self.assertIn('textContent', source)

    def test_labs_policy_and_non_admin_enforced(self):
        with override_settings(QUESTLOG_LABS_FEATURE_GRANTS={"creator_os": ["somebody-else"]}):
            self.assertFalse(views.recording_user_allowed(self.admin))
        for field in ("is_banned", "is_disabled"):
            user = SimpleNamespace(**{**self.admin.__dict__, field: True})
            self.assertFalse(views.recording_user_allowed(user))
        self.assertFalse(views.recording_user_allowed(SimpleNamespace(id=2, is_admin=False)))
        self.assertTrue(views.recording_user_allowed(self.admin))

    def test_capture_timestamp_revision_and_receipt(self):
        principal = SimpleNamespace(actor=self.admin, is_token=True, scopes={"creator:recording:write"}, client_key="capture")
        def request(timestamp, revision=1):
            return self.factory.post("/", json.dumps({"action": "mark", "category": "funny", "expected_revision": revision}),
                content_type="application/json", HTTP_IDEMPOTENCY_KEY="http_request1",
                HTTP_X_QUESTLOG_REQUEST_TIMESTAMP=timestamp)
        with patch.object(views, "resolve_api_principal", return_value=principal), patch.object(views, "get_db_session", self.db), patch.object(rec.time, "time", return_value=101):
            self.assertEqual(views.capture_command(request(""), self.session["id"]).status_code, 403)
            self.assertEqual(views.capture_command(request("1"), self.session["id"]).status_code, 403)
            response = views.capture_command(request("101"), self.session["id"])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(json.loads(response.content)["session"]), {"id", "status", "revision", "replayed"})

    def test_browser_csrf(self):
        with override_settings(ROOT_URLCONF="app.creator_os.recording_urls", MIDDLEWARE=['django.middleware.csrf.CsrfViewMiddleware']), patch.object(views, "get_web_user", return_value=self.admin):
            response = Client(enforce_csrf_checks=True).post("/api/creatoros/recordings/", "{}", content_type="application/json")
        self.assertEqual(response.status_code, 403)

    def test_unknown_duplicate_fields_and_nonfinite_json(self):
        for text in ('{"action":"mark","action":"arm"}', '{"x":NaN}', '[]', '{}'):
            request = self.factory.post("/", text, content_type="application/json")
            if text == "{}":
                self.assertEqual(views._body(request), {})
            else:
                with self.assertRaises(rec.RecordingError):
                    views._body(request)

    def test_summary_does_not_return_entries_or_notes(self):
        with self.db() as db:
            self.command(db, notes="private", name="example")
            summary = rec.recording_summary(db, 1, self.session["id"])
            self.assertNotIn("entries", summary)
            self.assertNotIn("notes", summary)
            self.assertNotIn("undo", summary)
            self.assertEqual(summary["entry_count"], 1)
            self.assertLess(len(json.dumps(summary)), 2500)

    def test_one_active_and_finished_session_management(self):
        with self.db() as db:
            with self.assertRaises(rec.RecordingError):
                rec.create_recording(db, 1, {})
            ended = self.command(db, "end")
            payload = {"operation": "duplicate", "expected_revision": ended["revision"], "confirmation": self.session["id"]}
            duplicate = rec.manage_recording(db, 1, self.session["id"], payload)
            self.assertNotEqual(duplicate["id"], self.session["id"])
            payload["operation"] = "delete"
            rec.manage_recording(db, 1, self.session["id"], payload)
            with self.assertRaises(rec.RecordingError):
                rec.owned_recording(db, 1, self.session["id"])

    def test_outbox_failure_does_not_rollback_end_and_keeps_order(self):
        with self.db() as db:
            self.command(db, "boss_toggle")
            ended = self.command(db, "end")
            self.assertEqual(ended["status"], "ended")
            sync = Mock(side_effect=RuntimeError("inbox unavailable"))
            self.assertEqual(rec.deliver_outbox(db, sync), 0)
            self.assertIsNotNone(db.execute(rec.select(rec.outbox)).first())
            self.assertEqual(rec.owned_recording(db, 1, self.session["id"])["active_owner"], None)
            self.assertEqual(rec.deliver_outbox(db, Mock()), 1)

    def test_outbox_later_revisions_do_not_overtake(self):
        with self.db() as db:
            self.command(db)
            self.command(db)
            sync = Mock(side_effect=RuntimeError("inbox unavailable"))
            rec.deliver_outbox(db, sync)
            self.assertEqual(sync.call_count, 1)
            delivered = Mock()
            self.assertEqual(rec.deliver_outbox(db, delivered), 2)
            self.assertEqual(rec.deliver_outbox(db, delivered), 0)

    def test_project_linked_delete_preserves_source_without_blocking_queue(self):
        db = Mock()
        db.execute.return_value.scalar.side_effect = [7, 1]
        entry = {'id': 'entry_owner', 'category': 'clip', 'name': 'Keep source',
                 'notes': '', 'timestamp_ms': 1000}
        with patch('app.creator_os.core.delete_marker') as delete:
            views._sync_creator_moments(db, 1, {'entries': [entry]}, {'id': 'recording_owner', 'entries': []})
            delete.assert_not_called()
        # A retained project source is an acknowledged projection, not an error
        # that can block restoration/undo or future recording moments.

    def test_audit_excludes_private_note_content(self):
        with self.db() as db:
            self.command(db, name="private text", notes="private notes")
            rows = db.execute(rec.select(rec.audits)).mappings().all()
            self.assertEqual(len(rows), 2)
            self.assertNotIn("private", json.dumps([dict(row) for row in rows]))

    def test_atomic_budget_and_separate_emergency_allowance(self):
        with self.db() as db:
            for _ in range(120):
                self.assertTrue(rec.enforce_rate_limit(db, 1, write=True, now_ms=100000))
            self.assertFalse(rec.enforce_rate_limit(db, 1, write=True, now_ms=100000))
            self.assertTrue(rec.enforce_rate_limit(db, 1, write=True, emergency=True, now_ms=100000))
            self.assertTrue(rec.enforce_rate_limit(db, 2, write=True, now_ms=100000))
            self.assertTrue(rec.enforce_rate_limit(db, 1, write=True, now_ms=180000))

    def test_end_closes_segment_even_at_legacy_capacity(self):
        state = rec.new_state({"arm_controls": True}, 100000)
        rec.apply_command(state, {"action": "boss_toggle"}, 101000)
        state["entries"] = [{"id": str(i)} for i in range(rec.MAX_ENTRIES)]
        rec.apply_command(state, {"action": "end"}, 102000)
        self.assertEqual(state["status"], "ended")
        self.assertFalse(rec.public_state(state, 1, 103000)["controls_armed"])
        self.assertIsNone(state["active_segment"])

    def test_manual_pause_meld_cannot_resume_or_restore_grant(self):
        state = rec.new_state({"meld_sync": True, "arm_controls": True}, 100000)
        rec.apply_command(state, {"action": "meld_state", "recording": True}, 101000, external=True)
        rec.apply_command(state, {"action": "pause"}, 102000)
        state = json.loads(json.dumps(state))
        with self.assertRaises(rec.RecordingError):
            rec.apply_command(state, {"action": "meld_state", "recording": True}, 103000, external=True)
        rec.apply_command(state, {"action": "resume"}, 104000)
        with self.assertRaises(rec.RecordingError):
            rec.apply_command(state, {"action": "mark"}, 105000, external=True)
        rec.apply_command(state, {"action": "arm"}, 106000)
        rec.apply_command(state, {"action": "mark"}, 107000, external=True)

    def test_reserve_capacity_for_active_segment(self):
        state = rec.new_state({}, 100000)
        state["entries"] = [{"id": str(i)} for i in range(rec.MAX_ENTRIES - 1)]
        rec.apply_command(state, {"action": "boss_toggle"}, 101000)
        with self.assertRaises(rec.RecordingError):
            rec.apply_command(state, {"action": "mark"}, 102000)
        rec.apply_command(state, {"action": "end"}, 103000)
        self.assertEqual(len(state["entries"]), rec.MAX_ENTRIES)

    def test_timecode_and_capture_ceiling(self):
        for start in ("24:00:00:00", "99:00:00:00"):
            with self.assertRaises(rec.RecordingError):
                rec.new_state({"resolve_start": start}, 100000)
        state = rec.new_state({"arm_controls": True}, 100000)
        self.assertFalse(rec.public_state(state, 1, 100000 + rec.MAX_CAPTURE_MS)["controls_armed"])

    def test_capture_cannot_call_other_tools_or_override_authority(self):
        for payload in ({"action": "arm"}, {"action": "delete"}, {"action": "metadata"},
                        {"action": "mark", "user_id": 2}, {"action": "mark", "url": "http://localhost"},
                        {"action": "mark", "capture_minutes": 1}):
            with self.assertRaises(rec.RecordingError):
                rec.apply_command(rec.new_state({"arm_controls": True}, 100000), payload, 101000, external=True)

    def test_export_download_uses_saved_session_name_for_every_format(self):
        for format in ('json', 'csv', 'txt', 'edl'):
            with self.db() as db:
                if format == 'edl':
                    self.command(db, 'mark', category='item')
            with patch.object(views, 'get_web_user', return_value=self.admin), patch.object(views, 'get_db_session', self.db):
                response = views.recording_export(self.factory.get('/'), self.session['id'], format)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response['Content-Disposition'], f'attachment; filename="Owner.{format}"')
            self.assertNotIn(self.session['id'], response['Content-Disposition'])

    def test_export_filename_unicode_and_unsafe_characters(self):
        self.assertEqual(rec.recording_export_filename('My Test Session', 'json'), 'My Test Session.json')
        self.assertEqual(rec.recording_export_filename('Épée session', 'csv'), 'Épée session.csv')
        unsafe = rec.recording_export_filename('../Boss: "Test"\\run\r\n', 'edl')
        self.assertTrue(unsafe.endswith('.edl'))
        self.assertFalse(any(c in unsafe for c in '<>:"/\\|?*\r\n'))
        self.assertFalse(unsafe.startswith('.'))
        self.assertEqual(rec.recording_export_filename('CON', 'txt'), '_CON.txt')
        self.assertEqual(rec.recording_export_filename('...', 'json'), 'Recording session.json')
        self.assertLessEqual(len(rec.recording_export_filename('⚔' * 200, 'json').encode()), 190)

    def test_unicode_session_name_uses_utf8_download_header(self):
        with self.db() as db:
            self.command(db, 'metadata', name='Épée session')
        with patch.object(views, 'get_web_user', return_value=self.admin), patch.object(views, 'get_db_session', self.db):
            response = views.recording_export(self.factory.get('/'), self.session['id'], 'json')
        self.assertEqual(response.status_code, 200)
        self.assertIn("filename*=utf-8''%C3%89p%C3%A9e%20session.json", response['Content-Disposition'])

    def test_action_specific_schema_rejects_ignored_authority_fields(self):
        for payload in ({'action': 'mark', 'fps': 24}, {'action': 'disarm', 'name': 'changed'},
                        {'action': 'meld_state', 'recording': True, 'notes': 'hidden'},
                        {'action': ['mark']}, {'action': 'mark', 'category': []}):
            with self.assertRaises(rec.RecordingError):
                rec.apply_command(rec.new_state({}, 100000), payload, 101000)


if __name__ == "__main__":
    unittest.main()
