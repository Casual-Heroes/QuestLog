"""Disposable synthetic records and native grant tests, never production data."""
import json
from unittest.mock import patch

from django.test import SimpleTestCase
from jsonschema import Draft202012Validator
from sqlalchemy import event, text

from . import status, views, reads, service
from .openapi_status import document
from .protocol import SCOPES, TrackerError
from .tests import TrackerTests


class StatusTests(SimpleTestCase):
    db = TrackerTests.db
    authorization = TrackerTests.authorization
    issue = TrackerTests.issue

    def setUp(self):
        TrackerTests.setUp(self)
        with self.engine.begin() as db:
            for field in status.SESSION_FIELDS:
                if field not in reads.JOURNEY_COLUMNS:
                    kind = 'TEXT' if field in ('rage_name', 'last_attempted_boss', 'last_attempted_boss_key') else 'INTEGER'
                    db.execute(text(f'ALTER TABLE sl_collection_sessions ADD COLUMN {field} {kind}'))
            db.execute(text('ALTER TABLE sl_session_bosses ADD COLUMN defeated_at INTEGER'))
            db.execute(text('CREATE TABLE sl_death_events (id INTEGER PRIMARY KEY,session_id INTEGER,boss_name TEXT,boss_key TEXT,area_name TEXT,died_at INTEGER,life_duration_sec INTEGER)'))
            db.execute(text('CREATE TABLE sl_collection_item_status (id INTEGER PRIMARY KEY,session_id INTEGER,item_name TEXT,item_type TEXT,is_collected INTEGER,collected_at INTEGER,collection_method TEXT)'))
            db.execute(text("UPDATE sl_collection_sessions SET lifetime_playtime_sec=600,session_death_count=1,listener_session_sec=599,app_streak_sec=5,longest_life_sec=10,rage_pct=100,hollow_streak=3,time_in_hollow_sec=20,listener_game_running=0"))
            db.execute(text("INSERT INTO sl_death_events VALUES (1,1,'Boss','boss',NULL,1700000000,25),(2,1,NULL,NULL,'Field',1700000010,5),(3,2,'Private','foreign',NULL,1700000020,9)"))
            db.execute(text("INSERT INTO sl_collection_item_status VALUES (1,1,'Synthetic item','weapon',NULL,NULL,'manual'),(2,2,'Private item','weapon',1,NULL,'manual')"))
        with self.db() as db:
            self.public = reads.resource_id(db, 1, 'journey', 'err', 1)
            self.foreign = reads.resource_id(db, 2, 'journey', 'err', 2)
            self.token, _ = self.issue(db, scope=SCOPES[2])

    def read(self, section='summary', query=None, owner=1, public=None):
        with self.db() as db:
            return status.read(db, owner, public or self.public, section, query or {})

    def request(self, token=None, section='summary', query=None, method='get', **headers):
        request = getattr(self.factory, method)('/status/', data=query or {},
            HTTP_AUTHORIZATION='Bearer '+(token or self.token['access_token']),
            HTTP_X_APP_VERSION='1.0.23', HTTP_X_QUESTLOG_PROTOCOL='1', **headers)
        with patch.object(views, 'session', self.db):
            return views.tracker_status(request, self.public, section)

    def test_exact_schemas_for_summary_and_every_page(self):
        spec = document()
        with patch.object(reads, 'data_version', return_value='2.3.8.1'):
            for section in ('summary', *status.CHILDREN):
                result = self.read(section)
                path = status.ROOT+'me/journeys/{journey_id}/status/'+('' if section=='summary' else section+'/')
                schema = spec['paths'][path]['get']['responses']['200']['content']['application/json']['schema']
                Draft202012Validator(schema).validate(result)
                self.assertNotIn('Private', json.dumps(result))

    def test_counters_missing_history_fury_and_no_fabricated_events(self):
        result = self.read()
        self.assertEqual(result['total_deaths'], 3)
        self.assertEqual(result['boss_deaths_total'], 1)
        self.assertEqual(result['non_boss_deaths_total'], 2)
        self.assertEqual(result['deaths_per_boss'], {'boss': 1})
        self.assertEqual(result['defeated_bosses'], 1)
        self.assertEqual(result['overall_deaths_per_boss'], 3.0)
        self.assertEqual(result['history']['totals_without_retained_events'], 1)
        self.assertIsNone(self.read('deaths')['items'][0]['recorded_counters'])
        self.assertEqual(result['fury']['hollow_streak'], 3)
        self.assertEqual(result['fury']['percentage'], 100)
        self.assertIsNone(self.read('collections')['items'][0]['collected'])

    def test_rate_threshold_zero_missing_and_exact_boundary(self):
        with self.db() as db:
            row = dict(reads._journey(db, 1, self.public))
            extra = db.execute(text('SELECT '+','.join(status.SESSION_FIELDS)+' FROM sl_collection_sessions WHERE id=1')).mappings().one()
            row.update(extra)
        for seconds in (0, 1, 30, 599, 600, 601, None):
            value = status.clocks({**row, 'listener_session_sec': seconds, 'lifetime_playtime_sec': seconds}, self.now)
            if seconds is None or seconds==0:
                self.assertIsNone(value['session_deaths_per_hour'])
                self.assertIsNone(value['run_deaths_per_hour'])
            else:
                self.assertEqual(value['run_deaths_per_hour'], round(3*3600/seconds, 1))
                self.assertEqual(value['session_deaths_per_hour'], round(3600/seconds, 1))
        value = status.clocks({**row, 'listener_session_sec': 30, 'lifetime_playtime_sec': 3600}, self.now)
        self.assertEqual(value['session_deaths_per_hour'], 120.0)
        self.assertEqual(value['run_deaths_per_hour'], 3.0)
        value = status.clocks({**row, 'session_death_count': 0, 'death_count': 0}, self.now)
        self.assertEqual(value['session_deaths_per_hour'], 0.0)
        self.assertEqual(value['run_deaths_per_hour'], 0.0)

    def test_cursor_bound_to_owner_journey_section_revision(self):
        first = self.read('deaths', {'limit': '1'})
        cursor = first['next_cursor']
        second = self.read('deaths', {'cursor': cursor, 'expected_revision': first['progress_revision']})
        self.assertNotEqual(first['items'][0]['id'], second['items'][0]['id'])
        with self.assertRaises(TrackerError):
            self.read('bosses', {'cursor': cursor})
        with self.db() as db:
            db.execute(text('UPDATE sl_collection_item_status SET is_collected=1 WHERE id=1'))
        with self.assertRaises(TrackerError) as caught:
            self.read('deaths', {'cursor': cursor})
        self.assertEqual(caught.exception.status, 409)

    def test_owner_deleted_scope_method_and_no_credential_fallback(self):
        with self.assertRaises(TrackerError) as caught:
            self.read(public=self.foreign)
        self.assertEqual(caught.exception.status, 404)
        self.assertEqual(self.request().status_code, 200)
        self.assertEqual(self.request()['Cache-Control'], 'no-store')
        self.assertEqual(self.request(method='post').status_code, 405)
        self.assertEqual(self.request(token='legacy').status_code, 401)
        self.assertEqual(self.request(HTTP_X_OWNER_USER='2').status_code, 400)
        with self.db() as db:
            other, _ = self.issue(db, scope=SCOPES[0])
        self.assertEqual(self.request(token=other['access_token']).status_code, 403)
        with self.db() as db:
            db.execute(text('UPDATE sl_collection_sessions SET is_archived=2 WHERE id=1'))
        self.assertEqual(self.request().status_code, 404)

    def test_gameplay_projection_emits_only_selects_and_bounds_rows(self):
        statements = []
        def observe(conn, cursor, sql, params, context, many):
            statements.append(sql.strip().upper())
        event.listen(self.engine, 'before_cursor_execute', observe)
        try:
            self.read()
        finally:
            event.remove(self.engine, 'before_cursor_execute', observe)
        self.assertTrue(statements)
        self.assertTrue(all(sql.startswith('SELECT') for sql in statements))
        with patch.object(status, 'MAX_ROWS', 1), self.assertRaises(TrackerError) as caught:
            self.read()
        self.assertEqual(caught.exception.code, 'snapshot_capacity_exceeded')

    def test_pause_end_grace_reconnect_epochs_and_no_wall_clock_run_duration(self):
        with self.db() as db:
            row = dict(db.execute(text('SELECT '+','.join(status.SESSION_FIELDS)+' FROM sl_collection_sessions WHERE id=1')).mappings().one())
        row.update(is_paused=0, listener_game_running=1, listener_last_ping=self.now-2,
            session_start_ts=self.now-100, current_life_start=self.now-5)
        value = status.clocks(row, self.now)
        self.assertEqual(value['session_sec'], 601)
        self.assertEqual(value['run_duration_sec'], 602)
        self.assertEqual(value['streak_sec'], 7)
        self.assertEqual(value['timer_command'], 'run')
        value = status.clocks({**row, 'is_paused': 1}, self.now)
        self.assertEqual(value['timer_command'], 'hold')
        self.assertEqual(value['run_duration_sec'], 600)
        value = status.clocks({**row, 'ended_at': self.now}, self.now)
        self.assertEqual(value['state'], 'ended')
        self.assertEqual(value['run_duration_sec'], 600)
        value = status.clocks({**row, 'listener_last_ping': self.now-301}, self.now)
        self.assertEqual(value['session_deaths'], 0)
        self.assertTrue(value['sitting_boundary_expired'])

    def test_invalid_unicode_limits_and_overrides_fail_closed(self):
        for raw in ('²', '-1', '0', '51', '1.0'):
            with self.assertRaises(TrackerError):
                self.read('deaths', {'limit': raw})
        self.assertEqual(self.request(query={'owner': '2'}).status_code, 400)

    def test_revoke_during_projection_suppresses_private_response(self):
        original = status.read
        def revoke_after_read(db, *args, **kwargs):
            result = original(db, *args, **kwargs)
            service.revoke(db, {'client_id': 'alfador-tracker-windows',
                'token': self.token['refresh_token'], 'token_type_hint': 'refresh_token'})
            return result
        with patch.object(status, 'read', side_effect=revoke_after_read):
            response = self.request()
        self.assertEqual(response.status_code, 401)
        self.assertNotIn('total_deaths', json.loads(response.content))

    def test_public_descriptor_is_not_a_private_acceptance_claim(self):
        request = self.factory.get('/api/v1/alfador-tracker/status-manifest/')
        with patch.object(views, 'session', self.db):
            response = views.status_manifest(request)
        descriptor = json.loads(response.content)
        self.assertEqual(descriptor['required_scope'], SCOPES[2])
        self.assertEqual(descriptor['rate_eligibility_seconds'], 1)
        self.assertFalse(descriptor['writes'])
        self.assertEqual(descriptor['activation_evidence'], 'runtime_registration_only_not_acceptance_receipt')

    def test_overall_metric_zero_unknown_rounding_and_duplicate_clear_rules(self):
        cleared = {'boss_key': 'encounter-a', 'is_defeated': 1, 'defeated_at': None}
        other = {**cleared, 'boss_key': 'encounter-b'}
        self.assertEqual(status.overall_death_metric(7, [cleared, other]), (2, 3.5))
        self.assertEqual(status.overall_death_metric(1, [cleared, other, {**cleared, 'boss_key': 'encounter-c'}]), (3, 0.3))
        self.assertEqual(status.overall_death_metric(7, []), (0, None))
        self.assertEqual(status.overall_death_metric(None, [cleared]), (1, None))
        self.assertEqual(status.overall_death_metric(0, [cleared]), (1, 0.0))
        self.assertEqual(status.overall_death_metric(7, [cleared, cleared]), (1, 7.0))
        self.assertEqual(status.overall_death_metric(7, [{**cleared, 'boss_key': None}]), (None, None))
        self.assertEqual(status.overall_death_metric(7, [cleared, {**cleared, 'is_defeated': 0}]), (None, None))
        self.assertEqual(status.overall_death_metric(7, [
            {**cleared, 'boss_key': 'Margit, the Fell Omen (Leyndell, Royal Capital)'},
            {**cleared, 'boss_key': 'Morgott, the Omen King (Leyndell, Royal Capital)'}]), (1, 7.0))

    def test_reversal_does_not_become_a_ghost_clear_from_old_timestamp(self):
        with self.db() as db:
            db.execute(text('UPDATE sl_session_bosses SET is_defeated=0,defeated_at=1700000000 WHERE session_id=1'))
        self.assertEqual(self.read()['defeated_bosses'], 0)
        self.assertIsNone(self.read()['overall_deaths_per_boss'])
        self.assertFalse(self.read('bosses')['items'][0]['is_defeated'])

    def test_imported_total_changes_scalar_without_fabricating_history(self):
        before = self.read()
        with self.db() as db:
            db.execute(text('UPDATE sl_collection_sessions SET death_count=2544 WHERE id=1'))
        after = self.read()
        self.assertEqual(after['overall_deaths_per_boss'], 2544.0)
        self.assertEqual(after['boss_deaths_total'], before['boss_deaths_total'])
        self.assertEqual(after['history']['retained_events'], before['history']['retained_events'])
        self.assertNotEqual(after['progress_revision'], before['progress_revision'])
