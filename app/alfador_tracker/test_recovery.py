"""Disposable recovery acceptance only. No production schema or activation."""
import json
import re
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlencode
from uuid import uuid4

from django.conf import settings
from django.http import HttpResponse, HttpResponseForbidden
from django.test import SimpleTestCase
from jsonschema import Draft202012Validator
from sqlalchemy import select, text, update

from . import recovery as core, recovery_schema as s, recovery_views as views
from . import enrollment_schema as e, gameplay, gameplay_schema as gs, schema as auth, service
from .protocol import RECOVERY_SCOPE, SCOPES, TrackerError
from .test_gameplay import GameplayTests
from .test_enrollment import EnrollmentTests


class RecoveryTests(SimpleTestCase):
    db = EnrollmentTests.db
    authorization = EnrollmentTests.authorization
    issue = EnrollmentTests.issue
    principal_for = EnrollmentTests.principal_for
    begin = EnrollmentTests.begin
    approve = EnrollmentTests.approve
    approved_data = EnrollmentTests.approved_data
    consume = EnrollmentTests.consume

    def setUp(self):
        GameplayTests.setUp(self)
        s.metadata.create_all(self.engine)
        self.old = self.principal
        with self.db() as db:
            permissions = db.execute(select(auth.clients.c.scopes)).scalar_one()+' '+RECOVERY_SCOPE
            db.execute(update(auth.clients).values(scopes=permissions))
            self.new_token, _ = self.issue(db, scope=SCOPES[2]+' '+RECOVERY_SCOPE)
            self.other_token, _ = self.issue(db, scope=SCOPES[2]+' '+RECOVERY_SCOPE)
            self.foreign_token, _ = self.issue(db, owner=2, scope=SCOPES[2]+' '+RECOVERY_SCOPE)
        self.new = self.auth(self.new_token)
        self.other = self.auth(self.other_token)
        self.foreign_principal = self.auth(self.foreign_token)
        self.recovery_data = {key: self.data[key] for key in (
            'journey_id', 'game', 'release', 'save_identity', 'character_identity',
            'save_slot', 'existing_lock_commitment', 'preserve_existing_locks')}
        self.recovery_data.update(binding_id=self.binding['id'], binding_revision=self.binding['revision'])

    def auth(self, token):
        with self.db() as db:
            return service.authenticate(db, token['access_token'], RECOVERY_SCOPE, '1.0.23', '1', now=self.now)

    def rbegin(self, data=None, key=None, principal=None, now=None):
        with self.db() as db:
            return core.begin(db, principal or self.new, self.recovery_data if data is None else data,
                              key or str(uuid4()), now=self.now if now is None else now)

    def rget(self, request, principal=None, now=None):
        with self.db() as db:
            return core.get(db, principal or self.new, request['id'], now=self.now if now is None else now)

    def rreview(self, request, decision='approve', owner=1, now=None):
        with self.db() as db:
            return core.review(db, owner, request['id'], decision, now=self.now if now is None else now)

    def permit_data(self, request):
        return {'approval_permit': self.rget(request)['approval_permit'],
                'existing_lock_commitment': self.data['existing_lock_commitment'],
                'preserved_existing_locks': True}

    def rconsume(self, request, data=None, key=None, principal=None, now=None):
        payload = self.permit_data(request) if data is None else data
        with self.db() as db:
            return core.consume(db, principal or self.new, request['id'], payload,
                                key or str(uuid4()), now=self.now if now is None else now)

    def binding_row(self):
        with self.db() as db:
            return dict(db.execute(select(e.bindings)).mappings().one())

    def test_exact_transfer_preserves_every_field_except_grant_and_revision(self):
        before = self.binding_row()
        with self.db() as db:
            history = [dict(row) for row in db.execute(select(e.requests)).mappings()]
            journey = dict(db.execute(text('SELECT * FROM sl_collection_sessions WHERE id=1')).mappings().one())
        request = self.rbegin()
        self.assertIsNone(request['approval_permit'])
        self.rreview(request)
        result = self.rconsume(request)
        after = self.binding_row()
        self.assertEqual(after['grant_id'], self.new.grant)
        self.assertNotEqual(before['revision'], after['revision'])
        for key in before:
            if key not in ('grant_id', 'revision'):
                self.assertEqual(before[key], after[key], key)
        with self.db() as db:
            self.assertEqual(history, [dict(row) for row in db.execute(select(e.requests)).mappings()])
            self.assertEqual(journey, dict(db.execute(text('SELECT * FROM sl_collection_sessions WHERE id=1')).mappings().one()))
            self.assertEqual(db.execute(select(gs.state)).all(), [])
        self.assertFalse(result['tracking_activated'])
        self.assertFalse(result['legacy_migration_verified'])

    def test_old_revoked_grant_is_not_needed_but_fresh_recovery_scope_is(self):
        with self.db() as db:
            db.execute(update(auth.grants).where(auth.grants.c.id == self.old.grant).values(revoked_at=self.now))
        request = self.rbegin(); self.rreview(request)
        self.rconsume(request)
        with self.db() as db:
            core.info(db, self.new, self.public, now=self.now)
        self.assertNotIn('tracker:enroll:write', self.new.scopes)

    def test_old_active_grant_cannot_mutate_gameplay_after_transfer(self):
        # Real gameplay control with a still-valid old credential, not a mock.
        self.principal = self.old
        frame = GameplayTests.read(self)
        payload = {key: frame[key] for key in ('game', 'release', 'binding_id', 'binding_revision')}
        payload.update(expected_revision=frame['progress_revision'], action='start')
        request = self.rbegin(); self.rreview(request); self.rconsume(request)
        with self.assertRaises(TrackerError) as rejected:
            with self.db() as db:
                service.authenticate(db, self.token['access_token'], 'tracker:timing', '1.0.23', '1', now=self.now)
                gameplay.control(db, self.old, self.public, payload, str(uuid4()), now=self.ms)
        self.assertEqual(rejected.exception.code, 'enrollment_required_for_this_device')
        for kind in ('heartbeat', 'events'):
            with self.subTest(kind=kind), self.assertRaises(TrackerError) as rejected:
                with self.db() as db:
                    if kind == 'heartbeat':
                        gameplay.heartbeat(db, self.old, self.public, {}, now=self.ms)
                    else:
                        gameplay.ingest(db, self.old, self.public, {}, str(uuid4()), now=self.ms)
            self.assertEqual(rejected.exception.code, 'enrollment_required_for_this_device')

    def test_active_lease_accrued_then_disarmed_and_epoch_reset(self):
        # Exercise real advance/_persist, preserving accumulated clocks/history.
        self.principal = self.old
        for name in ('read', 'context', 'action', 'pulse'):
            setattr(self, name, getattr(GameplayTests, name).__get__(self))
        self.action('start'); self.pulse()
        with self.db() as db:
            before = dict(db.execute(select(gs.state)).mappings().one())
        request = self.rbegin(); self.rreview(request)
        self.rconsume(request, now=self.now+3)
        with self.db() as db:
            after = dict(db.execute(select(gs.state)).mappings().one())
            self.assertEqual(after['lifetime_ms'], before['lifetime_ms']+3000)
            self.assertEqual(after['session_ms'], before['session_ms']+3000)
            self.assertEqual(after['mode'], 'disarmed')
            self.assertFalse(after['game_running'])
            self.assertNotEqual(after['epoch'], before['epoch'])
            self.assertEqual(after['version'], before['version']+1)
            self.assertIsNone(after['pulse_reply'])
            self.assertEqual(after['pulse_sequence'], 0)

    def test_cross_owner_unknown_ids_and_cross_device_requests(self):
        request = self.rbegin(); self.rreview(request)
        for principal in (self.other, self.foreign_principal):
            with self.subTest(grant=principal.grant):
                with self.assertRaises(TrackerError) as rejected:
                    self.rget(request, principal)
                self.assertEqual(rejected.exception.status, 404)
                with self.assertRaises(TrackerError) as rejected:
                    self.rconsume(request, self.permit_data(request), principal=principal)
                self.assertEqual(rejected.exception.status, 404)
        with self.assertRaises(TrackerError) as rejected:
            self.rbegin(principal=self.foreign_principal)
        self.assertEqual(rejected.exception.status, 404)
        for field in ('journey_id', 'binding_id'):
            with self.assertRaises(TrackerError) as rejected:
                self.rbegin({**self.recovery_data, field: 'z'*32})
            self.assertEqual(rejected.exception.status, 404)
        with self.assertRaises(TrackerError):
            self.rreview(request, owner=2)

    def test_all_immutable_claims_and_release_revision_require_exact_match(self):
        changes = {'save_identity': '4'*64, 'character_identity': '4'*32, 'save_slot': 1,
                   'existing_lock_commitment': '4'*64, 'binding_revision': '4'*64,
                   'preserve_existing_locks': False, 'game': 'elden_ring',
                   'release': {**self.release, 'version': 'other'}}
        for field, value in changes.items():
            with self.subTest(field=field), self.assertRaises(TrackerError):
                self.rbegin({**self.recovery_data, field: value})
        for data in ({**self.recovery_data, 'save_slot': True},
                     {**self.recovery_data, 'character_label': 'name is not identity'},
                     {**self.recovery_data, 'owner_id': 1},
                     {**self.recovery_data, 'save_identity': 'A'*64}):
            with self.assertRaises(TrackerError):
                self.rbegin(data)

    def test_denied_pending_expired_and_tampered_permits(self):
        request = self.rbegin()
        fake = {'approval_permit': '0'*64, 'existing_lock_commitment': '3'*64, 'preserved_existing_locks': True}
        with self.assertRaises(TrackerError): self.rconsume(request, fake)
        self.rreview(request, 'deny')
        with self.assertRaises(TrackerError): self.rconsume(request, fake)
        request = self.rbegin()
        with self.assertRaises(TrackerError): self.rreview(request, now=self.now+300)
        request = self.rbegin(); self.rreview(request)
        with self.assertRaises(TrackerError): self.rconsume(request, fake)
        payload = self.permit_data(request)
        with self.assertRaises(TrackerError): self.rconsume(request, payload, now=self.now+300)
        self.assertEqual(self.rget(request, now=self.now+300)['status'], 'expired')

    def test_approval_window_and_absolute_expiry(self):
        request = self.rbegin()
        self.rreview(request, now=self.now+299)
        with self.db() as db:
            row = db.execute(select(s.requests)).mappings().one()
            self.assertEqual(row['expires_at'], self.now+599)
            self.assertLessEqual(row['expires_at'], row['created_at']+600)

    def test_exact_idempotency_and_one_use_with_revoked_replay_rejected(self):
        key = str(uuid4()); request = self.rbegin(key=key)
        self.assertEqual(request, self.rbegin(key=key))
        with self.assertRaises(TrackerError):
            self.rbegin({**self.recovery_data, 'save_slot': 1}, key=key)
        self.rreview(request)
        self.assertIsNone(self.rbegin(key=key)['approval_permit'])
        payload = self.permit_data(request); consume_key = str(uuid4())
        receipt = self.rconsume(request, payload, consume_key)
        self.assertEqual(receipt, self.rconsume(request, payload, consume_key))
        self.assertEqual(self.rbegin(key=key)['status'], 'consumed')
        with self.assertRaises(TrackerError): self.rconsume(request, payload)
        with self.assertRaises(TrackerError):
            self.rconsume(request, {**payload, 'existing_lock_commitment': '4'*64}, consume_key)
        with self.db() as db:
            db.execute(update(auth.grants).where(auth.grants.c.id == self.new.grant).values(revoked_at=self.now))
        with self.assertRaises(TrackerError): self.rconsume(request, payload, consume_key)
        with self.assertRaises(TrackerError): self.rbegin(key=key)

    def test_competing_recovery_and_changed_parent_release_fail_closed(self):
        first = self.rbegin(); self.rreview(first)
        second = self.rbegin(principal=self.other)
        self.rreview(second)
        with self.db() as db:
            other_payload = core.get(db, self.other, second['id'], now=self.now)
        self.rconsume(first)
        with self.assertRaises(TrackerError):
            self.rconsume(second, {'approval_permit': other_payload['approval_permit'],
                'existing_lock_commitment': '3'*64, 'preserved_existing_locks': True}, principal=self.other)

    def test_release_and_parent_change_after_approval(self):
        request = self.rbegin(); self.rreview(request); payload = self.permit_data(request)
        self.release['version'] = 'changed'
        with self.assertRaises(TrackerError): self.rconsume(request, payload)
        self.release['version'] = '2.3.8.1'
        with self.db() as db:
            db.execute(text('UPDATE sl_collection_sessions SET ended_at=123 WHERE id=1'))
        with self.assertRaises(TrackerError): self.rconsume(request, payload)

    def test_missing_registration_policy_schema_and_wrong_scopes(self):
        with self.db() as db:
            self.assertTrue(core.descriptor(db)['enabled'])
            with self.assertRaises(TrackerError): core.info(db, self.old, self.public, now=self.now)
        with self.db() as db:
            db.execute(update(gs.policy).values(enabled=False))
        with self.assertRaises(TrackerError): self.rbegin()
        with self.db() as db:
            self.assertFalse(core.descriptor(db)['enabled'])
            db.execute(update(gs.policy).values(enabled=True))
            db.execute(update(auth.clients).values(scopes=' '.join(SCOPES)))
        with self.assertRaises(TrackerError): self.rbegin()
        s.metadata.drop_all(self.engine)
        with self.db() as db:
            self.assertFalse(core.descriptor(db)['enabled'])

    def test_final_authorization_failure_rolls_back_transfer(self):
        request = self.rbegin(); self.rreview(request); payload = self.permit_data(request)
        before = self.binding_row()
        real = core._grant; count = 0
        def final_failure(*args, **kwargs):
            nonlocal count
            count += 1
            if count == 2:
                raise TrackerError('invalid_token', status=401)
            return real(*args, **kwargs)
        with patch.object(core, '_grant', side_effect=final_failure):
            with self.assertRaises(TrackerError): self.rconsume(request, payload)
        self.assertEqual(before, self.binding_row())
        self.assertEqual(self.rget(request)['status'], 'approved')

    def test_info_is_minimal_and_all_results_match_exact_schema(self):
        with self.db() as db:
            info = core.info(db, self.new, self.public, now=self.now)
        self.assertNotIn('claim', info)
        self.assertNotIn('grant_id', info)
        request = self.rbegin(); self.rreview(request)
        state = self.rget(request); payload = self.permit_data(request)
        result = self.rconsume(request, payload)
        spec = views.document()['components']['schemas']
        for name, value in [('RecoveryInfo', info), ('RecoveryRequest', self.recovery_data),
                            ('RecoveryRequestState', request), ('RecoveryRequestState', state),
                            ('RecoveryConsume', payload), ('RecoveryReceipt', result)]:
            Draft202012Validator(spec[name]).validate(value)
        self.assertEqual(len(views.document()['paths']), 5)
        self.assertTrue(all('delete' not in value for value in views.document()['paths'].values()))

    def test_browser_csrf_owner_and_explicit_confirmation(self):
        request = self.rbegin()
        def post(data):
            return self.factory.post('/alfador-tracker/recovery/'+request['id']+'/',
                urlencode(data), content_type='application/x-www-form-urlencoded')
        with patch('django.middleware.csrf._get_failure_view', return_value=lambda request, reason: HttpResponseForbidden()):
            self.assertEqual(views.review(post({'decision': 'approve'}), request['id']).status_code, 403)
        for owner, data, expected in [(1, {'decision': 'approve'}, 400),
                (2, {'decision': 'approve', 'confirm_recovery': 'yes'}, 404),
                (1, {'decision': 'approve', 'confirm_recovery': 'yes'}, 200)]:
            native = post(data); native._dont_enforce_csrf_checks = True
            with patch.object(views, 'get_web_user', return_value=SimpleNamespace(id=owner)), \
                    patch.object(views, 'session', self.db), patch.object(views, 'render', return_value=HttpResponse('review')):
                result = views.review(native, request['id'])
            self.assertEqual(result.status_code, expected)
            self.assertEqual(result['Cache-Control'], 'no-store')

    def test_err_browser_recovery_uses_same_origin(self):
        enrollment = self.rbegin()
        path = '/alfador-tracker/recovery/' + enrollment['id'] + '/'
        host = 'questlog.casual-heroes.com'
        before = self.binding_row()
        with (patch.object(views, 'get_web_user', return_value=SimpleNamespace(id=1, username='Fixture owner')),
              patch.object(views, 'session', self.db)):
            page = views.review(self.factory.get(path, secure=True, HTTP_HOST=host), enrollment['id'])
            self.assertEqual(page.status_code, 200)
            self.assertEqual(page['Referrer-Policy'], 'same-origin')
            self.assertEqual(page['Cache-Control'], 'no-store')
            token = re.search(rb'name="csrfmiddlewaretoken" value="([A-Za-z0-9]+)"', page.content)
            self.assertIsNotNone(token)
            self.factory.cookies[settings.CSRF_COOKIE_NAME] = page.cookies[settings.CSRF_COOKIE_NAME].value
            data = urlencode({'decision': 'approve', 'confirm_recovery': 'yes',
                              'csrfmiddlewaretoken': token[1].decode('ascii')})

            def submit(origin):
                post = self.factory.post(path, data, secure=True, HTTP_HOST=host,
                                         HTTP_ORIGIN=origin, content_type='application/x-www-form-urlencoded')
                return views.review(post, enrollment['id'])

            def forbidden(_request, reason):
                return HttpResponseForbidden(reason)

            with patch('django.middleware.csrf._get_failure_view', return_value=forbidden):
                self.assertEqual(submit('null').status_code, 403)
                self.assertEqual(submit('https://foreign.invalid').status_code, 403)
            self.assertEqual(self.rget(enrollment)['status'], 'pending')
            self.assertEqual(submit('https://' + host).status_code, 200)

        self.assertEqual(self.binding_row(), before)
        self.assertEqual(self.rget(enrollment)['status'], 'approved')

    def test_native_wrapper_private_json_and_final_auth_rollback(self):
        request = self.rbegin(); self.rreview(request); payload = self.permit_data(request)
        native = self.factory.post('/api/v1/alfador-tracker/gameplay/recovery/'+request['id']+'/consume/',
            json.dumps(payload), content_type='application/json',
            HTTP_AUTHORIZATION='Bearer '+self.new_token['access_token'], HTTP_X_APP_VERSION='1.0.23',
            HTTP_X_QUESTLOG_PROTOCOL='1', HTTP_IDEMPOTENCY_KEY=str(uuid4()))
        before = self.binding_row(); original = service.authenticate
        def final_failure(*args, **kwargs):
            if kwargs.get('final'):
                raise TrackerError('invalid_token', status=401)
            return original(*args, **kwargs)
        with patch('app.alfador_tracker.views.session', self.db), patch.object(service, 'authenticate', side_effect=final_failure):
            result = views.consume(native, request['id'])
        self.assertEqual(result.status_code, 401)
        self.assertEqual(result['Cache-Control'], 'no-store')
        self.assertEqual(before, self.binding_row())

    def test_browser_csrf_rejection_is_also_uncached(self):
        request = self.rbegin()
        native = self.factory.post('/alfador-tracker/recovery/'+request['id']+'/',
            'decision=approve&confirm_recovery=yes', content_type='application/x-www-form-urlencoded')
        with patch('django.middleware.csrf._get_failure_view', return_value=lambda request, reason: HttpResponseForbidden()):
            result = views.review(native, request['id'])
        self.assertEqual(result.status_code, 403)
        self.assertEqual(result['Cache-Control'], 'no-store')

    def test_grant_expiry_and_missing_independent_read_scope_rejected(self):
        with self.db() as db:
            db.execute(update(auth.grants).where(auth.grants.c.id == self.new.grant).values(
                absolute_expires_at=self.now))
        with self.assertRaises(TrackerError): self.rbegin()
        with self.db() as db:
            db.execute(update(auth.grants).where(auth.grants.c.id == self.new.grant).values(
                absolute_expires_at=self.now+600, scopes=RECOVERY_SCOPE))
        with self.assertRaises(TrackerError): self.rbegin()

    def test_same_grant_rebind_and_enrollment_permit_cannot_be_used(self):
        with self.assertRaises(TrackerError):
            self.rbegin(principal=self.new, key='not-a-uuid')
        request = self.rbegin(); self.rreview(request)
        with self.db() as db:
            from . import enrollment
            original = db.execute(select(e.requests)).mappings().one()
            fake = enrollment._permit(original)
        with self.assertRaises(TrackerError):
            self.rconsume(request, {**self.permit_data(request), 'approval_permit': fake})
        self.rconsume(request)
        with self.assertRaises(TrackerError) as rejected:
            self.rbegin({**self.recovery_data, 'binding_revision': self.binding_row()['revision']})
        self.assertEqual(rejected.exception.code, 'already_bound_to_this_grant')

    def test_claim_mismatch_does_not_persist_recovery_request(self):
        with self.assertRaises(TrackerError):
            self.rbegin({**self.recovery_data, 'existing_lock_commitment': '4'*64})
        with self.db() as db:
            self.assertEqual(db.execute(select(s.requests)).all(), [])

    def test_lease_disarm_rolls_back_when_persist_fails(self):
        self.principal = self.old
        for name in ('read', 'context', 'action', 'pulse'):
            setattr(self, name, getattr(GameplayTests, name).__get__(self))
        self.action('start'); self.pulse()
        request = self.rbegin(); self.rreview(request); payload = self.permit_data(request)
        before = self.binding_row()
        with self.db() as db:
            original_state = dict(db.execute(select(gs.state)).mappings().one())
        original = gameplay._persist
        def failure(*args):
            original(*args)
            raise TrackerError('synthetic_persist_failure', status=503)
        with patch.object(gameplay, '_persist', side_effect=failure):
            with self.assertRaises(TrackerError): self.rconsume(request, payload, now=self.now+3)
        self.assertEqual(before, self.binding_row())
        with self.db() as db:
            self.assertEqual(original_state, dict(db.execute(select(gs.state)).mappings().one()))
        self.assertEqual(self.rget(request)['status'], 'approved')

    def test_recovery_refuses_changed_claims_even_with_unchanged_revision(self):
        request = self.rbegin(); self.rreview(request); payload = self.permit_data(request)
        with self.db() as db:
            original = json.loads(self.binding_row()['claim_json'])
            original['character_identity'] = '9'*32
            db.execute(update(e.bindings).values(claim_json=json.dumps(original)))
        with self.assertRaises(TrackerError):
            self.rconsume(request, payload)

    def test_browser_labels_are_escaped_and_no_permit_in_html(self):
        request = self.rbegin()
        context = self.rreview(request, None)
        context.update(old_device_name='<script>old()</script>', new_device_name='<img src=x onerror=x()>',
                       journey_name='<script>journey()</script>', web_user=SimpleNamespace(username='Synthetic'))
        # Render only the owned template body, avoiding unrelated base-page DB context.
        from django.template import Context, Template
        from pathlib import Path
        source = Path('app/questlog_web/templates/alfador_tracker/recovery.html').read_text()
        source = source.split('{% block web_content %}', 1)[1].split('{% endblock %}', 1)[0]
        result = Template(source).render(Context(context))
        self.assertNotIn('<script>', result)
        self.assertIn('&lt;script&gt;', result)
        self.assertNotIn('approval_permit', result)
