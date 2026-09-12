import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

from django.contrib.auth.models import AnonymousUser
from django.conf import settings
from django.middleware.csrf import _get_new_csrf_string
from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.views_soulslike import (
    api_sl_manual_start,
    api_sl_pause_session,
    api_sl_resume_session,
    api_sl_stop_session,
)


class _Result:
    def __init__(self, row=None, rowcount=0):
        self._row = row
        self.rowcount = rowcount

    def fetchone(self):
        return self._row


class _ManualSessionDb:
    def __init__(self):
        self.timing_mode = 'listener'
        self.session_start_ts = None
        self.session_deaths = 4
        self.stop_params = None
        self.commits = 0

    def execute(self, statement, params):
        sql = ' '.join(str(statement).split())
        if sql.startswith(
            'SELECT id, death_count, timing_mode, session_start_ts, '
            'session_death_count, is_paused'
        ):
            return _Result(row=(
                81,
                27,
                self.timing_mode,
                self.session_start_ts,
                self.session_deaths,
                0,
                'err',
            ))
        if sql.startswith(
            "UPDATE sl_collection_sessions SET timing_mode='manual'"
        ):
            self.timing_mode = 'manual'
            self.session_start_ts = params['now']
            self.session_deaths = 0
            return _Result(rowcount=1)
        if sql.startswith(
            'SELECT id, death_count, timing_mode, session_start_ts'
        ):
            return _Result(row=(
                81,
                27,
                self.timing_mode,
                self.session_start_ts,
            ))
        if sql.startswith('UPDATE sl_collection_sessions SET'):
            self.timing_mode = 'listener'
            self.session_start_ts = None
            self.session_deaths = 0
            self.stop_params = params
            return _Result(rowcount=1)
        raise AssertionError(f'Unexpected SQL: {sql}')

    def commit(self):
        self.commits += 1


@contextmanager
def _session(db):
    yield db


