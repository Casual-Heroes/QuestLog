import json
from contextlib import contextmanager
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve

from app.questlog_web.views_soulslike import api_sl_publish_run


class _Result:
    def __init__(self, row=None):
        self.row = row

    def fetchone(self):
        return self.row


class _PublishDb:
    def __init__(self, row):
        self.row = row
        self.statements = []
        self.committed = False

    def execute(self, statement, params=None):
        sql = str(statement)
        self.statements.append((sql, params or {}))
        if 'SELECT id, is_public' in sql:
            return _Result(self.row)
        return _Result()

    def commit(self):
        self.committed = True


class SoulslikeActivationTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()

    def test_publish_route_is_registered(self):
        match = resolve('/api/soulslike/session/run-token/publish/')
        self.assertEqual(match.url_name, 'api_sl_publish_run')
        self.assertEqual(match.kwargs['token'], 'run-token')

    def test_publish_makes_owned_run_discoverable(self):
        db = _PublishDb((17, 0))

        @contextmanager
        def session():
            yield db

        request = self.factory.post(
            '/api/soulslike/session/run-token/publish/',
            data='{}',
            content_type='application/json',
            HTTP_X_LISTENER_KEY='ql_test',
        )
        with patch(
            'app.questlog_web.views_soulslike._resolve_listener_key',
            return_value=42,
        ), patch(
            'app.questlog_web.views_soulslike.get_db_session',
            side_effect=session,
        ), patch('app.pageview_middleware.record_product_interaction'):
            response = api_sl_publish_run(request, 'run-token')

        payload = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload['is_public'])
        self.assertFalse(payload['already_public'])
        self.assertTrue(payload['live_leaderboard'])
        self.assertTrue(db.committed)
        self.assertTrue(any('SET is_public=1' in sql for sql, _ in db.statements))

    def test_publishing_an_already_public_run_is_idempotent(self):
        db = _PublishDb((17, 1))

        @contextmanager
        def session():
            yield db

        request = self.factory.post(
            '/api/soulslike/session/run-token/publish/',
            data='{}',
            content_type='application/json',
            HTTP_X_LISTENER_KEY='ql_test',
        )
        with patch(
            'app.questlog_web.views_soulslike._resolve_listener_key',
            return_value=42,
        ), patch(
            'app.questlog_web.views_soulslike.get_db_session',
            side_effect=session,
        ):
            response = api_sl_publish_run(request, 'run-token')

        payload = json.loads(response.content)
        self.assertTrue(payload['already_public'])
        self.assertTrue(payload['live_leaderboard'])
        self.assertFalse(db.committed)
