"""Disposable enrollment acceptance. No production schema or credentials."""
from copy import deepcopy
import json
import re
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4
from urllib.parse import urlencode

from django.conf import settings
from django.http import HttpResponseForbidden
from django.test import SimpleTestCase
from jsonschema import Draft202012Validator
from sqlalchemy import select, text, update, event

from . import enrollment as core, enrollment_schema as e, enrollment_views as v, service, reads, schema as auth
from .protocol import ENROLLMENT_SCOPE, SCOPES, TrackerError, scopes
from .openapi_enrollment import document
from . import tests as fixture_module


class EnrollmentTests(SimpleTestCase):
    db = fixture_module.TrackerTests.db
    authorization = fixture_module.TrackerTests.authorization
    issue = fixture_module.TrackerTests.issue

    def setUp(self):
        fixture_module.TrackerTests.setUp(self)
        # SQLite otherwise releases a first SAVEPOINT outside a real BEGIN,
        # falsely committing it. Model MySQL's outer transaction explicitly.
        @event.listens_for(self.engine, 'begin')
        def transaction(connection):
            connection.exec_driver_sql('BEGIN')
        e.metadata.create_all(self.engine)
        with self.engine.begin() as db:
            db.execute(text('ALTER TABLE web_users ADD COLUMN email_verified INTEGER DEFAULT 1'))
            db.execute(text('ALTER TABLE sl_collection_sessions ADD COLUMN is_hardcore INTEGER DEFAULT 0'))
            db.execute(update(auth.clients).values(scopes=' '.join((*SCOPES, ENROLLMENT_SCOPE))))
        self.release = {'game': 'err', 'version': '2.3.8.1', 'sha256': 'a'*64}
        mocked = patch.object(core, 'release', side_effect=lambda game: {**self.release, 'game': game})
        mocked.start(); self.addCleanup(mocked.stop)
        with self.db() as db:
            self.public = reads.resource_id(db, 1, 'journey', 'err', 1)
            self.foreign = reads.resource_id(db, 2, 'journey', 'err', 2)
            self.token, _ = self.issue(db, scope=SCOPES[2]+' '+ENROLLMENT_SCOPE)
        self.principal = self.principal_for(self.token)
        self.data = {'journey_id': self.public, 'game': 'err', 'release': self.release,
            'save_identity': '1'*64, 'character_identity': '2'*32, 'save_slot': 0,
            'existing_lock_commitment': '3'*64, 'character_label': 'Synthetic character',
            'preserve_existing_locks': True}

    def principal_for(self, token):
        with self.db() as db:
            return service.authenticate(db, token['access_token'], ENROLLMENT_SCOPE, '1.0.23', '1', now=self.now)

    def begin(self, data=None, operation=None):
        with self.db() as db:
            return core.begin(db, self.principal, data or self.data, operation or str(uuid4()), now=self.now)

    def approve(self, request):
        with self.db() as db:
            return core.review(db, 1, request['id'], 'approve', now=self.now)

    def approved_data(self, request):
        with self.db() as db:
            result = core.get(db, self.principal, request['id'], now=self.now)
        return {'approval_permit': result['approval_permit'],
            'existing_lock_commitment': self.data['existing_lock_commitment'], 'preserved_existing_locks': True}

    def consume(self, request, data=None, operation=None):
        with self.db() as db:
            return core.consume(db, self.principal, request['id'], data or self.approved_data(request),
                operation or str(uuid4()), now=self.now)

    def native(self, function, method='get', data=None, request_id=None, token=None, **headers):
        request = getattr(self.factory, method)('/enrollment/',
            data=json.dumps(data) if data is not None else '', content_type='application/json',
            HTTP_AUTHORIZATION='Bearer '+(token or self.token['access_token']),
            HTTP_X_APP_VERSION='1.0.23', HTTP_X_QUESTLOG_PROTOCOL='1',
            HTTP_IDEMPOTENCY_KEY=str(uuid4()), **headers)
        with patch('app.alfador_tracker.views.session', self.db):
            return function(request, **({'request_id': request_id} if request_id else {}))

    def test_exact_round_trip_does_not_change_gameplay_legacy_keys_or_scope(self):
        with self.db() as db:
            before = dict(db.execute(text('SELECT * FROM sl_collection_sessions WHERE id=1')).mappings().one())
            old_key = db.execute(text('SELECT listener_api_key FROM web_users WHERE id=1')).scalar_one()
        request = self.begin()
        self.assertIsNone(request['approval_permit'])
        self.assertFalse(request['telemetry_authority'])
        self.approve(request)
        result = self.consume(request)
        self.assertEqual(result['state'], 'enrolled_no_tracking_authority')
        self.assertFalse(result['legacy_migration_verified'])
        self.assertTrue(result['existing_locks_must_be_preserved'])
        with self.db() as db:
            self.assertEqual(before, dict(db.execute(text('SELECT * FROM sl_collection_sessions WHERE id=1')).mappings().one()))
            self.assertEqual(old_key, db.execute(text('SELECT listener_api_key FROM web_users WHERE id=1')).scalar_one())
            self.assertEqual(db.execute(select(e.bindings)).mappings().one()['grant_id'], self.principal.grant)
        spec = document()['components']['schemas']
        Draft202012Validator(spec['EnrollmentRequest']).validate(self.data)
        Draft202012Validator(spec['EnrollmentRequestState']).validate(request)
        Draft202012Validator(spec['EnrollmentReceipt']).validate(result)

    def test_pending_denied_expired_and_tampered_permits_cannot_create_binding(self):
        request = self.begin()
        with self.assertRaises(TrackerError):
            self.consume(request, {**self.approved_data(request), 'approval_permit': '0'*64})
        self.approve(request)
        with self.assertRaises(TrackerError):
            self.consume(request, {**self.approved_data(request), 'approval_permit': '0'*64})
        with self.db() as db:
            db.execute(update(e.requests).values(expires_at=self.now))
        with self.assertRaises(TrackerError):
            self.consume(request, {'approval_permit': '0'*64, 'existing_lock_commitment': '3'*64, 'preserved_existing_locks': True})
        with self.db() as db:
            self.assertEqual(db.execute(select(e.bindings)).all(), [])

    def test_start_and_consume_idempotency_are_exact_not_blanket_replay(self):
        key = str(uuid4())
        request = self.begin(operation=key)
        self.assertEqual(request['id'], self.begin(operation=key)['id'])
        with self.assertRaises(TrackerError):
            self.begin({**self.data, 'character_label': 'Different'}, operation=key)
        self.approve(request)
        payload = self.approved_data(request)
        consume_key = str(uuid4())
        result = self.consume(request, payload, consume_key)
        self.assertEqual(result, self.consume(request, payload, consume_key))
        with self.assertRaises(TrackerError):
            self.consume(request, payload)
        with self.assertRaises(TrackerError):
            self.begin()

    def test_other_owner_and_other_installation_cannot_read_approve_or_consume(self):
        with self.assertRaises(TrackerError):
            self.begin({**self.data, 'journey_id': self.foreign})
        request = self.begin()
        self.approve(request)
        with self.db() as db:
            other, _ = self.issue(db, scope=SCOPES[2]+' '+ENROLLMENT_SCOPE)
            foreign, _ = self.issue(db, owner=2, scope=SCOPES[2]+' '+ENROLLMENT_SCOPE)
            for token in (other, foreign):
                principal = service.authenticate(db, token['access_token'], ENROLLMENT_SCOPE, '1.0.23', '1')
                with self.assertRaises(TrackerError):
                    core.get(db, principal, request['id'])
            with self.assertRaises(TrackerError):
                core.review(db, 2, request['id'], 'approve')

    def test_scopes_and_registration_never_upgrade_existing_grants(self):
        with self.db() as db:
            old, _ = self.issue(db, scope=SCOPES[2])
        self.assertEqual(self.native(v.begin, 'post', self.data, token=old['access_token']).status_code, 403)
        with self.assertRaises(TrackerError):
            scopes(ENROLLMENT_SCOPE)
        self.assertEqual(self.native(v.begin, 'post', self.data, token='legacy').status_code, 401)
        self.assertEqual(self.native(v.begin, 'post', self.data, HTTP_X_OWNER_USER='2').status_code, 400)

    def test_invalid_claims_owner_overrides_and_implicit_migration_rejected(self):
        for patch_data in ({'owner_id': 2}, {'save_path': 'not-accepted'}, {'legacy_migration': True},
            {'preserve_existing_locks': False}, {'save_slot': True}, {'save_slot': 10},
            {'save_identity': 'A'*64}, {'character_identity': 'wrong'}, {'character_label': 'bad\x00label'}):
            with self.subTest(fields=list(patch_data)), self.assertRaises(TrackerError):
                self.begin({**self.data, **patch_data})
        self.assertEqual(self.native(v.begin, 'get').status_code, 405)

    def test_release_change_end_and_lock_commitment_change_reject_without_mutation(self):
        request = self.begin()
        self.approve(request)
        payload = self.approved_data(request)
        with self.assertRaises(TrackerError):
            self.consume(request, {**payload, 'existing_lock_commitment': '9'*64})
        self.release['version'] = 'new-release'
        with self.assertRaises(TrackerError):
            self.consume(request, payload)
        self.release['version'] = '2.3.8.1'
        with self.db() as db:
            db.execute(text('UPDATE sl_collection_sessions SET ended_at=123 WHERE id=1'))
        with self.assertRaises(TrackerError):
            self.consume(request, payload)

    def test_revoked_device_cannot_consume_or_replay_success(self):
        request = self.begin(); self.approve(request)
        data = self.approved_data(request); operation = str(uuid4())
        self.consume(request, data, operation)
        with self.db() as db:
            service.revoke(db, {'client_id': 'alfador-tracker-windows', 'token': self.token['refresh_token']})
        with self.assertRaises(TrackerError):
            self.consume(request, data, operation)

    def test_browser_needs_owner_session_csrf_and_explicit_checkbox(self):
        request = self.begin()
        post = self.factory.post('/alfador-tracker/enrollments/'+request['id']+'/', urlencode({'decision': 'approve'}),
            content_type='application/x-www-form-urlencoded')
        from django.http import HttpResponseForbidden
        with patch('django.middleware.csrf._get_failure_view', return_value=lambda request, reason: HttpResponseForbidden()):
            self.assertEqual(v.review(post, request['id']).status_code, 403)
        post._dont_enforce_csrf_checks = True
        with patch.object(v, 'get_web_user', return_value=SimpleNamespace(id=1)), patch.object(v, 'session', self.db):
            self.assertEqual(v.review(post, request['id']).status_code, 400)
        post = self.factory.post('/alfador-tracker/enrollments/'+request['id']+'/',
            urlencode({'decision': 'approve', 'confirm_new_enrollment': 'yes'}),
            content_type='application/x-www-form-urlencoded')
        post._dont_enforce_csrf_checks = True
        with patch.object(v, 'get_web_user', return_value=SimpleNamespace(id=1)), patch.object(v, 'session', self.db), patch.object(v, 'render') as render:
            from django.http import HttpResponse
            render.return_value = HttpResponse('Reviewed')
            self.assertEqual(v.review(post, request['id']).status_code, 200)
        self.assertIsNotNone(self.approved_data(request)['approval_permit'])

    def _check_secure_browser_approval(self):
        enrollment = self.begin()
        path = '/alfador-tracker/enrollments/' + enrollment['id'] + '/'
        host = 'questlog.casual-heroes.com'
        with (patch.object(v, 'get_web_user', return_value=SimpleNamespace(id=1, username='Fixture owner')),
              patch.object(v, 'session', self.db)):
            page = v.review(self.factory.get(path, secure=True, HTTP_HOST=host), enrollment['id'])
            self.assertEqual(page.status_code, 200)
            self.assertEqual(page['Referrer-Policy'], 'same-origin')
            self.assertEqual(page['Cache-Control'], 'no-store')
            token = re.search(rb'name="csrfmiddlewaretoken" value="([A-Za-z0-9]+)"', page.content)
            self.assertIsNotNone(token)
            self.factory.cookies[settings.CSRF_COOKIE_NAME] = page.cookies[settings.CSRF_COOKIE_NAME].value
            data = {'decision': 'approve', 'confirm_new_enrollment': 'yes',
                    'csrfmiddlewaretoken': token[1].decode('ascii')}

            def submit(origin):
                post = self.factory.post(path, urlencode(data), secure=True, HTTP_HOST=host,
                    HTTP_ORIGIN=origin, content_type="application/x-www-form-urlencoded")
                return v.review(post, enrollment['id'])

            denied = lambda request, reason: HttpResponseForbidden(reason)
            with patch('django.middleware.csrf._get_failure_view', return_value=denied):
                # Keep rejecting the origin emitted under the old policy and foreign origins.
                self.assertEqual(submit('null').status_code, 403)
                self.assertEqual(submit('https://foreign.invalid').status_code, 403)
            approved = submit('https://' + host)
            self.assertEqual(approved.status_code, 200)
        self.assertIsNotNone(self.approved_data(enrollment)['approval_permit'])

    def test_err_browser_approval_uses_same_origin(self):
        self._check_secure_browser_approval()

    def test_vanilla_browser_approval_uses_same_origin(self):
        with self.db() as db:
            db.execute(text("UPDATE sl_collection_sessions SET game_mode='vanilla' WHERE id=1"))
            journey = reads.resource_id(db, self.principal.owner, 'journey', 'elden_ring', 1)
        self.data = {**self.data, 'journey_id': journey, 'game': 'elden_ring', 'release': core.release('elden_ring')}
        self._check_secure_browser_approval()

    def test_descriptor_disabled_when_schema_absent_and_no_fake_telemetry(self):
        with self.db() as db:
            descriptor = core.descriptor(db)
            self.assertTrue(descriptor['enabled'])
            self.assertFalse(descriptor['legacy_migration_enabled'])
            self.assertFalse(descriptor['telemetry_writes_enabled'])
        e.metadata.drop_all(self.engine)
        with self.db() as db:
            self.assertFalse(core.descriptor(db)['enabled'])

    def test_duplicate_save_slot_cannot_link_to_another_journey_with_changed_character(self):
        request = self.begin(); self.approve(request); self.consume(request)
        with self.db() as db:
            db.execute(text("UPDATE sl_collection_sessions SET user_id=1 WHERE id=2"))
            new = reads.resource_id(db, 1, 'journey', 'err', 2)
        with self.assertRaises(TrackerError):
            self.begin({**self.data, 'journey_id': new, 'character_identity': '4'*32})

    def test_er_has_separate_release_and_game_and_completed_deleted_hardcore_rejected(self):
        with self.db() as db:
            db.execute(text("UPDATE sl_collection_sessions SET game_mode='vanilla' WHERE id=1"))
            public = reads.resource_id(db, 1, 'journey', 'elden_ring', 1)
        with self.assertRaises(TrackerError):
            self.begin({**self.data, 'journey_id': public})
        request = self.begin({**self.data, 'journey_id': public, 'game': 'elden_ring',
            'release': {**self.release, 'game': 'elden_ring'}})
        self.approve(request)
        self.assertEqual(self.consume(request)['game'], 'elden_ring')
        for field, value in (('ended_at', 123), ('is_hardcore', 1), ('is_archived', 2)):
            with self.subTest(field=field), self.db() as db:
                db.execute(text(f'UPDATE sl_collection_sessions SET {field}=:value WHERE id=1'), {'value': value})
                with self.assertRaises(TrackerError):
                    core.get(db, self.principal, request['id'])
                db.execute(text(f'UPDATE sl_collection_sessions SET {field}=:value WHERE id=1'),
                    {'value': None if field=='ended_at' else 0})

    def test_denial_and_expiry_do_not_renew_and_poll_cannot_extend_approval(self):
        request = self.begin()
        with self.db() as db:
            core.review(db, 1, request['id'], 'deny', now=self.now)
            denied = core.get(db, self.principal, request['id'], now=self.now)
            self.assertEqual(denied['status'], 'denied')
            self.assertIsNone(denied['approval_permit'])
        request = self.begin()
        self.approve(request)
        with self.db() as db:
            first = core.get(db, self.principal, request['id'], now=self.now)
            later = core.get(db, self.principal, request['id'], now=self.now+1)
            expired = core.get(db, self.principal, request['id'], now=self.now+300)
        self.assertEqual(first['expires_at'], later['expires_at'])
        self.assertEqual(first['approval_permit'], later['approval_permit'])
        self.assertEqual(expired['status'], 'expired')
        self.assertIsNone(expired['approval_permit'])

    def test_final_native_revocation_rolls_back_new_binding(self):
        request = self.begin(); self.approve(request)
        payload = self.approved_data(request)
        original = core.consume
        def revoke_after_mutation(db, principal, *args, **kwargs):
            result = original(db, principal, *args, **kwargs)
            db.execute(update(auth.grants).where(auth.grants.c.id==principal.grant).values(
                revoked_at=self.now, revocation_reason='fixture-revoke'))
            return result
        with patch.object(core, 'consume', side_effect=revoke_after_mutation):
            response = self.native(v.consume, 'post', payload, request['id'])
        self.assertEqual(response.status_code, 401)
        with self.db() as db:
            self.assertEqual(db.execute(select(e.bindings)).all(), [])
            self.assertEqual(db.execute(select(e.requests.c.status).where(e.requests.c.id==request['id'])).scalar_one(), 'approved')

    def test_browser_template_escapes_device_and_character_labels(self):
        from django.template.loader import get_template
        html = get_template('alfador_tracker/enrollment.html').render({
            'request_id': self.public, 'web_user': SimpleNamespace(username='Fixture owner'),
            'device_name': '<script>device()</script>', 'journey_name': '<img src=x>',
            'game': 'err', 'release': self.release, 'claim': {'character_label': '<script>character()</script>', 'save_slot': 0}})
        self.assertNotIn('<script>device()', html)
        self.assertNotIn('<script>character()', html)
        self.assertIn('&lt;script&gt;character()', html)

    def test_new_scope_capacity_is_bounded_and_existing_read_grant_is_unchanged(self):
        from .protocol import ALLOWED_SCOPES, SCOPE_STORAGE_MAX
        self.assertEqual(SCOPE_STORAGE_MAX, 256)
        self.assertEqual(set(scopes(' '.join(ALLOWED_SCOPES)).split()), set(ALLOWED_SCOPES))
        with self.db() as db:
            old, _ = self.issue(db, scope=SCOPES[2])
            principal = service.authenticate(db, old['access_token'], SCOPES[2], '1.0.23', '1')
            self.assertNotIn(ENROLLMENT_SCOPE, principal.scopes)
        spec = document()
        token_wire = dict(self.token)
        for name in ('refresh_idle_expires_at','refresh_absolute_expires_at'):
            token_wire[name] = reads.timestamp(token_wire[name])
        Draft202012Validator({'$ref':'#/components/schemas/TokenResponse', 'components':spec['components']}).validate(token_wire)

    def test_operator_allow_deny_preserves_owner_policy_and_does_not_elevate_grants(self):
        from django.core.management import call_command
        from io import StringIO
        from app.management.commands import manage_tracker_enrollment as command
        with self.db() as db:
            db.execute(update(auth.clients).values(scopes=' '.join(SCOPES)))
            old, _ = self.issue(db, scope=SCOPES[2])
            before = dict(db.execute(select(auth.clients)).mappings().one())
        with patch.object(command, 'session', self.db):
            call_command('manage_tracker_enrollment', 'allow', confirm_log_redaction=True, stdout=StringIO())
        with self.db() as db:
            after = dict(db.execute(select(auth.clients)).mappings().one())
            self.assertEqual(after['allowed_owners'], before['allowed_owners'])
            self.assertEqual(after['enabled'], before['enabled'])
            principal = service.authenticate(db, old['access_token'], SCOPES[2], '1.0.23', '1')
            self.assertNotIn(ENROLLMENT_SCOPE, principal.scopes)
        with patch.object(command, 'session', self.db):
            call_command('manage_tracker_enrollment', 'deny', stdout=StringIO())
        with self.db() as db:
            self.assertNotIn(ENROLLMENT_SCOPE, service.policy(db)['scopes'].split())
