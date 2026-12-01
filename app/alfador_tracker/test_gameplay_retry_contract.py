"""Read-only investigation vectors using disposable in-memory SQLite fixtures.

No changes to gameplay/items/views/rate contracts. A 409 is not a retry-after
response: retain its reason, discard stale read pages and reconcile explicitly.
"""
import json
from unittest.mock import patch

from django.test import SimpleTestCase
from sqlalchemy import delete, text

from . import enrollment_schema, gameplay, gameplay_views, service, views
from .protocol import TrackerError
from . import test_gameplay as fixtures


class GameplayRetryContractTests(SimpleTestCase):
    def setUp(self):
        # Reuse synthetic setup without inheriting/rerunning the entire suite.
        self.fixture = fixtures.GameplayTests(methodName='runTest')
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.setUp()

    def items(self, **query):
        f = self.fixture
        with f.db() as db:
            return gameplay.items(db, f.principal, f.public, query)

    def test_read_clock_ticks_do_not_invalidate_item_snapshot(self):
        f = self.fixture
        before = f.arm()
        after = f.read(f.ms + 1000)
        self.assertGreater(after['session_sec'], before['session_sec'])
        self.assertEqual(before['progress_revision'], after['progress_revision'])
        page = self.items(expected_revision=before['progress_revision'])
        self.assertEqual(page['progress_revision'], before['progress_revision'])

    def test_unrelated_death_invalidates_progress_revision_even_if_items_unchanged(self):
        f = self.fixture
        f.arm()
        before = self.items()
        collection_revision = f.read()['collections']['revision']
        reply = f.ingest([f.event('death', boss_key=None)])
        self.assertNotEqual(reply['progress_revision'], before['progress_revision'])
        self.assertEqual(reply['collections']['revision'], collection_revision)
        with self.assertRaises(TrackerError) as caught:
            self.items(expected_revision=before['progress_revision'])
        self.assertEqual((caught.exception.status, caught.exception.code), (409, 'revision_conflict'))
        current = f.read()
        page = self.items(expected_revision=current['progress_revision'])
        self.assertEqual(page['items'], before['items'])

    def test_pagination_must_keep_first_page_revision_and_restart_on_change(self):
        f = self.fixture
        f.arm()
        with f.db() as db:
            db.execute(text("INSERT INTO sl_collection_item_status VALUES "
                            "(3,1,'Second synthetic item','weapon',0,NULL,NULL)"))
        first = self.items(limit='1')
        expected = first['progress_revision']
        self.assertEqual(first['next_offset'], 1)
        # A collection change between pages invalidates a whole-snapshot read.
        with f.db() as db:
            db.execute(text('UPDATE sl_collection_item_status SET is_collected=1 WHERE id=3'))
        with self.assertRaises(TrackerError) as caught:
            self.items(limit='1', offset='1', expected_revision=expected)
        self.assertEqual(caught.exception.code, 'revision_conflict')
        fresh = self.items(limit='1')
        second = self.items(limit='1', offset='1', expected_revision=fresh['progress_revision'])
        self.assertTrue(second['items'][0]['collected'])
        self.assertEqual(second['progress_revision'], fresh['progress_revision'])

    def test_missing_binding_is_distinct_from_revision_conflict_and_no_wait_header(self):
        f = self.fixture
        with f.db() as db:
            db.execute(delete(enrollment_schema.bindings).where(
                enrollment_schema.bindings.c.owner_id == f.principal.owner))
        with self.assertRaises(TrackerError) as caught:
            self.items()
        self.assertEqual((caught.exception.status, caught.exception.code),
                         (409, 'enrollment_required_for_this_device'))
        response = views.failure(caught.exception, 'synthetic-request')
        self.assertNotIn('Retry-After', response)

    def test_native_items_wrapper_retains_revision_conflict_not_wait(self):
        f = self.fixture
        f.arm()
        stale = self.items()['progress_revision']
        f.ingest([f.event('death', boss_key=None)])
        request = f.factory.get('/api/v1/alfador-tracker/gameplay/journeys/' + f.public + '/items/',
                                {'expected_revision': stale},
                                HTTP_AUTHORIZATION='Bearer ' + f.token['access_token'],
                                HTTP_X_APP_VERSION='1.0.24', HTTP_X_QUESTLOG_PROTOCOL='1')
        with patch.object(views, 'session', f.db):
            response = gameplay_views.items(request, journey_id=f.public)
        self.assertEqual(response.status_code, 409)
        self.assertEqual(json.loads(response.content)['error'], 'revision_conflict')
        self.assertNotIn('Retry-After', response)
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_existing_rate_boundary_is_fixed_window_and_not_conflict(self):
        f = self.fixture
        with f.db() as db:
            for _ in range(3):
                service.rate(db, 'synthetic-retry-investigation', 3, now=120)
        with f.db() as db:
            with self.assertRaises(TrackerError) as caught:
                service.rate(db, 'synthetic-retry-investigation', 3, now=121)
            self.assertEqual((caught.exception.status, caught.exception.code), (429, 'rate_limited'))
            response = views.failure(caught.exception, 'synthetic-request')
            self.assertEqual(response['Retry-After'], '60')
            self.assertEqual(service.rate(db, 'synthetic-retry-investigation', 3, now=180), 1)
