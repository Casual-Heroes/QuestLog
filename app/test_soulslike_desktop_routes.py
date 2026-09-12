import json
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve

from app.questlog_web.views_pages import (
    api_sl_build_history_desktop,
    api_sl_err_enkindling,
    api_tracker_download,
    listener_auth_page,
)


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows

    def fetchone(self):
        return self.rows[0] if self.rows else None


class _EnkindlingDb:
    def execute(self, statement):
        if 'sl_err_enkindling_system' in str(statement):
            return _Rows([('system', 'description')])
        return _Rows([
            (
                'Enduring', 'Endurance', 'old common text', '', '',
                '{"type":"equip_load_mult","value":9.99}', None, None,
            ),
        ])


@contextmanager
def _enkindling_session():
    yield _EnkindlingDb()


class _ListenerAuthDb:
    def execute(self, statement, params=None):
        if 'SELECT listener_api_key' in str(statement):
            return _Rows([('ql_existing_key',)])
        return _Rows([])

    def commit(self):
        return None


@contextmanager
def _listener_auth_session():
    yield _ListenerAuthDb()


class SoulslikeDesktopRouteTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_desktop_build_collection_route(self):
        match = resolve('/api/soulslike/desktop/builds/')
        self.assertEqual(match.url_name, 'api_sl_builds_desktop')

    def test_desktop_build_detail_accepts_numeric_id(self):
        match = resolve('/api/soulslike/desktop/builds/11/')
        self.assertEqual(match.url_name, 'api_sl_build_detail_desktop')
        self.assertEqual(match.kwargs['build_ref'], '11')

    def test_desktop_build_detail_accepts_share_token(self):
        match = resolve('/api/soulslike/desktop/builds/MlVgxXshnxZO2w/')
        self.assertEqual(match.url_name, 'api_sl_build_detail_desktop')
        self.assertEqual(match.kwargs['build_ref'], 'MlVgxXshnxZO2w')

    def test_desktop_build_history_accepts_id_or_share_token(self):
        for build_ref in ('11', 'MlVgxXshnxZO2w'):
            with self.subTest(build_ref=build_ref):
                match = resolve(
                    f'/api/soulslike/desktop/builds/{build_ref}/history/'
                )
                self.assertEqual(
                    match.url_name, 'api_sl_build_history_desktop'
                )
                self.assertIs(match.func, api_sl_build_history_desktop)
                self.assertEqual(match.kwargs['build_ref'], build_ref)

    def test_desktop_delete_route_remains_separate(self):
        match = resolve('/api/soulslike/desktop/builds/11/delete/')
        self.assertEqual(match.url_name, 'api_sl_build_delete_desktop')
        self.assertEqual(match.kwargs['build_id'], 11)

    def test_tracker_download_serves_current_release(self):
        request = self.factory.get('/ql/api/tracker/download/')
        with patch('app.db.get_db_session', side_effect=RuntimeError):
            response = api_tracker_download(request)
        payload = json.loads(response.content)
        self.assertEqual(
            payload['url'], '/downloads/EldenTracker-1.2.1d.zip'
        )
        template = (
            Path(__file__).parent
            / 'questlog_web/templates/questlog_web/soulslike_tracker.html'
        ).read_text(encoding='utf-8')
        self.assertIn('EldenTracker-1.2.1d.zip', template)
        self.assertNotIn('EldenTracker-1.2.1c.zip', template)

    def test_run_delete_route_is_shared_with_desktop_sync(self):
        match = resolve('/api/soulslike/session/example-run/delete/')
        self.assertEqual(match.url_name, 'api_sl_delete_run')
        self.assertEqual(match.kwargs['token'], 'example-run')

    def test_err_enkindling_routes_are_registered(self):
        self.assertEqual(
            resolve('/api/soulslike/err/enkindling/').url_name,
            'api_sl_err_enkindling',
        )
        self.assertEqual(
            resolve('/api/soulslike/err/enkindling/eligible/').url_name,
            'api_sl_err_enkindling_eligible',
        )

    def test_desktop_profile_includes_saved_enkindling(self):
        source = (
            Path(__file__).parent / 'questlog_web/views_pages.py'
        ).read_text(encoding='utf-8')
        self.assertIn('_PROFILE_ENKINDLE_COLS', source)
        self.assertIn("f'{slot}_enkindle_affix': r.get(", source)
        self.assertIn("f'{slot}_enkindle_rarity': r.get(", source)
        self.assertIn("'weapon_upgrade_levels': upgrade_levels", source)

    def test_desktop_login_rejects_missing_or_invalid_oauth_state(self):
        for state in ('', 'short', 'contains spaces', 'a' * 129):
            with self.subTest(state=state):
                request = self.factory.get('/listener/auth/', {'state': state})
                request.session = {}
                response = listener_auth_page(request)
                self.assertEqual(response.status_code, 400)

    def test_desktop_login_preserves_valid_oauth_state_through_web_login(self):
        state = 'A' * 43
        request = self.factory.get('/listener/auth/', {'state': state})
        request.session = {}
        response = listener_auth_page(request)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.url,
            '/login/?next=%2Flistener%2Fauth%2F%3Fstate%3D' + state,
        )

    def test_desktop_login_echoes_exact_state_to_loopback_callback(self):
        state = 'state_' + ('Z' * 42)
        request = self.factory.get('/listener/auth/', {'state': state})
        request.session = {'web_user_id': 7}

        with patch(
            'app.questlog_web.views_pages.get_db_session',
            side_effect=_listener_auth_session,
        ), patch('secrets.token_urlsafe', return_value='one_time_code'):
            response = listener_auth_page(request)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response.url,
            'http://127.0.0.1:9457/callback?code=one_time_code&state=' + state,
        )

    def test_desktop_security_handoff_forbids_plaintext_key_fallback(self):
        docs = Path(__file__).parent / 'docs'
        handoffs = (
            docs / 'eldentracker_api_handoff.md',
            docs / 'eldentracker_data_sync_handoff.md',
        )
        for path in handoffs:
            with self.subTest(path=path.name):
                handoff = path.read_text(encoding='utf-8')
                self.assertIn(
                    'secrets.compare_digest(returned_state, expected_state)',
                    handoff,
                )
                self.assertIn('`127.0.0.1:9457`', handoff)
                self.assertIn('`api_key`', handoff)
                self.assertIn('plaintext fallback', handoff)

    def test_desktop_handoff_documents_build_history_restore_contract(self):
        handoff = (
            Path(__file__).parent / 'docs/eldentracker_data_sync_handoff.md'
        ).read_text(encoding='utf-8')

        self.assertIn(
            '/api/soulslike/desktop/builds/<id-or-share-token>/history/',
            handoff,
        )
        self.assertIn('payload["build_id"]', handoff)
        self.assertIn('payload["history_restore_version"]', handoff)
        self.assertIn('A restore never deletes or rewinds history', handoff)

    def test_live_enkindling_descriptions_use_regulation_calculator_values(self):
        request = self.factory.get('/api/soulslike/err/enkindling/')
        with patch(
            'app.questlog_web.views_pages.get_db_session',
            side_effect=_enkindling_session,
        ):
            response = api_sl_err_enkindling(request)

        payload = json.loads(response.content)
        self.assertEqual(payload['affixes'][0]['tiers'][0]['text'], 'old common text')
        self.assertEqual(
            payload['affixes'][0]['tiers'][0]['static_effect'],
            {'type': 'equip_load_mult', 'value': 1.02},
        )
