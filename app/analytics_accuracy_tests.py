from unittest import TestCase
from unittest.mock import patch

from app import pageview_middleware
from django.http import HttpResponse
from django.test import RequestFactory


class _Connection:
    def __init__(self):
        self.statements = []
        self.committed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def execute(self, statement, params):
        self.statements.append((str(statement), params))

    def commit(self):
        self.committed = True


class _Engine:
    def __init__(self, connection):
        self.connection = connection

    def connect(self):
        return self.connection


class PageViewAccuracyTests(TestCase):
    def test_every_non_api_page_has_a_section(self):
        self.assertEqual(pageview_middleware._classify_path('/'), 'home')
        self.assertEqual(
            pageview_middleware._classify_path('/my-questlog/'),
            'my_questlog',
        )
        self.assertEqual(
            pageview_middleware._classify_path('/gameswefound/'),
            'discover',
        )
        self.assertEqual(pageview_middleware._classify_path('/feedback/'), 'feedback')
        self.assertEqual(pageview_middleware._classify_path('/messages/'), 'messages')
        self.assertEqual(pageview_middleware._classify_path('/future-page/'), 'other')

    @patch('app.db.get_engine')
    def test_writer_inserts_each_page_load_without_daily_dedup(self, get_engine):
        connection = _Connection()
        get_engine.return_value = _Engine(connection)

        pageview_middleware._write_view(
            '/feedback/', 'feedback', '203.0.113.4', 42, None,
            'direct', 'none', None, False,
        )

        self.assertTrue(connection.committed)
        self.assertEqual(len(connection.statements), 1)
        sql, params = connection.statements[0]
        self.assertIn('INSERT INTO web_page_views', sql)
        self.assertNotIn('SELECT', sql.upper())
        self.assertEqual(params['path'], '/feedback/')
        self.assertEqual(params['section'], 'feedback')

    def test_service_worker_is_not_counted_as_a_page_view(self):
        request = RequestFactory().get('/soulslike/sw.js')
        middleware = pageview_middleware.PageViewMiddleware(
            lambda _request: HttpResponse(
                'self.addEventListener("fetch", () => {});',
                content_type='application/javascript',
            )
        )

        with patch.object(pageview_middleware._executor, 'submit') as submit:
            response = middleware(request)

        self.assertEqual(response.status_code, 200)
        submit.assert_not_called()
