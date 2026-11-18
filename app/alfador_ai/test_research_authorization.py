"""Synthetic v3 authority tests; no installation, compatibility or live AI claims."""
from urllib.parse import parse_qs, urlsplit, urlencode
from unittest.mock import patch
from types import SimpleNamespace
import json

from django.http import HttpResponse
from django.test import SimpleTestCase, override_settings
from jsonschema import Draft202012Validator
from sqlalchemy import select, update

from . import tests as fixture
from . import service, schema as s, research_schema as rs, research_policy, views, activity
from .protocol import CONSENT, CONSENT_V2, CONSENT_V3, SCOPES_V3, RESEARCH_SCOPE, CLIENT, AUDIENCE, Denied


class ResearchAuthorizationTests(SimpleTestCase):
    db = fixture.AIContractTests.db
    request_data = fixture.AIContractTests.request_data
    pending = fixture.AIContractTests.pending
    approved = fixture.AIContractTests.approved
    issued = fixture.AIContractTests.issued
    inspect = fixture.AIContractTests.inspect

    def setUp(self):
        fixture.AIContractTests.setUp(self)
        rs.metadata.create_all(self.engine)
        with self.db() as db:
            db.execute(rs.policy.insert().values(id='research', enabled=True, owner_ids='[1]',
                core_release='synthetic-v3-core', desktop_version='synthetic-v3-desktop',
                broker_verified=True, transport_verified=True, updated_at=self.now))
        # Emulate a future compatible installed broker only inside these tests.
        patcher = patch.object(research_policy, 'BROKER_IMPLEMENTED', True)
        patcher.start(); self.addCleanup(patcher.stop)
        patcher = patch.object(research_policy, 'RESEARCH_ROLLOUT_APPROVED', True)
        patcher.start(); self.addCleanup(patcher.stop)
        patcher = patch.object(research_policy, 'PRIVATE_SELECTION_AGREED', True)
        patcher.start(); self.addCleanup(patcher.stop)

    def v3_pending(self, scope=None):
        data = self.request_data(scope or 'ai:conversation ai:research')
        data['consent_version'] = CONSENT_V3
        with self.db() as db:
            result = service.begin(db, data, self.now)
        return data, parse_qs(urlsplit(result['authorization_url']).query)['transaction'][0]

    def v3_exchange(self, *, research=True, observation=False, activity_read=False, owner=1, scope=None):
        data, identity = self.v3_pending(scope)
        with self.db() as db:
            uri, query = service.consent(db, identity, owner, 'synthetic-browser', 'approve', observation,
                self.now, activity=activity_read, research=research, consent_version=CONSENT_V3)
        return {'grant_type': 'authorization_code', 'client_id': CLIENT, 'code': query['code'],
            'state': query['state'], 'redirect_uri': uri, 'device_id': data['device_id'], 'code_verifier': self.verifier}

    def v3_issued(self, **kwargs):
        data = self.v3_exchange(**kwargs)
        with self.db() as db:
            result = service.exchange(db, data, self.now)
        return result

    def validate(self, name, value):
        from .wire import document
        document = document()
        validator = Draft202012Validator({**document, '$ref': '#/components/schemas/'+name})
        errors = list(validator.iter_errors(value))
        self.assertEqual(errors, [], [e.message for e in errors])

    def test_explicit_research_consent_exact_token_and_introspection(self):
        token = self.v3_issued()
        self.validate('TokenResponseV3', token)
        receipt = self.inspect(token['access_token'])
        self.validate('IntrospectionActiveV3', receipt)
        self.assertEqual(receipt['schema'], 'questlog.alfador-ai.introspection.v3')
        self.assertTrue(receipt['capabilities']['game_research'])
        self.assertFalse(receipt['capabilities']['private_context'])
        self.assertFalse(receipt['capabilities']['local_observations'])
        self.assertEqual(receipt['resources'], [])

    def test_declining_research_keeps_v3_conversation(self):
        token = self.v3_issued(research=False)
        self.assertEqual(token['scope'], 'ai:conversation')
        result = self.inspect(token['access_token'])
        self.assertTrue(result['active'])
        self.assertFalse(result['capabilities']['game_research'])
        self.validate('IntrospectionActiveV3', result)

    def test_research_kill_switch_preserves_declined_v3_and_original_v1(self):
        declined = self.v3_issued(research=False)
        old, _ = self.issued()
        with self.db() as db:
            db.execute(update(rs.policy).values(enabled=False))
        for token in (declined, old):
            self.assertTrue(self.inspect(token['access_token'])['active'])
            with self.db() as db:
                refreshed = service.refresh(db, {'grant_type': 'refresh_token', 'client_id': CLIENT,
                    'refresh_token': token['refresh_token'], 'device_id': 'synthetic-device-1'}, self.now+1)
            self.assertEqual(refreshed['scope'], token['scope'])
            self.assertNotIn(RESEARCH_SCOPE, refreshed['scope'])

    def test_delegated_authorization_derives_owner_rejects_overrides_and_wrong_grants(self):
        token = self.v3_issued()
        data = {'token': token['access_token'], 'device_id': 'synthetic-device-1', 'audience': AUDIENCE}
        with self.db() as db:
            owner, receipt = research_policy.authorize(db, data, self.now)
        self.assertEqual(owner, 1)
        self.assertFalse(receipt['capabilities']['private_context'])
        for payload in ({**data, 'owner_id': '2'}, {**data, 'device_id': 'other-device'},
                {**data, 'audience': 'alfador.tracker'}, {**data, 'token': 'synthetic-invalid-token'}):
            with self.db() as db, self.assertRaises(Denied):
                research_policy.authorize(db, payload, self.now)
        old, _ = self.issued(); declined = self.v3_issued(research=False)
        for credentials in (old, declined):
            with self.db() as db, self.assertRaises(Denied):
                research_policy.authorize(db, {**data, 'token': credentials['access_token']}, self.now)

    def test_scope_refresh_preserves_actual_declined_permissions(self):
        for selected in (False, True):
            token = self.v3_issued(research=selected)
            with self.db() as db:
                refreshed = service.refresh(db, {'grant_type': 'refresh_token', 'client_id': CLIENT,
                    'refresh_token': token['refresh_token'], 'device_id': 'synthetic-device-1'}, self.now+1)
            self.assertEqual(refreshed['scope'], token['scope'])
            self.assertEqual(refreshed['consent_version'], CONSENT_V3)
            self.validate('TokenResponseV3', refreshed)

    def test_v1_token_receipt_and_refresh_unchanged(self):
        token, _ = self.issued()
        self.assertNotIn('consent_version', token)
        receipt = self.inspect(token['access_token'])
        self.assertNotIn('capabilities', receipt)
        self.validate('TokenResponse', token)
        self.validate('IntrospectionActive', receipt)
        with self.db() as db:
            db.execute(update(rs.policy).values(enabled=False))
            refreshed = service.refresh(db, {'grant_type': 'refresh_token', 'client_id': CLIENT,
                'refresh_token': token['refresh_token'], 'device_id': 'synthetic-device-1'}, self.now+1)
        self.assertNotIn('consent_version', refreshed)
        self.assertNotIn(RESEARCH_SCOPE, refreshed['scope'])

    def test_production_code_cannot_enable_unimplemented_broker(self):
        with patch.object(research_policy, 'BROKER_IMPLEMENTED', False):
            with self.db() as db:
                self.assertFalse(research_policy.enabled(db, 1))
            with self.assertRaises(Denied):
                self.v3_pending()

    def test_missing_policy_or_compatibility_fails_closed(self):
        for field, value in (('enabled', False), ('broker_verified', False), ('transport_verified', False),
                ('core_release', ''), ('desktop_version', ''), ('owner_ids', '[]'), ('owner_ids', '[true]')):
            with self.subTest(field=field):
                with self.db() as db:
                    saved = db.execute(select(rs.policy.c[field])).scalar_one()
                    db.execute(update(rs.policy).values(**{field: value}))
                    self.assertFalse(research_policy.enabled(db, 1))
                    db.execute(update(rs.policy).values(**{field: saved}))

    def test_owner_policy_and_scope_approval_cannot_be_forged(self):
        with self.assertRaises(Denied):
            self.v3_exchange(owner=2)
        with self.assertRaises(Denied):
            self.v3_exchange(scope='ai:conversation', research=True)
        data, identity = self.pending()
        with self.db() as db, self.assertRaises(Denied):
            service.consent(db, identity, 1, 'synthetic-browser', 'approve', now=self.now,
                research=True, consent_version=CONSENT_V3)

    def test_v1_v2_cannot_request_research(self):
        for version in (CONSENT, CONSENT_V2):
            data = self.request_data('ai:conversation ai:research'); data['consent_version'] = version
            with self.db() as db, self.assertRaises(Denied):
                service.begin(db, data, self.now)

    def test_revoke_device_and_expiry_checks(self):
        token = self.v3_issued()
        self.assertFalse(self.inspect(token['access_token'], device='other-device')['active'])
        self.assertFalse(self.inspect(token['access_token'], now=self.now+600)['active'])
        with self.db() as db:
            service.revoke(db, {'client_id': CLIENT, 'token': token['refresh_token'],
                'token_type_hint': 'refresh_token', 'device_id': 'synthetic-device-1'}, self.now)
        self.assertFalse(self.inspect(token['access_token'])['active'])

    def test_research_kill_keeps_existing_v1_grant_active(self):
        v3 = self.v3_issued(); v1, _ = self.issued()
        with self.db() as db:
            db.execute(update(rs.policy).values(enabled=False))
        self.assertFalse(self.inspect(v3['access_token'])['active'])
        self.assertTrue(self.inspect(v1['access_token'])['active'])

    def test_all_permissions_fit_existing_storage_and_are_independent(self):
        with patch.object(service, 'activity_enabled', return_value=True):
            token = self.v3_issued(scope=' '.join(SCOPES_V3), observation=True, activity_read=True)
            self.assertLessEqual(len(token['scope']), 64)
            result = self.inspect(token['access_token'])
            self.validate('IntrospectionActiveV3', result)
            with self.db() as db:
                owner, activity_receipt = activity.authorize(db,
                    {'token': token['access_token'], 'device_id': 'synthetic-device-1', 'audience': AUDIENCE}, self.now)
            self.assertEqual(owner, 1)
            self.assertTrue(activity_receipt['capabilities']['steam_activity_read'])
        token = self.v3_issued()
        with patch.object(service, 'activity_enabled', return_value=True), self.db() as db, self.assertRaises(Denied):
            activity.authorize(db, {'token': token['access_token'], 'device_id': 'synthetic-device-1', 'audience': AUDIENCE}, self.now)

    def test_consent_cancel_is_not_a_grant(self):
        _, identity = self.v3_pending()
        with self.db() as db:
            _, result = service.consent(db, identity, 1, 'synthetic-browser', 'deny', now=self.now,
                consent_version=CONSENT_V3)
            self.assertEqual(result['error'], 'access_denied')
            self.assertEqual(db.execute(select(s.grants)).all(), [])

    def test_neutral_research_checkbox_off_by_default(self):
        from django.template.loader import render_to_string
        page = render_to_string('alfador_ai/consent.html', {'web_user': SimpleNamespace(username='Synthetic'),
            'transaction': 'synthetic-transaction', 'consent_version': CONSENT_V3, 'research_requested': True})
        self.assertIn('name="research" value="yes"', page)
        self.assertNotIn('name="research" value="yes" checked', page)
        self.assertIn('separate review', page)

    def test_public_discovery_is_disabled_without_implemented_broker(self):
        with patch.object(views, 'session', self.db), patch.object(research_policy, 'BROKER_IMPLEMENTED', False):
            response = views.research_manifest(self.factory.get('/api/v1/alfador-ai/research-authorization-manifest/'))
        self.assertEqual(response.status_code, 200)
        result = json.loads(response.content)
        self.assertFalse(result['enabled'])
        self.assertTrue(result['broker_implemented'])
        self.assertEqual(len(result['broker_endpoints']), 4)
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_schema_rejects_capability_scope_mismatch(self):
        from .wire import document
        token = self.v3_issued(research=False)
        receipt = self.inspect(token['access_token'])
        receipt['capabilities']['game_research'] = True
        spec = document()
        validator = Draft202012Validator({**spec, '$ref': '#/components/schemas/IntrospectionActiveV3'})
        self.assertTrue(list(validator.iter_errors(receipt)))

    def test_browser_requires_csrf_and_does_not_accept_unrequested_research(self):
        _, identity = self.v3_pending(scope='ai:conversation')
        data = {'transaction': identity, 'decision': 'approve', 'consent_version': CONSENT_V3, 'research': 'yes'}
        native = self.factory.post('/alfador-ai/authorize/', urlencode(data),
            content_type='application/x-www-form-urlencoded')
        native.session = {'alfador_ai_browser': 'synthetic-browser'}
        with patch('django.middleware.csrf._get_failure_view', return_value=lambda request, reason: HttpResponse(status=403)):
            self.assertEqual(views.authorize(native).status_code, 403)
        native._dont_enforce_csrf_checks = True
        with patch.object(views, 'session', self.db), patch.object(views, 'get_web_user',
                return_value=SimpleNamespace(id=1, username='Synthetic')):
            response = views.authorize(native)
        self.assertEqual(response.status_code, 400)
        with self.db() as db:
            self.assertEqual(db.execute(select(s.grants)).all(), [])

    def test_v3_activity_receipt_preserves_original_freshness_rules(self):
        from app.corvus_gateway.steam_activity import _base
        token = None
        with patch.object(service, 'activity_enabled', return_value=True):
            token = self.v3_issued(scope=' '.join(SCOPES_V3), activity_read=True)
        observation = _base(self.now, reason='steam_not_linked', linked='unlinked', permission='denied')
        observation.update(schema='questlog.steam-activity.v2', minimum_poll_interval_seconds=15)
        linked = SimpleNamespace(steam_id=None, generation='synthetic', show_playing_status=False)
        with patch.object(service, 'activity_enabled', return_value=True), patch.object(activity, 'session', self.db), \
                patch.object(activity.provider, 'snapshot_in', return_value=linked), \
                patch.object(activity.provider, 'read', return_value=(observation, 200)), \
                patch.object(activity.time, 'time', return_value=self.now):
            result, status = activity.read({'token': token['access_token'], 'device_id': 'synthetic-device-1',
                'audience': AUDIENCE}, '', 'synthetic-request')
        self.assertEqual(status, 200)
        self.validate('ActivityReceiptV3', result)
        self.assertIsNone(result['activity_fresh_until'])
        result['activity_fresh_until'] = self.now+60
        from .wire import document
        spec = document()
        validator = Draft202012Validator({**spec, '$ref': '#/components/schemas/ActivityReceiptV3'})
        self.assertTrue(list(validator.iter_errors(result)))
