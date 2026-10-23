import json
import hashlib
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve

from app.questlog_web.views_pages import api_sl_err_enkindling
from app.questlog_web.views_soulslike import api_sl_encounter_overlay_theme


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def fetchall(self):
        return self.rows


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


class _MappingResult:
    def __init__(self, row):
        self.row = row

    def mappings(self):
        return self

    def first(self):
        return self.row


class _OverlayThemeDb:
    def execute(self, _statement, params):
        if params != {'token': 'journey-one', 'uid': 7}:
            raise AssertionError(params)
        return _MappingResult({
            'game': 'elden_ring',
            'game_mode': 'err',
            'build_name': 'Reforged Journey',
        })


@contextmanager
def _overlay_theme_session():
    yield _OverlayThemeDb()


@contextmanager
def _enkindling_session():
    yield _EnkindlingDb()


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

    def test_desktop_delete_route_remains_separate(self):
        match = resolve('/api/soulslike/desktop/builds/11/delete/')
        self.assertEqual(match.url_name, 'api_sl_build_delete_desktop')
        self.assertEqual(match.kwargs['build_id'], 11)

    def test_run_delete_route_is_shared_with_desktop_sync(self):
        match = resolve('/api/soulslike/session/example-run/delete/')
        self.assertEqual(match.url_name, 'api_sl_delete_run')
        self.assertEqual(match.kwargs['token'], 'example-run')

    def test_journey_rename_route_is_registered(self):
        match = resolve('/api/soulslike/session/example-run/rename/')
        self.assertEqual(match.url_name, 'api_sl_rename_run')
        self.assertEqual(match.kwargs['token'], 'example-run')

    def test_encounter_overlay_theme_route_is_registered(self):
        match = resolve(
            '/api/soulslike/session/example-run/overlay-theme/'
        )
        self.assertEqual(match.url_name, 'api_sl_encounter_overlay_theme')

    def test_encounter_overlay_theme_returns_verifiable_css_package(self):
        request = self.factory.get(
            '/api/soulslike/session/journey-one/overlay-theme/',
            HTTP_X_LISTENER_KEY='ql_test',
        )
        with patch(
            'app.questlog_web.views_soulslike._owner_uid_from_request',
            return_value=7,
        ), patch(
            'app.questlog_web.views_soulslike.get_db_session',
            side_effect=_overlay_theme_session,
        ):
            response = api_sl_encounter_overlay_theme(request, 'journey-one')

        payload = json.loads(response.content)
        css_path = (
            Path(__file__).parent / 'questlog_web/static/questlog_web/'
            'overlays/encounter-v1.css'
        )
        css_bytes = css_path.read_bytes()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            payload['schema'], 'questlog.encounter-overlay-theme.v1'
        )
        self.assertEqual(payload['journey']['game_mode'], 'err')
        self.assertEqual(payload['config']['maximum_targets'], 8)
        self.assertEqual(
            payload['config']['css_variables']['--ql-accent'], '#d8b84e'
        )
        self.assertEqual(
            payload['semantics']['positive_damage_taken'], 'weakness'
        )
        self.assertEqual(
            payload['stylesheet']['sha256'],
            hashlib.sha256(css_bytes).hexdigest(),
        )
        self.assertEqual(payload['stylesheet']['bytes'], len(css_bytes))

    def test_python_and_electron_run_feeds_include_journey_name(self):
        root = Path(__file__).parent / 'questlog_web'
        page_source = (root / 'views_pages.py').read_text(encoding='utf-8')
        session_source = (root / 'views_soulslike.py').read_text(
            encoding='utf-8'
        )
        listener_start = page_source.index('def api_listener_runs(')
        listener_end = page_source.index(
            '# ── Listener OAuth-style SSO', listener_start,
        )
        active_start = session_source.index('def api_sl_active_runs(')
        active_end = session_source.index(
            'def api_sl_feature_run(', active_start,
        )

        self.assertIn("'journey_name': r[1]", page_source[listener_start:listener_end])
        self.assertIn("'journey_name':   r[1]", session_source[active_start:active_end])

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
        self.assertIn("'rh1_enkindle_affix': row.get('rh1_enkindle_affix')", source)
        self.assertIn("f'{slot}_enkindle_rarity'", source)

    def test_live_enkindling_uses_current_regulation_text_and_values(self):
        request = self.factory.get('/api/soulslike/err/enkindling/')
        with patch(
            'app.questlog_web.views_pages.get_db_session',
            side_effect=_enkindling_session,
        ):
            response = api_sl_err_enkindling(request)

        payload = json.loads(response.content)
        self.assertEqual(
            payload['affixes'][0]['tiers'][0]['text'],
            'x1.02 Equip Load',
        )
        self.assertEqual(
            payload['affixes'][0]['tiers'][0]['static_effect'],
            {'type': 'equip_load_mult', 'value': 1.02},
        )
