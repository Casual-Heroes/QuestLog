import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from django.conf import settings
from django.middleware.csrf import _get_new_csrf_string
from django.template.loader import get_template, render_to_string
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from app.questlog_web.soulslike_reopen import ReopenRejected, reopen_owned_journey
from app.questlog_web.views_soulslike import api_sl_session_reopen


class JourneyReopenTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.db = Session(self.engine)
        self.addCleanup(self.engine.dispose)
        self.addCleanup(self.db.close)
        statements = [
            '''CREATE TABLE sl_collection_sessions (
                id INTEGER PRIMARY KEY, user_id INTEGER, session_token TEXT,
                ended_at INTEGER, is_archived INTEGER, is_hardcore INTEGER,
                leaderboard_submitted_at INTEGER, death_count INTEGER,
                lifetime_playtime_sec INTEGER, build_id INTEGER, game TEXT,
                game_mode TEXT, session_start_ts INTEGER, current_life_start INTEGER,
                hollow_entered_at INTEGER, listener_game_running INTEGER,
                listener_last_ping INTEGER, game_stopped_at INTEGER,
                is_paused INTEGER, session_paused_at INTEGER)''',
            'CREATE TABLE sl_tournament_entries (session_id INTEGER)',
            'CREATE TABLE sl_leaderboard_entries (session_id INTEGER)',
            '''CREATE TABLE web_legacy_records (user_id INTEGER, source_type TEXT,
                source_id TEXT, is_public INTEGER)''',
            'CREATE TABLE sl_session_bosses (session_id INTEGER, is_defeated INTEGER)',
            '''CREATE TABLE sl_run_build_segments (id INTEGER PRIMARY KEY,
                session_id INTEGER, game_key TEXT, build_id INTEGER,
                build_version INTEGER, payload_json TEXT, capture_source TEXT,
                starts_at INTEGER, ends_at INTEGER, death_count_start INTEGER,
                death_count_end INTEGER, listener_seconds_start INTEGER,
                listener_seconds_end INTEGER, bosses_defeated_start INTEGER,
                bosses_defeated_end INTEGER)''',
            '''INSERT INTO sl_collection_sessions VALUES
                (11,1,'owned',200,1,0,NULL,37,600,9,'elden_ring','err',
                 100,120,130,1,199,200,1,190),
                (12,2,'foreign',200,0,0,NULL,5,80,8,'elden_ring','vanilla',
                 100,120,NULL,0,199,200,0,NULL)''',
            "INSERT INTO web_legacy_records VALUES (1,'soulslike_run','owned',1), (2,'soulslike_run','foreign',1)",
            'INSERT INTO sl_session_bosses VALUES (11,1),(11,0)',
            '''INSERT INTO sl_run_build_segments VALUES
                (1,11,'err',9,3,'{}','run_start',100,200,0,37,0,600,0,1)''',
        ]
        for sql in statements:
            self.db.execute(text(sql))
        self.db.commit()

    def reopen(self, token='owned', uid=1):
        return reopen_owned_journey(self.db, user_id=uid, token=token, now=1000)

    def row(self):
        return dict(self.db.execute(text('SELECT * FROM sl_collection_sessions WHERE id=11')).mappings().one())

    def test_reopen_preserves_progress_identity_totals_and_closed_evidence(self):
        before = self.row()
        closed = dict(self.db.execute(text('SELECT * FROM sl_run_build_segments WHERE id=1')).mappings().one())
        result, sid = self.reopen()
        self.db.commit()
        self.assertEqual((result, sid), ({'ok': True, 'already_open': False}, 11))
        after = self.row()
        for key in ('id', 'user_id', 'session_token', 'death_count', 'lifetime_playtime_sec', 'build_id', 'game', 'game_mode'):
            self.assertEqual(after[key], before[key], key)
        for key in ('ended_at', 'session_start_ts', 'current_life_start', 'hollow_entered_at', 'listener_last_ping', 'game_stopped_at', 'session_paused_at'):
            self.assertIsNone(after[key], key)
        for key in ('is_archived', 'is_paused', 'listener_game_running'):
            self.assertEqual(after[key], 0, key)
        self.assertEqual(dict(self.db.execute(text('SELECT * FROM sl_run_build_segments WHERE id=1')).mappings().one()), closed)
        continuation = self.db.execute(text('SELECT * FROM sl_run_build_segments WHERE id=2')).mappings().one()
        self.assertEqual((continuation['starts_at'], continuation['build_version'], continuation['death_count_start'], continuation['listener_seconds_start'], continuation['bosses_defeated_start']), (1000, 3, 37, 600, 1))
        self.assertEqual(self.db.execute(text('SELECT SUM(is_defeated) FROM sl_session_bosses')).scalar(), 1)
        self.assertEqual(self.db.execute(text("SELECT COUNT(*) FROM web_legacy_records WHERE user_id=1")).scalar(), 0)
        self.assertEqual(self.db.execute(text("SELECT is_public FROM web_legacy_records WHERE user_id=2")).scalar(), 1)

    def test_repeat_is_idempotent(self):
        self.reopen()
        before = self.row()
        result, _ = self.reopen()
        self.assertTrue(result['already_open'])
        self.assertEqual(self.row(), before)
        self.assertEqual(self.db.execute(text('SELECT COUNT(*) FROM sl_run_build_segments')).scalar(), 2)

    def test_repeat_repairs_stale_private_completion_without_resetting_progress(self):
        self.db.execute(text('UPDATE sl_collection_sessions SET ended_at=NULL WHERE id=11'))
        self.db.execute(text('UPDATE web_legacy_records SET is_public=0 WHERE user_id=1'))
        before=self.row()
        self.assertTrue(self.reopen()[0]['already_open'])
        self.assertEqual(self.row(),before)
        self.assertEqual(self.db.execute(text('SELECT COUNT(*) FROM web_legacy_records WHERE user_id=1')).scalar(),0)
        self.assertEqual(self.db.execute(text('SELECT COUNT(*) FROM web_legacy_records WHERE user_id=2')).scalar(),1)

    def test_no_unproven_completion_deduction_or_unrelated_reward_changes(self):
        for statement in (
            'CREATE TABLE web_users (id INTEGER,legacy_score INTEGER,hero_points INTEGER,web_xp INTEGER)',
            'INSERT INTO web_users VALUES (1,53,20,300)',
            'CREATE TABLE web_legacy_events (id INTEGER,user_id INTEGER,points INTEGER,action_type TEXT,ref_id TEXT)',
            "INSERT INTO web_legacy_events VALUES (1,1,53,'post_liked','owned')",
            'CREATE TABLE web_xp_events (id INTEGER,user_id INTEGER,xp INTEGER,action_type TEXT,ref_id TEXT)',
            "INSERT INTO web_xp_events VALUES (1,1,100,'sl_run_complete','11')",
        ):
            self.db.execute(text(statement))
        tables=('web_users','web_legacy_events','web_xp_events')
        before={table:self.db.execute(text(f'SELECT * FROM {table}')).all() for table in tables}
        self.reopen()
        after={table:self.db.execute(text(f'SELECT * FROM {table}')).all() for table in tables}
        self.assertEqual(after,before)

    def test_history_hides_old_reopen_card_for_owner_and_public_until_recompleted(self):
        from app.questlog_web.legacy_history import legacy_history_for_user
        for field,kind in (
            ('id','INTEGER'),('record_type','TEXT'),('title','TEXT'),('summary','TEXT'),
            ('game_name','TEXT'),('image_url','TEXT'),('record_url','TEXT'),
            ('legacy_points','INTEGER'),('occurred_at','INTEGER')):
            self.db.execute(text(f'ALTER TABLE web_legacy_records ADD COLUMN {field} {kind}'))
        self.db.execute(text("UPDATE web_legacy_records SET id=user_id,record_type='run',title='Completed fixture',legacy_points=0,occurred_at=1"))
        self.db.execute(text('UPDATE sl_collection_sessions SET ended_at=NULL WHERE id=11'))
        for include_private in (False,True):
            self.assertEqual(legacy_history_for_user(self.db,1,include_private=include_private)['total'],0)
            self.assertEqual(legacy_history_for_user(self.db,2,include_private=include_private)['total'],1)
        self.db.execute(text('UPDATE sl_collection_sessions SET ended_at=200 WHERE id=11'))
        self.assertEqual(legacy_history_for_user(self.db,1,include_private=True)['total'],1)

    def test_foreign_missing_and_deleted_are_indistinguishable(self):
        self.db.execute(text('UPDATE sl_collection_sessions SET is_archived=2 WHERE id=11'))
        for token in ('owned', 'foreign', 'missing'):
            with self.subTest(token=token), self.assertRaises(ReopenRejected) as caught:
                self.reopen(token)
            self.assertEqual(caught.exception.status, 404)
            self.assertEqual(str(caught.exception), 'Journey not found.')

    def test_competitive_records_rejected_without_mutation(self):
        for column in ('is_hardcore', 'leaderboard_submitted_at'):
            with self.subTest(column=column):
                self.db.execute(text(f'UPDATE sl_collection_sessions SET {column}=1 WHERE id=11'))
                before = self.row()
                with self.assertRaises(ReopenRejected):
                    self.reopen()
                self.assertEqual(self.row(), before)
                self.db.rollback()
        self.db.execute(text('INSERT INTO sl_tournament_entries VALUES (11)'))
        with self.assertRaises(ReopenRejected):
            self.reopen()
        self.assertEqual(self.row()['ended_at'], 200)

    def test_legacy_leaderboard_entry_without_timestamp_is_protected(self):
        self.db.execute(text('INSERT INTO sl_leaderboard_entries VALUES (11)'))
        with self.assertRaises(ReopenRejected):
            self.reopen()
        self.assertEqual(self.row()['ended_at'], 200)

    def test_optional_history_tables_not_required(self):
        for table in ('sl_run_build_segments', 'web_legacy_records', 'sl_tournament_entries', 'sl_leaderboard_entries'):
            self.db.execute(text(f'DROP TABLE {table}'))
        self.assertTrue(self.reopen()[0]['ok'])

    def test_transaction_rollback_restores_everything(self):
        before = self.row()
        self.reopen()
        self.db.rollback()
        self.assertEqual(self.row(), before)
        self.assertEqual(self.db.execute(text('SELECT COUNT(*) FROM sl_run_build_segments')).scalar(), 1)

    def request(self, method='post', csrf=True, owner=1):
        request = getattr(RequestFactory(), method)('/api/soulslike/session/owned/reopen/')
        request.session = {}
        if csrf:
            secret = _get_new_csrf_string()
            request.COOKIES[settings.CSRF_COOKIE_NAME] = secret
            request.META['HTTP_X_CSRFTOKEN'] = secret

        @contextmanager
        def db_session():
            yield self.db

        with patch('app.questlog_web.helpers.get_web_user', return_value=SimpleNamespace(id=owner) if owner else None), patch('app.questlog_web.views_soulslike.get_db_session', db_session):
            return api_sl_session_reopen(request, 'owned')

    def test_api_requires_login_post_csrf_and_owner(self):
        for kwargs, status in (({'owner': None}, 401), ({'method': 'get'}, 405), ({'csrf': False}, 403), ({'owner': 2}, 404)):
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.request(**kwargs).status_code, status)
        self.assertEqual(self.row()['ended_at'], 200)

    def test_api_success_is_uncached_and_route_registered(self):
        response = self.request()
        self.assertEqual(response.status_code, 200)
        self.assertTrue(json.loads(response.content)['ok'])
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(resolve('/api/soulslike/session/owned/reopen/').func, api_sl_session_reopen)

    def test_templates_compile_and_card_offers_reopen_only_when_completed(self):
        get_template('questlog_web/sl_run_detail.html')
        get_template('questlog_web/sl_runs.html')
        template = 'questlog_web/partials/sl_personal_run_card.html'
        self.assertIn('js-reopen-run', render_to_string(template, {'run': {'is_active': False, 'token': 'owned'}}))
        self.assertNotIn('js-reopen-run', render_to_string(template, {'run': {'is_active': True, 'token': 'owned'}}))
