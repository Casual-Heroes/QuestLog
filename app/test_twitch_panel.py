import os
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
