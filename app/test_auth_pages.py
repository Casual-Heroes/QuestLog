from pathlib import Path
from unittest.mock import patch

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.helpers import safe_redirect_url
from app.questlog_web import views_auth


AUTH_VIEW_SOURCE = (
    Path(__file__).parent / 'questlog_web/views_auth.py'
)


class AuthPageTemplateTests(SimpleTestCase):
    def test_login_uses_game_first_layout_and_keeps_auth_controls(self):
        html = render_to_string('questlog_web/login.html', {
            'logins_disabled': False,
            'pending_verification': None,
            'early_access_bypass': False,
            'turnstile_site_key': '',
            'next': '/discover/',
        })

        self.assertIn('Your games are waiting.', html)
        self.assertIn('Welcome back', html)
        self.assertIn('Continue with Discord', html)
        self.assertIn('Continue with Fluxer', html)
        self.assertIn('name="username"', html)
        self.assertIn('name="password"', html)
        self.assertIn('name="next" value="/discover/"', html)
        self.assertIn('Forgot your password?', html)
        self.assertNotIn('Your Casual Heroes gaming hub', html)
        self.assertIn('<style nonce=', html)
        self.assertNotIn(' style=', html)
        self.assertNotIn('onclick=', html)

    def test_registration_keeps_security_and_developer_fields(self):
        html = render_to_string('questlog_web/register.html', {
            'registrations_disabled': False,
            'early_access_mode': False,
            'turnstile_site_key': '',
            'next': '/discover/',
            'is_dev': False,
        })

        self.assertIn('Make your gaming time count.', html)
        self.assertIn('Build your QuestLog', html)
        self.assertIn('id="reg-form"', html)
        self.assertIn('name="_ts"', html)
        self.assertIn('name="website"', html)
        self.assertIn('name="username"', html)
        self.assertIn('name="email"', html)
        self.assertIn('name="password"', html)
        self.assertIn('name="password2"', html)
        self.assertIn('name="is_dev"', html)
        self.assertIn('name="dev_game_name"', html)
        self.assertIn('name="dev_game_pitch"', html)
        self.assertIn('name="dev_game_link"', html)
        self.assertNotIn('A social network built for gamers', html)
        self.assertIn('<style nonce=', html)
        self.assertIn('<script nonce=', html)
        self.assertNotIn(' style=', html)
        self.assertNotIn('onclick=', html)
        self.assertNotIn('onchange=', html)

    def test_registration_invite_gate_remains_available(self):
        html = render_to_string('questlog_web/register.html', {
            'registrations_disabled': True,
            'early_access_mode': False,
            'turnstile_site_key': '',
            'next': '',
        })

        self.assertIn('id="invite-gate"', html)
        self.assertIn('id="gate-code-input"', html)
        self.assertIn('/api/register/check-invite/', html)
        self.assertNotIn('id="reg-form"', html)


class AuthRedirectSecurityTests(SimpleTestCase):
    class _Session(dict):
        modified = False

        def save(self):
            return None

    def setUp(self):
        self.factory = RequestFactory()

    def test_safe_redirect_allows_only_local_absolute_paths(self):
        self.assertEqual(
            safe_redirect_url('/soulslike/runs/?active=1'),
            '/soulslike/runs/?active=1',
        )
        rejected = (
            'https://attacker.example/steal',
            '//attacker.example/steal',
            r'/\attacker.example/steal',
            'javascript:alert(1)',
            'discover/',
            '/safe\x00ignored',
        )
        for value in rejected:
            with self.subTest(value=value):
                self.assertEqual(safe_redirect_url(value), '/discover/')

    def test_oauth_callbacks_do_not_pass_request_as_redirect_target(self):
        source = AUTH_VIEW_SOURCE.read_text(encoding='utf-8')
        self.assertNotIn('safe_redirect_url(request, next_url)', source)

    def test_discord_sso_does_not_store_external_next_url(self):
        request = self.factory.get(
            '/auth/discord/sso/?next=https://attacker.example/steal'
        )
        request.session = self._Session()
        with patch.object(views_auth, '_DISCORD_CLIENT_ID', 'test-client'):
            response = views_auth.discord_sso(request)

        self.assertEqual(response.status_code, 302)
        self.assertNotIn('ql_discord_sso_next', request.session)

    def test_fluxer_sso_keeps_safe_local_next_url(self):
        request = self.factory.get(
            '/auth/fluxer/sso/?next=/soulslike/runs/'
        )
        request.session = self._Session()
        with patch.object(views_auth, '_FLUXER_CLIENT_ID', 'test-client'):
            response = views_auth.fluxer_sso(request)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            request.session.get('ql_fluxer_sso_next'),
            '/soulslike/runs/',
        )
