from contextlib import nullcontext
from unittest.mock import patch

from django.http import Http404
from django.test import RequestFactory, SimpleTestCase
from sqlalchemy import create_engine, text

from app.questlog_web import soulslike_read_access as access
from app.questlog_web import views_soulslike as views


class SoulslikeReadAccessTests(SimpleTestCase):
    def setUp(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        self.db = self.enterContext(engine.begin())
        for sql in (
            'CREATE TABLE web_users (id INTEGER, is_banned INTEGER, is_disabled INTEGER)',
            'CREATE TABLE sl_collection_sessions (id INTEGER, session_token TEXT, user_id INTEGER, '
            'is_public INTEGER, is_archived INTEGER)',
            'CREATE TABLE sl_journey_overlay_access (session_id INTEGER PRIMARY KEY, nonce TEXT)',
            'INSERT INTO web_users VALUES (7, 0, 0), (8, 0, 0)',
            "INSERT INTO sl_collection_sessions VALUES (41, 'private-fixture', 7, 0, 0), "
            "(42, 'public-fixture', 8, 1, 0)",
            "INSERT INTO sl_journey_overlay_access VALUES (41, 'fixture-nonce')",
        ):
            self.db.execute(text(sql))
        self.factory = RequestFactory()

    def test_journey_reference_requires_public_visibility_or_ownership(self):
        self.assertIsNone(access.resolve_journey_read(self.db, 'private-fixture', None))
        self.assertIsNone(access.resolve_journey_read(self.db, 'public-41', 8))
        self.assertEqual(access.resolve_journey_read(self.db, 'private-fixture', 7)[1], 'owner')
        self.assertEqual(access.resolve_journey_read(self.db, 'public-42', None)[1], 'public')
        self.db.execute(text('UPDATE sl_collection_sessions SET is_public=0 WHERE id=42'))
        self.assertIsNone(access.resolve_journey_read(self.db, 'public-42', None))
        self.assertIsNone(access.resolve_journey_read(self.db, 'public-fixture', None))

    def test_private_overlay_credential_is_scoped_and_revocable(self):
        key = access.overlay_reference(self.db, 41)
        self.assertEqual(access.resolve_journey_read(self.db, 'public-41', None, overlay_key=key)[1], 'overlay')
        self.assertIsNone(access.resolve_journey_read(self.db, 'public-42', None, overlay_key=key))
        self.assertIsNone(access.resolve_journey_read(self.db, key, None))
        access.replace_overlay_credential(self.db, 41, revoke=True)
        self.assertIsNone(access.resolve_journey_read(self.db, 'public-41', None, overlay_key=key))
        self.assertEqual(access.resolve_journey_read(self.db, 'private-fixture', 7)[0]['id'], 41)

    def test_private_status_stream_and_manifest_deny_anonymous_legacy_reference(self):
        request = self.factory.get('/')
        with patch.object(views, 'get_db_session', side_effect=lambda: nullcontext(self.db)):
            self.assertEqual(views.api_sl_session_status(request, 'private-fixture').status_code, 404)
            self.assertEqual(views.api_sl_stream(request, 'private-fixture').status_code, 404)
            with self.assertRaises(Http404):
                views.sl_run_manifest(request, 'private-fixture')

    def test_stream_closes_after_visibility_changes(self):
        request = self.factory.get('/', REMOTE_ADDR='198.51.100.8')
        with patch.object(views, 'get_db_session', side_effect=lambda: nullcontext(self.db)):
            response = views.api_sl_stream(request, 'public-42')
            self.addCleanup(response.close)
            stream = iter(response.streaming_content)
            self.assertIn(b'connected', next(stream))
            self.db.execute(text('UPDATE sl_collection_sessions SET is_public=0 WHERE id=42'))
            views.sse_publish('public-fixture', {'event': 'death', 'deaths': 1})
            self.assertEqual(list(stream), [])
