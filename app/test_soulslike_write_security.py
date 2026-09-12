import json
from contextlib import nullcontext
from unittest.mock import patch

from django.conf import settings
from django.middleware.csrf import _get_new_csrf_string
from django.test import RequestFactory, SimpleTestCase, override_settings

from app.questlog_web.views_soulslike import _owner_uid_from_request


@override_settings(SECURE_SSL_REDIRECT=False)
class SoulslikeWriteSecurityTests(SimpleTestCase):
    def test_cookie_authenticated_dual_auth_write_requires_csrf(self):
        request = RequestFactory().post('/api/soulslike/session/test/death/')
        request.session = {'web_user_id': 7}

        self.assertIsNone(_owner_uid_from_request(request))

    def test_cookie_authenticated_dual_auth_write_accepts_valid_csrf(self):
        request = RequestFactory().post('/api/soulslike/session/test/death/')
        request.session = {'web_user_id': 7}
        csrf_token = _get_new_csrf_string()
        request.COOKIES[settings.CSRF_COOKIE_NAME] = csrf_token
        request.META['HTTP_X_CSRFTOKEN'] = csrf_token

        self.assertEqual(_owner_uid_from_request(request), 7)

    @patch(
        'app.questlog_web.views_soulslike._resolve_listener_key',
        return_value=7,
    )
    def test_listener_key_write_does_not_require_browser_csrf(self, _resolve):
        request = RequestFactory().post(
            '/api/soulslike/session/test/death/',
            HTTP_X_LISTENER_KEY='ql_test',
        )
        request.session = {}

        self.assertEqual(_owner_uid_from_request(request), 7)

    def test_featured_run_preference_requires_login(self):
        response = self.client.post(
            '/api/soulslike/runs/featured/',
            data=json.dumps({'token': 'someone-elses-run'}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 401)
        self.assertFalse(response.json().get('ok'))

    def test_run_delete_requires_an_owner_login_or_listener_key(self):
        response = self.client.delete(
            '/api/soulslike/session/public-token/delete/',
            data=json.dumps({'remove_from_leaderboard': True}),
            content_type='application/json',
        )
        self.assertEqual(response.status_code, 401)
        self.assertEqual(response.json().get('error'), 'Authentication required')

    def test_personal_leaderboard_api_requires_a_questlog_account(self):
        response = self.client.get('/api/soulslike/leaderboards/?scope=personal')
        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json().get('error'),
            'QuestLog account required',
        )

    def test_leaderboard_page_is_public(self):
        response = self.client.get('/soulslike/leaderboards/')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Community')
        self.assertNotContains(response, 'data-scope="personal"')

    @patch('app.questlog_web.views_soulslike._sl_leaderboard_session_rows', return_value=[])
    @patch('app.questlog_web.views_soulslike.get_db_session')
    def test_community_leaderboard_api_is_public(self, session_factory, _rows):
        session_factory.return_value = nullcontext(object())
        response = self.client.get('/api/soulslike/leaderboards/?scope=community')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json().get('scope'), 'community')
        self.assertEqual(response.json().get('entries'), [])

    def test_public_run_token_cannot_mutate_deaths_or_session_state(self):
        writes = (
            ('/api/soulslike/session/public-token/death/', {'source': 'manual'}),
            ('/api/soulslike/session/public-token/heartbeat/', {'game_running': True}),
            ('/api/soulslike/session/public-token/subtract-death/', {}),
            ('/api/soulslike/session/public-token/seed-bosses/', {}),
        )
        for path, payload in writes:
            with self.subTest(path=path):
                response = self.client.post(
                    path,
                    data=json.dumps(payload),
                    content_type='application/json',
                )
                self.assertEqual(response.status_code, 401)
                self.assertEqual(
                    response.json().get('error'),
                    'Authentication required',
                )
