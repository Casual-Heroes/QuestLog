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

    def test_overlay_boss_list_keeps_display_fields_only(self):
        self.assertEqual(access.overlay_boss_list([{
            'name': 'Fixture boss', 'region': 'Fixture region', 'tier': 'boss',
            'defeated': True, 'key': 'internal-key', 'deaths': 2,
        }]), [{
            'name': 'Fixture boss', 'region': 'Fixture region',
            'tier': 'boss', 'defeated': True,
        }])

    def test_credential_changes_audit_success_and_denials_without_the_credential(self):
        from inspect import unwrap
        from types import SimpleNamespace
        from unittest.mock import MagicMock

        handler = unwrap(views.sl_manage_overlay_access)
        for actor, action, reference, expected, code in (
            (7, 'rotate', 'private-fixture', 'success', 302),
            (7, 'revoke', 'private-fixture', 'success', 302),
            (8, 'revoke', 'private-fixture', 'denied', 404),
            (7, 'private-fixture', 'private-fixture', 'rejected', 400),
        ):
            with self.subTest(actor=actor, action=action):
                req = self.factory.post('/', {'action': action})
                req.web_user = SimpleNamespace(id=actor, username='fixture')
                db = MagicMock()
                db.execute.side_effect = self.db.execute
                with (
                    patch.object(views, 'get_db_session', return_value=nullcontext(db)),
                    patch.object(views, 'replace_overlay_credential') as change,
                ):
                    if code == 404:
                        with self.assertRaises(Http404):
                            handler(req, reference)
                    else:
                        self.assertEqual(handler(req, reference).status_code, code)
                row = db.add.call_args.args[0]
                self.assertEqual(row.admin_user_id, actor)
                self.assertEqual(row.target_id, 41 if expected == 'success' else None)
                self.assertIn(f'"outcome": "{expected}"', row.details)
                self.assertNotIn('private-fixture', row.details)
                self.assertEqual(change.call_count, int(expected == 'success'))