class SoulslikeManualSessionTests(SimpleTestCase):
    def test_manual_start_then_stop_returns_authoritative_client_state(self):
        db = _ManualSessionDb()
        factory = RequestFactory()

        start_request = factory.post(
            '/api/soulslike/session/run-token/manual-start/',
            data=json.dumps({}),
            content_type='application/json',
        )
        start_request.session = {}
        with patch(
            'app.questlog_web.helpers.get_web_user',
            return_value=SimpleNamespace(id=7),
        ), patch(
            'app.questlog_web.views_soulslike.get_db_session',
            side_effect=lambda: _session(db),
        ), patch(
            'app.questlog_web.views_soulslike.time.time',
            return_value=1_000,
        ), patch(
            'app.questlog_web.views_soulslike.open_play_session',
            return_value=('play-one', True),
        ):
            start_response = api_sl_manual_start(start_request, 'run-token')

        start_payload = json.loads(start_response.content)
        self.assertEqual(start_response.status_code, 200)
        self.assertTrue(start_payload['session_started'])
        self.assertEqual(start_payload['timing_mode'], 'manual')
        self.assertEqual(start_payload['session_start_ts'], 1_000)
        self.assertEqual(start_payload['play_session_id'], 'play-one')
        self.assertEqual(db.timing_mode, 'manual')

        stop_request = factory.post(
            '/api/soulslike/session/run-token/stop-session/',
            data=json.dumps({}),
            content_type='application/json',
        )
        stop_request.session = {'web_user_id': 7}
        stop_request.user = AnonymousUser()
        csrf_token = _get_new_csrf_string()
        stop_request.COOKIES[settings.CSRF_COOKIE_NAME] = csrf_token
        stop_request.META['HTTP_X_CSRFTOKEN'] = csrf_token
        with patch(
            'app.questlog_web.views_soulslike.get_db_session',
            side_effect=lambda: _session(db),
        ), patch(
            'app.questlog_web.views_soulslike.time.time',
            return_value=1_120,
        ), patch(
            'app.questlog_web.views_soulslike.close_play_session',
            return_value=('play-one', True),
        ), patch('app.questlog_web.views_soulslike.sse_publish'):
            stop_response = api_sl_stop_session(stop_request, 'run-token')

        stop_payload = json.loads(stop_response.content)
        self.assertEqual(stop_response.status_code, 200)
        self.assertFalse(stop_payload['session_started'])
        self.assertEqual(stop_payload['timing_mode'], 'listener')
        self.assertEqual(stop_payload['session_deaths'], 0)
        self.assertEqual(stop_payload['play_session_id'], 'play-one')
        self.assertEqual(db.stop_params['manual_elapsed'], 120)
        self.assertEqual(db.timing_mode, 'listener')
        self.assertIsNone(db.session_start_ts)
        self.assertEqual(db.commits, 2)

    def test_pause_and_resume_preserve_manual_session_clocks(self):
        class PauseDb:
            def __init__(self):
                self.paused = False
                self.pause_params = None
                self.resume_params = None

            def execute(self, statement, params):
                sql = ' '.join(str(statement).split())
                if sql.startswith('SELECT id, timing_mode, session_start_ts'):
                    return _Result(row=(
                        81, 'manual', 1_000, 1_050, 0,
                        30, 30, 10, 45, int(self.paused),
                    ))
                if 'SET is_paused=1' in sql:
                    self.paused = True
                    self.pause_params = params
                    return _Result(rowcount=1)
                if sql.startswith('SELECT id, timing_mode, is_paused'):
                    return _Result(row=(81, 'manual', int(self.paused), 150, 150, 80))
                if 'SET is_paused=0' in sql:
                    self.paused = False
                    self.resume_params = params
                    return _Result(rowcount=1)
                raise AssertionError(f'Unexpected SQL: {sql}')

            def commit(self):
                pass

        db = PauseDb()
        factory = RequestFactory()

        def request(path):
            result = factory.post(path, data='{}', content_type='application/json')
            result.session = {'web_user_id': 7}
            result.user = AnonymousUser()
            csrf = _get_new_csrf_string()
            result.COOKIES[settings.CSRF_COOKIE_NAME] = csrf
            result.META['HTTP_X_CSRFTOKEN'] = csrf
            return result

        with patch(
            'app.questlog_web.views_soulslike.get_db_session',
            side_effect=lambda: _session(db),
        ), patch(
            'app.questlog_web.views_soulslike.time.time', return_value=1_120,
        ), patch('app.questlog_web.views_soulslike.sse_publish'):
            pause_response = api_sl_pause_session(
                request('/api/soulslike/session/run-token/pause/'), 'run-token'
            )

        paused = json.loads(pause_response.content)
        self.assertEqual(paused['session_state'], 'paused')
        self.assertEqual(paused['session_sec'], 150)
        self.assertEqual(paused['streak_sec'], 80)
        self.assertEqual(db.pause_params['manual_elapsed'], 120)
        self.assertEqual(db.pause_params['life_elapsed'], 70)

        with patch(
            'app.questlog_web.views_soulslike.get_db_session',
            side_effect=lambda: _session(db),
        ), patch(
            'app.questlog_web.views_soulslike.time.time', return_value=1_500,
        ), patch('app.questlog_web.views_soulslike.sse_publish'):
            resume_response = api_sl_resume_session(
                request('/api/soulslike/session/run-token/resume/'), 'run-token'
            )

        resumed = json.loads(resume_response.content)
        self.assertEqual(resumed['session_state'], 'running')
        self.assertEqual(resumed['timer_rebase'], {'session_sec': 150, 'streak_sec': 80})
        self.assertEqual(db.resume_params['start_ts'], 1_500)
        self.assertEqual(db.resume_params['life_ts'], 1_500)

    def test_run_page_exposes_pause_and_resume_controls(self):
        from pathlib import Path
        source = (
            Path(__file__).parent
            / 'questlog_web/templates/questlog_web/sl_run_detail.html'
        ).read_text(encoding='utf-8')
        self.assertIn('id="pause-session-btn"', source)
        self.assertIn('id="resume-session-btn"', source)
        self.assertIn("'/pause/'", source)
        self.assertIn("'/resume/'", source)
