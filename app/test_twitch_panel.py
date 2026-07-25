import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.http import JsonResponse
from django.test import RequestFactory, SimpleTestCase, override_settings

from app.questlog_web.views_stream_panel import (
    _public_run_ref,
    _with_panel_headers,
    api_stream_panel_data,
)


class TwitchPanelSecurityTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_public_run_reference_is_stable_opaque_and_scoped(self):
        token = 'mutation-capable-session-token'
        first = _public_run_ref(10, token)
        self.assertEqual(first, _public_run_ref(10, token))
        self.assertNotEqual(first, _public_run_ref(11, token))
        self.assertNotEqual(first, _public_run_ref(10, 'another-token'))
        self.assertNotIn(token, first)
        self.assertEqual(len(first), 32)

    def test_only_twitch_extension_origins_receive_cors(self):
        twitch_request = self.factory.get(
            '/',
            HTTP_ORIGIN='https://example.ext-twitch.tv',
        )
        twitch_response = _with_panel_headers(twitch_request, JsonResponse({}))
        self.assertEqual(
            twitch_response['Access-Control-Allow-Origin'],
            'https://example.ext-twitch.tv',
        )

        foreign_request = self.factory.get(
            '/',
            HTTP_ORIGIN='https://example.invalid',
        )
        foreign_response = _with_panel_headers(foreign_request, JsonResponse({}))
        self.assertNotIn('Access-Control-Allow-Origin', foreign_response)

    @override_settings(DEBUG=False)
    @patch.dict(
        os.environ,
        {
            'QUESTLOG_TWITCH_PANEL_PREVIEW': '',
            'QUESTLOG_PREVIEW_DOMAIN': '',
        },
    )
    def test_production_rejects_username_preview_without_channel_id(self):
        request = self.factory.get(
            '/api/stream-panel/data/',
            {'username': 'ryven', 'demo': '1'},
            REMOTE_ADDR='127.0.0.1',
        )
        response = api_stream_panel_data(request)
        self.assertEqual(response.status_code, 400)
        self.assertNotContains(response, 'The Radahn Fantasy', status_code=400)

    @override_settings(DEBUG=False)
    @patch('app.questlog_web.views_stream_panel.get_web_user', return_value=None)
    def test_production_rejects_unauthenticated_setup_preview(self, _get_user):
        request = self.factory.get(
            '/api/stream-panel/data/',
            {'preview': '1', 'demo': '1'},
            REMOTE_ADDR='127.0.0.1',
        )
        response = api_stream_panel_data(request)
        self.assertEqual(response.status_code, 400)
        self.assertNotContains(response, 'The Radahn Fantasy', status_code=400)

    @override_settings(DEBUG=False)
    @patch(
        'app.questlog_web.views_stream_panel._public_active_runs',
        return_value=[],
    )
    @patch('app.questlog_web.views_stream_panel._public_panel_user')
    @patch('app.questlog_web.views_stream_panel.get_web_user')
    def test_authenticated_preview_is_private_and_does_not_need_channel_id(
        self,
        get_user,
        panel_user,
        _active_runs,
    ):
        get_user.return_value = SimpleNamespace(id=42)
        panel_user.return_value = SimpleNamespace(
            id=42,
            username='preview-owner',
            display_name='Preview Owner',
            is_live=False,
            current_game='',
            show_playing_status=False,
        )
        request = self.factory.get(
            '/api/stream-panel/data/',
            {'preview': '1'},
            REMOTE_ADDR='127.0.0.1',
        )
        response = api_stream_panel_data(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'private, no-store')
        self.assertEqual(response['Vary'], 'Cookie')


class TwitchPanelPreviewAssetTests(SimpleTestCase):
    def setUp(self):
        self.app_root = Path(__file__).resolve().parent

    def test_setup_passes_signed_in_username_and_versions_viewer(self):
        template = (
            self.app_root
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'twitch_panel_setup.html'
        ).read_text(encoding='utf-8')
        self.assertIn("username: setup.username", template)
        self.assertIn("viewerAssetVersion = '20260725-2'", template)
        self.assertIn('src="about:blank"', template)

    def test_viewer_assets_use_the_same_cache_version(self):
        static_root = (
            self.app_root
            / 'questlog_web'
            / 'static'
            / 'questlog_web'
            / 'twitch_extension'
        )
        viewer_html = (static_root / 'viewer.html').read_text(encoding='utf-8')
        config_html = (static_root / 'config.html').read_text(encoding='utf-8')
        viewer_js = (static_root / 'viewer.js').read_text(encoding='utf-8')
        self.assertIn('styles.css?v=20260725-2', viewer_html)
        self.assertIn('viewer.js?v=20260725-2', viewer_html)
        self.assertIn('styles.css?v=20260725-2', config_html)
        self.assertIn('config.js?v=20260725-2', config_html)
        self.assertIn("credentials: preview ? 'same-origin' : 'omit'", viewer_js)
