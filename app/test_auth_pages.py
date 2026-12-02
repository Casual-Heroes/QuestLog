import base64
import inspect
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase, override_settings

from app.questlog_web.helpers import safe_redirect_url
from app.questlog_web import views_2fa, views_auth


AUTH_VIEW_SOURCE = (
    Path(__file__).parent / 'questlog_web/views_auth.py'
)


class AuthPageTemplateTests(SimpleTestCase):
    def test_login_uses_game_first_layout_and_keeps_auth_controls(self):
        html = render_to_string('questlog_web/login.html', {
            'logins_disabled': False,
            'fluxer_sso_available': True,
            'pending_verification': None,
            'early_access_bypass': False,
            'turnstile_site_key': '',
            'next': '/discover/',
        })

        self.assertIn('Your games are waiting.', html)
        self.assertIn('Welcome back', html)
        self.assertIn('Continue with Discord', html)
        self.assertIn('Continue with Fluxer', html)
        self.assertIn('Or use your QuestLog account', html)
        self.assertIn('aria-controls="id_password"', html)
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
            'fluxer_sso_available': True,
            'early_access_mode': False,
            'turnstile_site_key': '',
            'next': '/discover/',
            'is_dev': False,
        })

        self.assertIn('Every gaming journey deserves a QuestLog.', html)
        self.assertIn('Create your QuestLog', html)
        self.assertIn('id="reg-form"', html)
        self.assertIn('Create My QuestLog with Fluxer', html)
        self.assertIn('<section class="auth-email-option"', html)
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
            'fluxer_sso_available': True,
            'early_access_mode': False,
            'turnstile_site_key': '',
            'next': '',
        })

        self.assertIn('id="invite-gate"', html)
        self.assertIn('id="gate-code-input"', html)
        self.assertIn('/api/register/check-invite/', html)
        self.assertNotIn('id="reg-form"', html)
        self.assertNotIn('id="registration-fluxer-link"', html)


class AuthRedirectSecurityTests(SimpleTestCase):
    class _Session(dict):
        modified = False

        def save(self):
            return None

    def setUp(self):
        self.factory = RequestFactory()

    def test_registration_email_shape(self):
        for email in ('player@example.com', 'first.last+tag@sub.example.com'):
            with self.subTest(email=email):
                self.assertTrue(views_auth._valid_registration_email(email))
        for email in ('', '@example.com', 'player@example', 'player@.com',
                      'player@example.', 'player@@example.com', 'player @example.com'):
            with self.subTest(email=email):
                self.assertFalse(views_auth._valid_registration_email(email))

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

    def test_fluxer_link_rejects_wrong_state_without_logging_callback_values(self):
        request = self.factory.get('/auth/fluxer/link/callback/', {
            'code': 'callback-code-fixture',
            'state': 'received-state-fixture',
        })
        request.session = self._Session(ql_fluxer_link_state='expected-state-fixture')
        request.web_user = SimpleNamespace(id=42)

        with (
            self.assertLogs(views_auth.logger, level='DEBUG') as events,
            patch.object(views_auth.messages, 'error') as show_error,
            patch.object(views_auth, '_requests') as provider,
        ):
            response = inspect.unwrap(views_auth.fluxer_link_callback)(request)

        self.assertEqual(response.status_code, 302)
        show_error.assert_called_once_with(request, 'Invalid OAuth state. Please try again.')
        provider.post.assert_not_called()
        self.assertEqual([event.getMessage() for event in events.records], [
            'fluxer_link_callback: invalid OAuth state',
        ])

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


    @override_settings(EARLY_ACCESS_ENABLED=True)
    def test_fluxer_does_not_create_accounts_when_invites_are_required(self):
        request = self.factory.get('/auth/fluxer/sso/callback/?code=fake&state=fixture')
        request.session = self._Session(
            ql_fluxer_sso_state='fixture',
            ql_fluxer_sso_ts=int(views_auth.time.time()),
        )
        with (
            patch.object(views_auth, '_requests') as provider,
            patch.object(views_auth, 'get_db_session') as get_session,
            patch.object(views_auth.messages, 'error') as show_error,
            patch.object(views_auth.DjangoUser.objects, 'create_user') as create_user,
        ):
            provider.post.return_value.json.return_value = {'access_token': 'fixture'}
            provider.get.return_value.json.return_value = {'id': '42'}
            database = get_session.return_value.__enter__.return_value
            database.query.return_value.filter_by.return_value.first.return_value = None
            response = views_auth.fluxer_sso_callback(request)

        self.assertEqual(response.url, '/register/')
        create_user.assert_not_called()
        self.assertIn('requires an invite', show_error.call_args.args[1])



class AuthenticatorSetupTests(SimpleTestCase):
    def test_setup_renders_local_qr_and_keeps_manual_key(self):
        user = SimpleNamespace(id=42, username='fixture')
        record = SimpleNamespace(is_enabled=False, secret_enc='fixture')
        png_header = b'\x89PNG\r\n\x1a\n'
        request = RequestFactory().get('/2fa/setup/')
        request.session = {}

        with (
            patch('app.questlog_web.helpers.get_web_user', return_value=user),
            patch.object(views_2fa, 'get_web_user', return_value=user),
            patch.object(views_2fa, 'decrypt_token', return_value='A' * 32),
            patch.object(views_2fa, 'get_db_session') as get_session,
            patch.object(views_2fa.subprocess, 'run',
                         return_value=SimpleNamespace(stdout=png_header)) as qr,
        ):
            database = get_session.return_value.__enter__.return_value
            database.query.return_value.filter_by.return_value.first.side_effect = [user, record]
            response = views_2fa.totp_setup(request)

        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        html = response.content.decode()
        embedded = re.search(r'src="data:image/png;base64,([^"]+)"', html)
        self.assertIsNotNone(embedded)
        self.assertEqual(base64.b64decode(embedded.group(1)), png_header)
        self.assertIn('Use a setup key instead', html)
        self.assertTrue(qr.call_args.kwargs['input'].startswith(b'otpauth://totp/'))
        self.assertNotIn('A' * 32, str(qr.call_args.args))
