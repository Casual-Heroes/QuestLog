import logging
from io import StringIO
from pathlib import Path
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase

from app.security_logging import RedactingFormatter, redact_text, redact_url
from app.utils.secure_http import (
    InsecureTransportError,
    google_api_headers,
    require_secure_transport,
    steam_api_get,
    steam_owned_games_get,
)


class CredentialRedactionTests(SimpleTestCase):
    def test_sensitive_query_values_and_webhook_tokens_are_redacted(self):
        value = (
            'GET https://api.example.test/path?key=steam-secret&safe=yes '
            'https://discord.com/api/webhooks/123456/webhook-secret'
        )
        cleaned = redact_text(value)
        self.assertNotIn('steam-secret', cleaned)
        self.assertNotIn('webhook-secret', cleaned)
        self.assertIn('safe=yes', cleaned)
        self.assertIn('[REDACTED]', cleaned)

    def test_authorization_and_structured_secrets_are_redacted(self):
        cleaned = redact_text(
            "Authorization: Bearer abc.def.ghi {'client_secret': 'oauth-secret', "
            "'refresh_token': 'refresh-secret'}"
        )
        self.assertNotIn('abc.def.ghi', cleaned)
        self.assertNotIn('oauth-secret', cleaned)
        self.assertNotIn('refresh-secret', cleaned)

    def test_formatter_redacts_a_request_exception_url(self):
        output = StringIO()
        handler = logging.StreamHandler(output)
        handler.setFormatter(RedactingFormatter('%(levelname)s %(message)s'))
        logger = logging.getLogger('questlog-security-test')
        logger.handlers = [handler]
        logger.propagate = False
        logger.setLevel(logging.INFO)
        logger.error(
            'request failed: GET https://api.steampowered.com/test?key=do-not-log'
        )
        self.assertNotIn('do-not-log', output.getvalue())
        self.assertIn('[REDACTED]', output.getvalue())

    def test_url_userinfo_is_removed(self):
        cleaned = redact_url('https://admin:password@example.test/private')
        self.assertNotIn('admin', cleaned)
        self.assertNotIn('password', cleaned)


class SecureTransportTests(SimpleTestCase):
    def test_external_http_is_rejected(self):
        with self.assertRaises(InsecureTransportError):
            require_secure_transport('http://192.168.2.10:8212/v1/api')

    def test_loopback_http_requires_explicit_exception(self):
        with self.assertRaises(InsecureTransportError):
            require_secure_transport('http://127.0.0.1:8001')
        self.assertEqual(
            require_secure_transport(
                'http://127.0.0.1:8001', allow_loopback_http=True
            ),
            'http://127.0.0.1:8001',
        )

    @patch("app.utils.steam_quota.reserve", new=lambda: None)
    @patch('app.utils.secure_http.requests.get')
    def test_steam_key_uses_header_and_redirects_are_disabled(self, get):
        get.return_value = MagicMock()
        steam_api_get(
            'https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/',
            'steam-secret',
            params={'steamid': '123'},
        )
        self.assertEqual(get.call_args.kwargs['headers']['x-webapi-key'], 'steam-secret')
        self.assertEqual(get.call_args.kwargs['params'], {'steamid': '123'})
        self.assertFalse(get.call_args.kwargs['allow_redirects'])

    @patch("app.utils.steam_quota.reserve", new=lambda: None)
    @patch('app.utils.secure_http.requests.get')
    def test_owned_games_is_the_only_scoped_query_key_exception(self, get):
        get.return_value = MagicMock()
        steam_owned_games_get(
            'steam-secret',
            params={'steamid': '123', 'key': 'caller-cannot-override'},
        )
        self.assertEqual(
            get.call_args.args[0],
            'https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/',
        )
        self.assertEqual(get.call_args.kwargs['params']['key'], 'steam-secret')
        self.assertEqual(get.call_args.kwargs['params']['steamid'], '123')
        self.assertFalse(get.call_args.kwargs['allow_redirects'])
        self.assertEqual(
            get.call_args.kwargs['headers'], {'Accept': 'application/json'}
        )

    def test_google_key_uses_header(self):
        self.assertEqual(
            google_api_headers('google-secret')['X-Goog-Api-Key'],
            'google-secret',
        )


class CredentialSourceRegressionTests(SimpleTestCase):
    def test_steam_query_key_exception_is_isolated_to_secure_http(self):
        root = Path(__file__).resolve().parent
        offenders = []
        for path in root.rglob('*.py'):
            if (
                'migrations' in path.parts
                or path.name.startswith('test_')
                or path == root / 'utils' / 'secure_http.py'
            ):
                continue
            source = path.read_text(encoding='utf-8', errors='ignore')
            if 'api.steampowered.com' not in source and 'STEAM_API_URL' not in source:
                continue
            if (
                "params={'key': STEAM_API_KEY" in source
                or "params={'key': api_key" in source
                or "'key': STEAM_API_KEY, 'steamid'" in source
                or "'key': api_key, 'steamid'" in source
            ):
                offenders.append(str(path.relative_to(root)))
        self.assertEqual(offenders, [])

    def test_listener_api_key_is_header_only(self):
        source = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'views_soulslike.py'
        ).read_text(encoding='utf-8')
        self.assertNotIn("request.GET.get('api_key'", source)
        self.assertIn("request.headers.get('X-Listener-Key'", source)
