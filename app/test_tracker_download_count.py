"""Exercise the download-page query against the real per-download row shape."""
import inspect
from unittest.mock import patch

from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase
from sqlalchemy import create_engine, text

from app.questlog_web import views_pages


class TrackerDownloadCountTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.addCleanup(self.engine.dispose)
        with self.engine.begin() as db:
            db.execute(text('''CREATE TABLE web_tracker_download_stats (
                id INTEGER PRIMARY KEY,
                platform VARCHAR(20),
                ip_hash VARCHAR(64),
                created_at BIGINT
            )'''))
        self.request = RequestFactory().get('/soulslike/tracker/')
        self.request.web_user = None

    def page_context(self):
        # Isolate the public page calculation from unrelated navigation/reward
        # decorators; execute the unchanged SQLAlchemy query against SQLite.
        with patch('app.db.get_db_session', side_effect=self.engine.begin), patch.object(
                views_pages, 'render', return_value=HttpResponse('fixture')) as render:
            response = inspect.unwrap(views_pages.soulslike_tracker)(self.request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(render.call_args.args[1], 'questlog_web/soulslike_tracker.html')
        return render.call_args.args[2]

    def test_empty_download_table_returns_zero(self):
        self.assertEqual(self.page_context()['download_count'], 0)

    def test_counts_each_download_row_without_count_column(self):
        with self.engine.begin() as db:
            db.execute(text('INSERT INTO web_tracker_download_stats (platform, created_at) VALUES (:p, :t)'),
                       [{'p': 'windows', 't': 1}, {'p': 'linux', 't': 2}, {'p': None, 't': 3}])
        self.assertEqual(self.page_context()['download_count'], 3)

    def test_unavailable_database_preserves_zero_fallback(self):
        with patch('app.db.get_db_session', side_effect=RuntimeError('fixture database unavailable')), patch.object(
                views_pages, 'render', return_value=HttpResponse('fixture')) as render:
            response = inspect.unwrap(views_pages.soulslike_tracker)(self.request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(render.call_args.args[2]['download_count'], 0)
