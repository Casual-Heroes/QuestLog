import json

from django.test import SimpleTestCase


class SoulslikeWriteSecurityTests(SimpleTestCase):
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
