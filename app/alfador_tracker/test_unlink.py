"""Unlink/relink acceptance on disposable SQLite data, never player records."""
from copy import deepcopy
import json
from uuid import uuid4
from django.test import SimpleTestCase
from sqlalchemy import select, text
from unittest.mock import patch
from . import test_gameplay as fixture, enrollment, enrollment_schema as e
from . import unlink as core, unlink_schema as s, gameplay_schema as gs, recovery
from .protocol import TrackerError


class UnlinkTests(SimpleTestCase):
    db = fixture.GameplayTests.db
    authorization = fixture.GameplayTests.authorization
    issue = fixture.GameplayTests.issue
    principal_for = fixture.GameplayTests.principal_for
    begin = fixture.GameplayTests.begin
    approve = fixture.GameplayTests.approve
    approved_data = fixture.GameplayTests.approved_data
    consume = fixture.GameplayTests.consume
    read = fixture.GameplayTests.read
    context = fixture.GameplayTests.context
    action = fixture.GameplayTests.action
    pulse = fixture.GameplayTests.pulse

    def setUp(self):
        fixture.GameplayTests.setUp(self)
        s.metadata.create_all(self.engine)

    def unlink(self, key=None, revision=None, owner=1, source=1):
        with self.db() as db:
            return core.revoke(db, owner, source, revision or self.binding['revision'], key or str(uuid4()), now=self.now)

    def test_preserves_all_journey_data_except_control_flags(self):
        self.action('start'); self.pulse()
        with self.db() as db:
            before = dict(db.execute(text('SELECT * FROM sl_collection_sessions WHERE id=1')).mappings().one())
            original = dict(db.execute(select(e.bindings)).mappings().one())
            state = dict(db.execute(select(gs.state)).mappings().one())
        self.unlink()
        with self.db() as db:
            after = dict(db.execute(text('SELECT * FROM sl_collection_sessions WHERE id=1')).mappings().one())
            for field in ('is_paused', 'listener_game_running', 'listener_last_ping'):
                after[field] = before[field]
            self.assertEqual(before, after)
            event = db.execute(select(s.events)).mappings().one()
            self.assertEqual(json.loads(event['binding_json']), original)
            self.assertEqual(json.loads(event['state_json']), state)
        with self.assertRaises(TrackerError):
            self.pulse()

    def test_unlink_then_normal_link_new_character_without_history_reset(self):
        self.action('start'); unlink_key=str(uuid4()); self.unlink(unlink_key)
        new_data = {**self.data, 'character_label': 'Ryven', 'save_slot': 6,
            'character_identity': '7'*32, 'existing_lock_commitment': '8'*64}
        with self.db() as db:
            request = enrollment.begin(db, self.principal, new_data, str(uuid4()), now=self.now)
            enrollment.review(db, 1, request['id'], 'approve', now=self.now)
            approved = enrollment.get(db, self.principal, request['id'], now=self.now)
            result = enrollment.consume(db, self.principal, request['id'], {
                'approval_permit': approved['approval_permit'], 'existing_lock_commitment': '8'*64,
                'preserved_existing_locks': True}, str(uuid4()), now=self.now)
        self.assertNotEqual(result['id'], self.binding['id'])
        with self.db() as db:
            binding = db.execute(select(e.bindings)).mappings().one()
            self.assertEqual(json.loads(binding['claim_json'])['character_label'], 'Ryven')
            self.assertFalse(core.is_unlinked(db, binding))
            self.assertEqual(db.execute(select(gs.state.c.binding_id)).scalar_one(), result['id'])
            self.assertEqual(db.execute(select(gs.state.c.mode)).scalar_one(), 'disarmed')
            self.assertEqual(len(db.execute(select(e.requests)).all()), 2)
            self.assertEqual(db.execute(text('SELECT death_count FROM sl_collection_sessions WHERE id=1')).scalar_one(), 3)
            with self.assertRaises(TrackerError):
                enrollment.receipt(db, self.principal, self.binding['id'])
        with self.assertRaises(TrackerError):
            self.unlink(unlink_key)

    def test_cannot_relink_active_binding_or_recover_unlinked_binding(self):
        with self.assertRaises(TrackerError):
            self.begin()
        self.unlink()
        with self.db() as db, self.assertRaises(TrackerError):
            recovery._binding(db, 1, self.public)

    def test_foreign_owner_stale_revision_and_replay(self):
        with self.assertRaises(TrackerError):
            self.unlink(owner=2)
        with self.assertRaises(TrackerError):
            self.unlink(revision='0'*64)
        key = str(uuid4()); self.unlink(key)
        self.assertTrue(self.unlink(key)['replayed'])
        with self.db() as db:
            self.assertEqual(len(db.execute(select(s.events)).all()), 1)

    def test_native_read_returns_owner_browser_action_and_exact_unlink_receipt(self):
        from . import unlink_views
        def info():
            request = self.factory.get('/api/v1/alfador-tracker/me/journeys/'+self.public+'/tracker-link/',
                HTTP_AUTHORIZATION='Bearer '+self.token['access_token'], HTTP_X_APP_VERSION='1.0.23',
                HTTP_X_QUESTLOG_PROTOCOL='1')
            with patch('app.alfador_tracker.views.session', self.db):
                response = unlink_views.info(request, self.public)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response['Cache-Control'], 'no-store')
            return json.loads(response.content)
        self.assertTrue(info()['linked'])
        self.unlink()
        result = info()
        self.assertFalse(result['linked'])
        self.assertEqual(result['unlink_receipt']['binding_id'], self.binding['id'])
        self.assertEqual(result['unlink_receipt']['proof'], 'owner_browser_unlink')
