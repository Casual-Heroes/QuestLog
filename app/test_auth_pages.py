from pathlib import Path
from unittest.mock import patch

from django.template.loader import render_to_string
from django.conf import settings
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.helpers import safe_redirect_url
from app.questlog_web import views_auth
from app.csrf_cookie_middleware import HostOnlyCsrfCookieMigrationMiddleware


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
        self.assertNotIn('Continue with Fluxer', html)
        self.assertNotIn('auth-fluxer', html)
        self.assertNotIn('/bot/fluxer/', html)
        self.assertIn('name="username"', html)
        self.assertIn('name="password"', html)
        self.assertIn('name="next" value="/discover/"', html)
        self.assertIn('Forgot your password?', html)
        self.assertNotIn('Your Casual Heroes gaming hub', html)
        self.assertIn('<style nonce=', html)
        self.assertNotIn(' style=', html)
        self.assertNotIn('onclick=', html)

    def test_verification_notice_makes_spam_recovery_obvious(self):
        html = render_to_string('questlog_web/login.html', {
            'logins_disabled': False,
            'pending_verification': 'player@example.com',
            'early_access_bypass': False,
            'turnstile_site_key': '',
            'next': '/discover/',
        })

        self.assertIn('Check Spam or Junk now', html)
        self.assertIn('Not spam', html)

    def test_production_csrf_cookie_is_host_only(self):
        self.assertEqual(settings.CSRF_COOKIE_NAME, 'csrftoken')
        self.assertIsNone(settings.CSRF_COOKIE_DOMAIN)
        self.assertEqual(
            settings.CSRF_FAILURE_VIEW,
            'app.questlog_web.views_auth.csrf_failure',
        )

    def test_old_domain_csrf_cookie_gets_one_safe_cleanup_redirect(self):
        middleware = HostOnlyCsrfCookieMigrationMiddleware(
            lambda request: HttpResponse('form')
        )
        request = RequestFactory().get(
            '/login/?next=/discover/',
            HTTP_ACCEPT='text/html',
        )
        request.COOKIES[settings.CSRF_COOKIE_NAME] = 'old-domain-token'

        response = middleware(request)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/login/?next=/discover/')
        self.assertIn('csrftoken', response.cookies)
        self.assertEqual(response.cookies['csrftoken']['max-age'], 0)
        self.assertEqual(
            response.cookies['csrftoken']['domain'],
            f'.{settings.BASE_DOMAIN}',
        )
        self.assertEqual(
            response.cookies['questlog_host_csrf_v1'].value,
            '1',
        )

    def test_non_html_get_does_not_skip_a_later_cookie_migration(self):
        middleware = HostOnlyCsrfCookieMigrationMiddleware(
            lambda request: HttpResponse('json')
        )
        request = RequestFactory().get(
            '/status/',
            HTTP_ACCEPT='application/json',
        )
        request.COOKIES[settings.CSRF_COOKIE_NAME] = 'old-domain-token'

        response = middleware(request)

        self.assertEqual(response.status_code, 200)
        self.assertNotIn('questlog_host_csrf_v1', response.cookies)

    def test_verification_email_is_transactional_not_promotional(self):
        source = AUTH_VIEW_SOURCE.read_text(encoding='utf-8')

        self.assertIn("subject='Verify your QuestLog email'", source)
        self.assertIn('Confirm this email address', source)
        self.assertNotIn('unlock everything', source)
        self.assertNotIn('After that your account will be removed', source)

    def test_registration_keeps_security_and_developer_fields(self):
        html = render_to_string('questlog_web/register.html', {
            'registrations_disabled': False,
            'early_access_mode': False,
            'turnstile_site_key': '',
            'next': '/discover/',
            'registration_intent': views_auth._registration_intent('/discover/'),
            'is_dev': False,
        })

        self.assertIn('Keep the good runs, builds, and people with you.', html)
        self.assertIn('Tell QuestLog what you play.', html)
        self.assertIn('Create your QuestLog', html)
        self.assertIn('Create My QuestLog with Discord', html)
        self.assertIn('Come back when you can.', html)
        self.assertIn('Your games, progress, and people', html)
        self.assertIn('Use email instead', html)
        self.assertIn('At least 12 characters', html)
        self.assertIn('Create My QuestLog', html)
        self.assertNotIn('Continue with Fluxer', html)
        self.assertNotIn('auth-fluxer', html)
        self.assertIn('id="registration-game-picker-trigger"', html)
        self.assertIn('id="registration-game-search"', html)
        self.assertIn('id="registration-game-tool-actions"', html)
        self.assertIn('data-registration-game="Elden Ring"', html)
        self.assertIn('data-registration-game="Final Fantasy XIV"', html)
        self.assertIn('data-registration-game="Palworld"', html)
        self.assertIn('/api/igdb/search/', html)
        self.assertIn('/api/onboarding/interaction/', html)
        self.assertIn("'/soulslike/builder/'", html)
        self.assertIn("'/ffxiv/tools/'", html)
        self.assertIn("'/survival/palworld/'", html)
        self.assertIn('id="registration-discord-link"', html)
        self.assertIn('href="/"', html)
        self.assertIn('id="reg-form"', html)
        self.assertIn('name="_ts"', html)
        self.assertIn('name="next" value="/discover/"', html)
        self.assertIn('name="website"', html)
        self.assertIn('name="username"', html)
        self.assertIn('name="email"', html)
        self.assertIn('name="password"', html)
        self.assertIn('name="password2"', html)
        self.assertIn('name="is_dev"', html)
        self.assertIn('name="dev_game_name"', html)
        self.assertIn('name="dev_game_pitch"', html)
        self.assertIn('name="dev_game_link"', html)
        self.assertIn('class="auth-dev-options"', html)
        self.assertNotIn('A social network built for gamers', html)
        self.assertIn('<style nonce=', html)
        self.assertIn('<script nonce=', html)
        self.assertNotIn(' style=', html)
        self.assertNotIn('onclick=', html)
        self.assertNotIn('onchange=', html)
        self.assertIn('/api/register/interaction/', html)
        self.assertIn('registration_viewed', html)
        self.assertIn('registration_method_selected', html)
        self.assertIn('email_form_started', html)
        self.assertIn('registration_submit_attempted', html)
        self.assertIn('registration_native_validation_failed', html)
        self.assertIn("emailOption.addEventListener('toggle'", html)
        self.assertIn("confirmationInput.setCustomValidity", html)
        self.assertIn('registrationTurnstileReady', html)
        self.assertNotIn("registrationForm.addEventListener('focusin'", html)
        self.assertIn("registrationForm.addEventListener('input'", html)
        self.assertIn("registrationForm.addEventListener('invalid'", html)
        self.assertIn('registration_submitted', AUTH_VIEW_SOURCE.read_text(encoding='utf-8'))

        turnstile_html = render_to_string('questlog_web/register.html', {
            'registrations_disabled': False,
            'early_access_mode': False,
            'turnstile_site_key': 'test-site-key',
            'next': '/discover/',
            'registration_intent': views_auth._registration_intent('/discover/'),
            'is_dev': False,
        })
        self.assertIn('id="registration-turnstile"', turnstile_html)
        self.assertIn('render=explicit', turnstile_html)
        self.assertNotIn('class="cf-turnstile', turnstile_html)

    def test_registration_message_matches_the_requested_destination(self):
        cases = (
            ('/soulslike/builder/', 'Save this build to your QuestLog', 'Keep the history'),
            ('/soulslike/runs/', 'Keep your run connected', 'Track deaths and bosses'),
            ('/communities/casual-heroes/', 'Find your people on QuestLog', 'Find co-op partners'),
            ('/discover/', 'Create your QuestLog', 'Track every journey'),
        )
        for destination, card_title, benefit in cases:
            with self.subTest(destination=destination):
                intent = views_auth._registration_intent(destination)
                self.assertEqual(intent['card_title'], card_title)
                self.assertIn(benefit, {item[2] for item in intent['benefits']})

    def test_registration_uses_the_game_and_goal_chosen_during_onboarding(self):
        onboarding = {
            'game': 'Elden Ring',
            'intent': 'build',
            'destination': 'soulslike',
        }
        intent = views_auth._registration_intent(
            '/soulslike/builder/', onboarding
        )
        html = render_to_string('questlog_web/register.html', {
            'registrations_disabled': False,
            'early_access_mode': False,
            'turnstile_site_key': '',
            'next': '/soulslike/builder/',
            'registration_intent': intent,
            'onboarding_game': 'Elden Ring',
            'onboarding_goal': 'build',
            'onboarding_destination': 'soulslike',
            'is_dev': False,
        })

        self.assertIn('You picked <strong>Elden Ring</strong>', html)
        self.assertIn('Save this build to your QuestLog', html)
        self.assertIn('We&#x27;ll bring you back to this build', html)
        self.assertIn('data-registration-game="Elden Ring"', html)
        self.assertIn('data-registration-goal="build"', html)
        self.assertIn('data-registration-destination="soulslike"', html)

    def test_non_soulslike_tracking_copy_does_not_claim_elden_tracker_features(self):
        intent = views_auth._registration_intent('/ffxiv/tools/', {
            'game': 'Final Fantasy XIV',
            'intent': 'tracker',
            'destination': 'ffxiv',
        })

        self.assertEqual(intent['key'], 'tracker')
        self.assertEqual(intent['preview_item'], 'Final Fantasy XIV')
        self.assertNotIn('EldenTracker', str(intent))
        self.assertNotIn('deaths', str(intent).lower())

    def test_registration_invite_gate_remains_available(self):
        html = render_to_string('questlog_web/register.html', {
            'registrations_disabled': True,
            'early_access_mode': False,
            'turnstile_site_key': '',
            'next': '/soulslike/builder/?load=test',
            'registration_intent': views_auth._registration_intent(
                '/soulslike/builder/?load=test'
            ),
        })

        self.assertIn('id="invite-gate"', html)
        self.assertIn('id="gate-code-input"', html)
        self.assertIn('data-next="/soulslike/builder/?load=test"', html)
        self.assertIn("next: gateSubmit.dataset.next", html)
        self.assertIn('/api/register/check-invite/', html)
        self.assertNotIn('id="reg-form"', html)

        source = AUTH_VIEW_SOURCE.read_text(encoding='utf-8')
        self.assertIn(
            "safe_redirect_url(data.get('next', ''), default='')",
            source,
        )
        self.assertIn("urllib.parse.urlencode(params)", source)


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

    def test_registration_discord_start_is_recorded_server_side(self):
        request = self.factory.get(
            '/auth/discord/sso/?flow=register&next=/soulslike/builder/'
        )
        request.session = self._Session()
        with (
            patch.object(views_auth, '_DISCORD_CLIENT_ID', 'test-client'),
            patch.object(views_auth, '_record_registration_event') as record,
        ):
            response = views_auth.discord_sso(request)

        self.assertEqual(response.status_code, 302)
        record.assert_called_once_with(
            request,
            'registration_method_selected',
            'build',
            method='discord',
            detail='none',
        )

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

    def test_registration_funnel_accepts_only_allowlisted_metadata(self):
        request = self.factory.post(
            '/api/register/interaction/',
            data='{"event":"registration_viewed","intent":"build","method":"none","detail":"none","email":"private@example.com"}',
            content_type='application/json',
        )
        request.session = self._Session()
        with patch('app.pageview_middleware.record_product_interaction') as record:
            response = views_auth.api_registration_interaction.__wrapped__(request)

        self.assertEqual(response.status_code, 200)
        _, kwargs = record.call_args
        self.assertEqual(kwargs['source'], 'registration')
        self.assertIn('intent=build', kwargs['context'])
        self.assertNotIn('private@example.com', kwargs['context'])
        self.assertEqual(len(kwargs['visitor_hash']), 64)

    def test_registration_funnel_rejects_unknown_event(self):
        request = self.factory.post(
            '/api/register/interaction/',
            data='{"event":"steal_form_values"}',
            content_type='application/json',
        )
        request.session = self._Session()
        response = views_auth.api_registration_interaction.__wrapped__(request)
        self.assertEqual(response.status_code, 400)

    def test_onboarding_keeps_game_in_session_but_out_of_analytics(self):
        request = self.factory.post(
            '/api/onboarding/interaction/',
            data=(
                '{"event":"onboarding_action_started",'
                '"game":"Elden Ring","intent":"build",'
                '"destination":"soulslike",'
                '"next":"/soulslike/builder/"}'
            ),
            content_type='application/json',
        )
        request.session = self._Session()
        with (
            patch.object(views_auth, 'get_web_user', return_value=None),
            patch('app.pageview_middleware.record_product_interaction') as record,
        ):
            response = views_auth.api_onboarding_interaction.__wrapped__(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            request.session['questlog_onboarding']['next'],
            '/soulslike/builder/',
        )
        self.assertEqual(
            request.session['questlog_onboarding']['game'],
            'Elden Ring',
        )
        _, kwargs = record.call_args
        self.assertEqual(kwargs['source'], 'onboarding')
        self.assertIn('intent=build', kwargs['context'])
        self.assertIn('destination=soulslike', kwargs['context'])
        self.assertNotIn('Elden Ring', kwargs['context'])

    def test_onboarding_rejects_external_return_paths(self):
        request = self.factory.post(
            '/api/onboarding/interaction/',
            data=(
                '{"event":"onboarding_action_started",'
                '"game":"Elden Ring","intent":"build",'
                '"destination":"soulslike",'
                '"next":"https://attacker.example/steal"}'
            ),
            content_type='application/json',
        )
        request.session = self._Session()
        with (
            patch.object(views_auth, 'get_web_user', return_value=None),
            patch('app.pageview_middleware.record_product_interaction'),
        ):
            response = views_auth.api_onboarding_interaction.__wrapped__(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(request.session['questlog_onboarding']['next'], '')

    def test_onboarding_return_message_is_plain_and_does_not_repeat_game(self):
        message = views_auth._onboarding_return_message({
            'game': 'Elden Ring',
            'intent': '',
        })
        self.assertEqual(
            message,
            "Your QuestLog is ready. Let's get back to Elden Ring.",
        )

    def test_registration_funnel_accepts_submit_and_native_validation_events(self):
        for event, detail in (
            ('registration_submit_attempted', 'none'),
            ('registration_native_validation_failed', 'email'),
        ):
            with self.subTest(event=event):
                request = self.factory.post(
                    '/api/register/interaction/',
                    data=(
                        '{"event":"%s","intent":"general",'
                        '"method":"email","detail":"%s"}'
                    ) % (event, detail),
                    content_type='application/json',
                )
                request.session = self._Session()
                with patch('app.pageview_middleware.record_product_interaction') as record:
                    response = views_auth.api_registration_interaction.__wrapped__(request)

                self.assertEqual(response.status_code, 200)
                _, kwargs = record.call_args
                self.assertIn('method=email', kwargs['context'])
                self.assertIn(f'detail={detail}', kwargs['context'])

    def test_registration_funnel_accepts_value_free_failure_reason_codes(self):
        for detail in (
            'turnstile',
            'submitted_too_quickly',
            'password_mismatch',
            'password_strength',
        ):
            with self.subTest(detail=detail):
                request = self.factory.post(
                    '/api/register/interaction/',
                    data=(
                        '{"event":"registration_validation_failed",'
                        '"intent":"general","method":"email",'
                        '"detail":"%s","password":"Never store me"}'
                    ) % detail,
                    content_type='application/json',
                )
                request.session = self._Session()
                with patch(
                    'app.pageview_middleware.record_product_interaction'
                ) as record:
                    response = views_auth.api_registration_interaction.__wrapped__(
                        request
                    )

                self.assertEqual(response.status_code, 200)
                _, kwargs = record.call_args
                self.assertIn(f'detail={detail}', kwargs['context'])
                self.assertNotIn('Never store me', kwargs['context'])

    def test_server_registration_assigns_specific_failure_reasons(self):
        source = AUTH_VIEW_SOURCE.read_text(encoding='utf-8')
        for detail in (
            "failure_details.append('turnstile')",
            "failure_details.append('submitted_too_quickly')",
            "failure_details.append('password_mismatch')",
            "failure_details.append('password_strength')",
        ):
            self.assertIn(detail, source)

    def test_admin_dashboard_labels_specific_registration_failures(self):
        admin_template = (
            Path(__file__).parent
            / 'questlog_web/templates/questlog_web/admin.html'
        ).read_text(encoding='utf-8')
        admin_view = (
            Path(__file__).parent / 'questlog_web/views_admin.py'
        ).read_text(encoding='utf-8')

        self.assertIn('Why registration was blocked', admin_template)
        self.assertIn('unique session${', admin_template)
        self.assertIn('blocked attempt${', admin_template)
        self.assertIn('A session may retry and later register successfully', admin_template)
        self.assertIn('cannot be split further', admin_template)
        self.assertIn("turnstile: 'Turnstile challenge failed'", admin_template)
        self.assertIn("password_mismatch: 'Passwords did not match'", admin_template)
        self.assertIn("password_strength: 'Password was not strong enough'", admin_template)
        self.assertIn("'failure_reasons': [", admin_view)
        self.assertIn("COUNT(DISTINCT ip_hash) AS visitors", admin_view)
