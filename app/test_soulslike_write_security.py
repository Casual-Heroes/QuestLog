import json
from contextlib import nullcontext
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.middleware.csrf import _get_new_csrf_string
from django.test import RequestFactory, SimpleTestCase, override_settings

from app.questlog_web.views_soulslike import _owner_uid_from_request


@override_settings(SECURE_SSL_REDIRECT=False)
class SoulslikeWriteSecurityTests(SimpleTestCase):
    @patch(
        'app.questlog_web.views_soulslike._owner_uid_from_request',
        return_value=7,
    )
    @patch('app.questlog_web.views_soulslike.get_db_session')
    def test_focus_seeds_current_registry_boss_missing_from_older_run(
        self, session_factory, _owner,
    ):
        db = MagicMock()
        session_result = MagicMock()
        session_result.fetchone.return_value = (41, 'elden_ring', 'vanilla')
        missing_result = MagicMock()
        missing_result.fetchone.return_value = None
        registry_result = MagicMock()
        registry_result.fetchall.return_value = [(
            'Nox Swordstress & Nox Priest (Sellia, Town of Sorcery)',
            'Nox Swordstress & Nox Priest',
            'Sellia, Town of Sorcery',
            'Caelid',
            'great_enemy',
        )]
        db.execute.side_effect = [
            session_result,
            missing_result,
            registry_result,
            MagicMock(),
            MagicMock(),
        ]
        session_factory.return_value = nullcontext(db)

        response = self.client.post(
            '/api/soulslike/session/older-run/set-focus/',
            data=json.dumps({
                'boss_name': 'Nox Swordstress & Nox Priest',
                'boss_key': (
                    'Nox Swordstress & Nox Priest '
                    '(Sellia, Town of Sorcery)'
                ),
            }),
            content_type='application/json',
        )

        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.json()['ok'])
        self.assertEqual(db.execute.call_count, 5)
        insert_params = db.execute.call_args_list[3].args[1]
        self.assertEqual(insert_params['sid'], 41)
        self.assertEqual(
            insert_params['name'], 'Nox Swordstress & Nox Priest',
        )
        db.commit.assert_called_once()

    def test_cookie_authenticated_dual_auth_write_requires_csrf(self):
        request = RequestFactory().post('/api/soulslike/session/test/death/')
        request.session = {'web_user_id': 7}
        db = MagicMock()
        db.execute.return_value.fetchone.return_value = (7,)

        with patch(
            'app.questlog_web.views_soulslike.get_db_session',
            return_value=nullcontext(db),
        ):
            self.assertIsNone(_owner_uid_from_request(request))

    def test_cookie_authenticated_dual_auth_write_accepts_valid_csrf(self):
        request = RequestFactory().post('/api/soulslike/session/test/death/')
        request.session = {'web_user_id': 7}
        csrf_token = _get_new_csrf_string()
        request.COOKIES[settings.CSRF_COOKIE_NAME] = csrf_token
        request.META['HTTP_X_CSRFTOKEN'] = csrf_token
        db = MagicMock()
        db.execute.return_value.fetchone.return_value = (7,)

        with patch(
            'app.questlog_web.views_soulslike.get_db_session',
            return_value=nullcontext(db),
        ):
            self.assertEqual(_owner_uid_from_request(request), 7)

    def test_restricted_cookie_session_is_flushed_before_csrf_or_write(self):
        request = RequestFactory().post('/api/soulslike/session/test/death/')
        request.session = MagicMock()
        request.session.get.return_value = 7
        db = MagicMock()
        db.execute.return_value.fetchone.return_value = None

        with patch(
            'app.questlog_web.views_soulslike.get_db_session',
            return_value=nullcontext(db),
        ):
            self.assertIsNone(_owner_uid_from_request(request))

        request.session.flush.assert_called_once_with()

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
