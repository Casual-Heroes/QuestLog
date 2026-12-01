"""Disposable correction tests: no real saves, accounts, cache flush or installation."""
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
from urllib.parse import urlencode

from django.test import SimpleTestCase, Client, override_settings
from django.http import HttpResponse
from jsonschema import Draft202012Validator
from sqlalchemy import select, text, update

from . import correction as core, correction_schema as s, correction_views as views
from . import test_recovery as fixtures, test_gameplay as play_fixtures
from . import gameplay, gameplay_schema as gs, enrollment_schema as es, schema as auth, service
from .protocol import TrackerError


class CorrectionTests(SimpleTestCase):
    db = fixtures.RecoveryTests.db
    authorization = fixtures.RecoveryTests.authorization
    issue = fixtures.RecoveryTests.issue
    principal_for = fixtures.RecoveryTests.principal_for
    begin = fixtures.RecoveryTests.begin
    approve = fixtures.RecoveryTests.approve
    approved_data = fixtures.RecoveryTests.approved_data
    consume = fixtures.RecoveryTests.consume
    auth = fixtures.RecoveryTests.auth
    binding_row = fixtures.RecoveryTests.binding_row
    read = play_fixtures.GameplayTests.read
    context = play_fixtures.GameplayTests.context
    action = play_fixtures.GameplayTests.action
    pulse = play_fixtures.GameplayTests.pulse

    def setUp(self):
        fixtures.RecoveryTests.setUp(self)
        s.metadata.create_all(self.engine)
        with self.db() as db:
            db.execute(s.policy.insert().values(id='correction', enabled=True, owner_ids='[1]'))
        self.target = {'journey_id': self.public, 'binding_id': self.binding['id'],
            'expected_binding_revision': self.binding['revision']}
        self.claim = {**self.data, 'character_label': 'New character', 'save_slot': 6,
            'character_identity': '9'*32, 'existing_lock_commitment': '8'*64}

    def start(self, data=None, principal=None, key=None):
        with self.db() as db:
            return core.begin(db, principal or self.new, self.target if data is None else data,
                key or str(uuid4()), now=self.now)

    def evidence_data(self, request):
        return {'challenge': request['challenge'], 'observed_at': self.now,
            'previous_lock_commitment': self.data['existing_lock_commitment'], 'claim': deepcopy(self.claim)}

    def submit(self, request, data=None, now=None):
        with self.db() as db:
            return core.evidence(db, self.new, request['id'], self.evidence_data(request) if data is None else data,
                now=self.now if now is None else now)

    def review(self, request, owner=1, decision='approve', now=None):
        with self.db() as db:
            return core.review(db, owner, request['id'], decision, now=self.now if now is None else now)

    def state(self, request, principal=None):
        with self.db() as db:
            return core.get(db, principal or self.new, request['id'], now=self.now)

    def apply(self, request, data=None, key=None, principal=None, now=None):
        payload = data if data is not None else {'approval_permit': self.state(request)['approval_permit'],
            'preserved_existing_locks': True}
        with self.db() as db:
            return core.consume(db, principal or self.new, request['id'], payload,
                key or str(uuid4()), now=self.now if now is None else now)

    def approved(self):
        request = self.start(); self.submit(request); self.review(request)
        return request

    def snapshot(self):
        with self.db() as db:
            return {table: [dict(row) for row in db.execute(text('SELECT * FROM '+table)).mappings()]
                for table in ('sl_collection_sessions', 'sl_session_bosses', 'sl_collection_item_status',
                    'sl_death_events', 'sl_err_builds', 'web_at_enrollment_requests', 'web_at_gameplay_events')}

    def test_correction_preserves_history_counters_builds_and_old_receipts(self):
        before = self.snapshot(); original = self.binding_row()
        request = self.approved()
        result = self.apply(request)
        after = self.snapshot()
        for row in after['sl_collection_sessions']:
            if row['id'] == 1:
                for name in ('is_paused', 'listener_game_running', 'listener_last_ping'):
                    row[name] = before['sl_collection_sessions'][0][name]
        self.assertEqual(before, after)
        changed = self.binding_row()
        self.assertEqual(changed['id'], original['id'])
        self.assertEqual(changed['grant_id'], self.new.grant)
        self.assertEqual(changed['save_slot'], 6)
        self.assertEqual(json.loads(changed['claim_json']), self.claim)
        self.assertNotEqual(changed['revision'], original['revision'])
        self.assertFalse(result['save_content_attested'])
        self.assertFalse(result['tracking_activated'])
        with self.db() as db:
            stored = db.execute(select(s.requests)).mappings().one()
            self.assertEqual(json.loads(stored['old_binding_json']), original)

    def test_active_state_fenced_without_resetting_timing_totals(self):
        self.action('start'); self.pulse(now=self.ms+1000)
        with self.db() as db:
            before = dict(db.execute(select(gs.state)).mappings().one())
        self.apply(self.approved())
        with self.db() as db:
            after = dict(db.execute(select(gs.state)).mappings().one())
        for field in ('session_ms', 'life_ms', 'lifetime_ms', 'longest_ms', 'session_deaths',
                'last_death_ms', 'sitting_epoch_ms', 'life_epoch_ms', 'fury_base', 'hollow_base'):
            self.assertEqual(before[field], after[field], field)
        self.assertEqual(after['mode'], 'disarmed')
        self.assertNotEqual(after['epoch'], before['epoch'])
        with self.assertRaises(TrackerError):
            self.pulse(now=self.ms+2000)

    def test_no_write_until_exact_browser_approval(self):
        request = self.start(); before = self.binding_row()
        self.submit(request)
        with self.assertRaises(TrackerError):
            self.apply(request, {'approval_permit': '0'*64, 'preserved_existing_locks': True})
        self.assertEqual(before, self.binding_row())
        self.review(request, decision='deny')
        with self.assertRaises(TrackerError):
            self.apply(request, {'approval_permit': '0'*64, 'preserved_existing_locks': True})

    def test_fresh_challenge_and_observation_required(self):
        request = self.start()
        for field, value in (('challenge', 'wrong'), ('observed_at', self.now+1), ('observed_at', True),
                ('previous_lock_commitment', '0'*64), ('claim', [])):
            data = self.evidence_data(request); data[field] = value
            with self.subTest(field=field, value=value), self.assertRaises(TrackerError):
                self.submit(request, data)
        with self.assertRaises(TrackerError):
            self.submit(request, now=self.now+31)

    def test_identity_change_not_a_label_change(self):
        request = self.start(); data = self.evidence_data(request)
        data['claim'] = {**self.data, 'character_label': 'Only renamed'}
        with self.assertRaises(TrackerError):
            self.submit(request, data)

    def test_foreign_owner_grant_and_browser_review_denied(self):
        request = self.start()
        for principal in (self.other, self.foreign_principal):
            with self.assertRaises(TrackerError):
                self.state(request, principal)
        self.submit(request)
        with self.assertRaises(TrackerError):
            self.review(request, owner=2)

    def test_read_enrollment_and_old_grants_do_not_authorize_correction(self):
        with self.assertRaises(TrackerError):
            self.start(principal=self.old)

    def test_expiry_revocation_and_policy_kill(self):
        request = self.approved(); data = {'approval_permit': self.state(request)['approval_permit'],
            'preserved_existing_locks': True}
        with self.assertRaises(TrackerError):
            self.apply(request, data, now=self.now+601)
        with self.db() as db:
            db.execute(update(s.policy).values(enabled=False))
        with self.assertRaises(TrackerError):
            self.apply(request, data)
        with self.db() as db:
            db.execute(update(s.policy).values(enabled=True))
            db.execute(update(auth.grants).where(auth.grants.c.id == self.new.grant).values(revoked_at=self.now))
        with self.assertRaises(TrackerError):
            self.apply(request, data)

    def test_stale_revision_and_release_cannot_change_binding(self):
        with self.assertRaises(TrackerError):
            self.start({**self.target, 'expected_binding_revision': '0'*64})
        request = self.approved()
        with self.db() as db:
            db.execute(update(es.bindings).values(revision='7'*64))
        with self.assertRaises(TrackerError):
            self.apply(request)

    def test_release_change_and_finalized_competition_reject(self):
        request = self.approved()
        with patch('app.alfador_tracker.enrollment.release', return_value={**self.release, 'sha256': 'b'*64}):
            with self.assertRaises(TrackerError):
                self.apply(request)
        with self.db() as db:
            db.execute(text('UPDATE sl_collection_sessions SET leaderboard_submitted_at=1 WHERE id=1'))
        with self.assertRaises(TrackerError):
            self.apply(request)

    def test_single_use_lost_receipt_and_evidence_immutable_after_approval(self):
        key = str(uuid4()); request = self.start(key=key)
        self.assertEqual(request, self.start(key=key))
        self.submit(request); self.review(request)
        with self.assertRaises(TrackerError):
            self.submit(request)
        payload = {'approval_permit': self.state(request)['approval_permit'], 'preserved_existing_locks': True}
        consume_key = str(uuid4()); receipt = self.apply(request, payload, consume_key)
        self.assertEqual(receipt, self.apply(request, payload, consume_key))
        self.assertEqual(receipt, self.state(request)['receipt'])
        with self.assertRaises(TrackerError):
            self.apply(request, payload)

    def test_racing_approved_corrections_have_only_one_winner(self):
        one = self.approved(); two = self.approved()
        self.apply(one)
        with self.assertRaises(TrackerError):
            self.apply(two)

    def test_same_save_slot_bound_elsewhere_rolls_back_everything(self):
        request = self.approved(); before = self.binding_row()
        with self.db() as db:
            db.execute(es.bindings.insert().values(**{**before, 'id': 'z'*32, 'journey_id': 'j'*32,
                'source_id': 3, 'save_slot': self.claim['save_slot']}))
        with self.assertRaises(TrackerError):
            self.apply(request)
        with self.db() as db:
            current = dict(db.execute(select(es.bindings).where(es.bindings.c.id == before['id'])).mappings().one())
        self.assertEqual(before, current)
        self.assertEqual(self.state(request)['status'], 'approved')

    def test_final_authorization_failure_rolls_back_even_for_direct_caller(self):
        request = self.approved(); before = self.binding_row()
        payload = {'approval_permit': self.state(request)['approval_permit'], 'preserved_existing_locks': True}
        original = core._grant; calls = []
        def revoked(*args, **kwargs):
            calls.append(1)
            if len(calls) == 2:
                raise TrackerError('invalid_token', status=401)
            return original(*args, **kwargs)
        with self.db() as db, patch.object(core, '_grant', side_effect=revoked):
            with self.assertRaises(TrackerError):
                core.consume(db, self.new, request['id'], payload, str(uuid4()), now=self.now)
        self.assertEqual(before, self.binding_row())

    def test_native_final_authorization_rolls_back_and_response_uncached(self):
        request = self.approved(); before = self.binding_row()
        data = {'approval_permit': self.state(request)['approval_permit'], 'preserved_existing_locks': True}
        native = self.factory.post(core.ROOT+request['id']+'/consume/', json.dumps(data),
            content_type='application/json', HTTP_AUTHORIZATION='Bearer '+self.new_token['access_token'],
            HTTP_X_APP_VERSION='1.0.23', HTTP_X_QUESTLOG_PROTOCOL='1', HTTP_IDEMPOTENCY_KEY=str(uuid4()))
        original = service.authenticate
        def final_denied(*args, **kwargs):
            if kwargs.get('final'):
                raise TrackerError('invalid_token', status=401)
            return original(*args, **kwargs)
        with patch('app.alfador_tracker.views.session', self.db), patch.object(service, 'authenticate', side_effect=final_denied):
            result = views.consume(native, request['id'])
        self.assertEqual(result.status_code, 401)
        self.assertEqual(result['Cache-Control'], 'no-store')
        self.assertEqual(before, self.binding_row())

    def test_browser_requires_exact_confirmation_and_owner(self):
        request = self.start(); self.submit(request)
        for owner, data, status in ((1, {'decision': 'approve'}, 400),
                (2, {'decision': 'approve', 'confirm_correction': 'yes'}, 404),
                (1, {'decision': 'approve', 'confirm_correction': 'yes', 'owner_id': '1'}, 400),
                (1, {'decision': 'approve', 'confirm_correction': 'yes'}, 200)):
            native = self.factory.post('/alfador-tracker/binding-corrections/'+request['id']+'/',
                urlencode(data), content_type='application/x-www-form-urlencoded')
            native._dont_enforce_csrf_checks = True
            with patch.object(views, 'session', self.db), patch.object(views, 'get_web_user',
                    return_value=SimpleNamespace(id=owner, username='Owner')), \
                    patch.object(views, 'render', return_value=HttpResponse('review')):
                result = views.review(native, request['id'])
            self.assertEqual(result.status_code, status)
            self.assertEqual(result['Cache-Control'], 'no-store')

    def test_ordinary_recovery_still_rejects_new_character(self):
        from . import recovery
        with self.db() as db:
            with self.assertRaises(TrackerError):
                recovery.begin(db, self.new, {**self.recovery_data,
                    'character_identity': self.claim['character_identity'], 'save_slot': 6}, str(uuid4()), now=self.now)

    def test_recovery_permit_is_not_correction_approval(self):
        from . import recovery, recovery_schema
        with self.db() as db:
            request = recovery.begin(db, self.new, self.recovery_data, str(uuid4()), now=self.now)
            recovery.review(db, 1, request['id'], 'approve', now=self.now)
            other_permit = recovery.get(db, self.new, request['id'], now=self.now)['approval_permit']
        request = self.approved()
        with self.assertRaises(TrackerError):
            self.apply(request, {'approval_permit': other_permit, 'preserved_existing_locks': True})

    def test_openapi_accepts_actual_response_and_receipt(self):
        from .openapi_correction import document
        document = document(); schemas = document['components']['schemas']
        request = self.start(); self.submit(request); self.review(request)
        for value, schema in ((self.state(request), 'CorrectionState'),
                (self.apply(request), 'CorrectionReceipt')):
            validator = Draft202012Validator({**document, '$ref': '#/components/schemas/'+schema})
            self.assertEqual(list(validator.iter_errors(value)), [])
        for value in schemas.values():
            Draft202012Validator.check_schema(value)

    def test_browser_autoescapes_claims_no_permit_and_requires_csrf(self):
        request = self.start(); payload = self.evidence_data(request)
        payload['claim']['character_label'] = '<script>alert(1)</script>'
        self.submit(request, payload)
        with self.db() as db:
            context = core.review(db, 1, request['id'], now=self.now)
        from django.template.loader import render_to_string
        page = render_to_string('alfador_tracker/binding_correction.html', {**context,
            'web_user': SimpleNamespace(username='Owner'), 'decision': None})
        self.assertIn('&lt;script&gt;', page)
        self.assertNotIn('<script>alert(1)</script>', page)
        self.assertNotIn(request['challenge'], page)
        self.assertIn('slot 7', page)
        client = Client(enforce_csrf_checks=True)
        with override_settings(CSRF_FAILURE_VIEW='django.views.csrf.csrf_failure'):
            result = client.post('/alfador-tracker/binding-corrections/'+request['id']+'/',
                {'decision': 'approve', 'confirm_correction': 'yes'}, secure=True)
        self.assertEqual(result.status_code, 403)
