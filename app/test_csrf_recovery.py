from pathlib import Path

from django.test import Client, SimpleTestCase


ROOT = Path(__file__).resolve().parent.parent


class CsrfRecoveryTests(SimpleTestCase):
    def setUp(self):
        self.client = Client(enforce_csrf_checks=True)

    def test_api_csrf_failure_is_machine_readable_and_refreshable(self):
        self.client.cookies['csrftoken'] = 'a' * 32
        rejected = self.client.post(
            '/api/ffxiv/housing/sync/',
            data='{"world_id": 1}',
            content_type='application/json',
            HTTP_ACCEPT='application/json',
            HTTP_REFERER='https://testserver/ffxiv/tools/housing/',
            HTTP_X_CSRFTOKEN='b' * 32,
            secure=True,
        )
        self.assertEqual(rejected.status_code, 403)
        self.assertEqual(rejected.json()['code'], 'csrf_failed')
        self.assertEqual(rejected['X-QuestLog-CSRF-Failed'], '1')
        self.assertEqual(rejected['Cache-Control'], 'no-store')

        refreshed = self.client.get('/api/security/csrf-token/', secure=True)
        self.assertEqual(refreshed.status_code, 200)
        token = refreshed.json()['csrf_token']
        self.assertTrue(token)
        self.assertEqual(refreshed['Cache-Control'], 'no-store')
        self.assertTrue(self.client.cookies['csrftoken']['httponly'])

        accepted_by_csrf = self.client.post(
            '/api/ffxiv/housing/sync/',
            data='{"world_id": 1}',
            content_type='application/json',
            HTTP_ACCEPT='application/json',
            HTTP_REFERER='https://testserver/ffxiv/tools/housing/',
            HTTP_X_CSRFTOKEN=token,
            secure=True,
        )
        self.assertEqual(accepted_by_csrf.status_code, 401)
        self.assertEqual(accepted_by_csrf.json()['error'], 'Authentication required')

    def test_global_fetch_retries_only_an_identified_csrf_rejection(self):
        template = (ROOT / 'app/templates/base.html').read_text(encoding='utf-8')
        self.assertIn("X-QuestLog-CSRF-Failed", template)
        self.assertIn("/api/security/csrf-token/", template)
        self.assertIn("credentials: 'same-origin'", template)
