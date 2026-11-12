"""Synthetic v1/v2, actor isolation and freshness tests. No live credentials."""
from contextlib import nullcontext
from io import BytesIO
import json
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.core.cache import cache
from django.test import override_settings
from jsonschema import Draft202012Validator
import requests
from sqlalchemy import text, update

from app.corvus_gateway import steam_activity as steam
from app.questlog_web import steam_activity_shared as shared
from . import activity, activity_wsgi, service, schema as s, views
from .protocol import ACTIVITY_SCOPE, CONSENT_V2, CONSENT, AUDIENCE, CLIENT, Denied, opaque, cipher
from . import tests as baseline
from .wire import document


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class ActivityTests(baseline.AIContractTests):
    def setUp(self):
        super().setUp()
        cache.clear()
        with self.engine.begin() as db:
            db.execute(text('ALTER TABLE web_users ADD steam_id TEXT'))
            db.execute(text('ALTER TABLE web_users ADD show_playing_status INTEGER DEFAULT 1'))
            db.execute(text("UPDATE web_users SET steam_id='00000000000000001' WHERE id=1"))
            db.execute(text("UPDATE web_users SET steam_id='00000000000000002' WHERE id=2"))
            db.execute(s.activity_policy.insert().values(id='activity', enabled=True,
                core_release='synthetic-v2', desktop_version='9.0.0', updated_at=self.now))
        self.clock = patch.object(service.time, 'time', return_value=self.now).start()
        self.addCleanup(patch.stopall)
        patch.object(activity, 'session', self.db).start()
        patch.object(shared, 'session', self.db).start()
        patch.object(shared, 'budget_lock', side_effect=lambda owner: nullcontext()).start()
        patch.object(steam, '_owner_lock', side_effect=lambda owner: nullcontext()).start()
        self.fetch = patch.object(steam, '_fetch_player', return_value={
            'gameid': '1245620', 'gameextrainfo': 'Elden Ring', 'communityvisibilitystate': 3}).start()

    def v2(self, *, observation=False, activity_consent=True, owner=1):
        data = self.request_data('ai:conversation ai:observations ai:activity:read')
        data['consent_version'] = CONSENT_V2
        with self.db() as db:
            pending = service.begin(db, data, self.now)
            identity = parse_qs(urlsplit(pending['authorization_url']).query)['transaction'][0]
            uri, query = service.consent(db, identity, owner, 'synthetic-browser', 'approve',
                observation, self.now, activity=activity_consent, consent_version=CONSENT_V2)
            token = service.exchange(db, {'grant_type': 'authorization_code', 'client_id': CLIENT,
                'code': query['code'], 'state': query['state'], 'redirect_uri': uri,
                'device_id': data['device_id'], 'code_verifier': self.verifier}, self.now)
        return token

    def read(self, token, **extra):
        return activity.read({'token': token['access_token'], 'device_id': 'synthetic-device-1',
            'audience': AUDIENCE, **extra}, 'synthetic-key', opaque())

    def test_v2_consent_is_separate_and_refresh_keeps_version(self):
        for observation, activity_consent in ((False, False), (True, False), (False, True), (True, True)):
            token = self.v2(observation=observation, activity_consent=activity_consent)
            receipt = self.inspect(token['access_token'])
            self.assertEqual('ai:observations' in receipt['scopes'], observation)
            self.assertEqual(ACTIVITY_SCOPE in receipt['scopes'], activity_consent)
            schemas = document()['components']['schemas']
            Draft202012Validator(schemas['TokenResponseV2']).validate(token)
            Draft202012Validator(schemas['IntrospectionActiveV2']).validate(receipt)
            with self.db() as db:
                renewed = service.refresh(db, {'grant_type': 'refresh_token', 'client_id': CLIENT,
                    'refresh_token': token['refresh_token'], 'device_id': receipt['device_id']}, self.now)
            self.assertEqual(renewed['consent_version'], CONSENT_V2)
            self.assertEqual(renewed['scope'], token['scope'])

    def test_v1_never_promotes_and_cannot_request_activity(self):
        token, _ = self.issued()
        self.assertNotIn('consent_version', token)
        self.assertEqual(self.inspect(token['access_token'])['consent_version'], CONSENT)
        with self.assertRaises(Denied) as caught:
            self.read(token)
        self.assertEqual(caught.exception.code, 'insufficient_scope')
        with self.assertRaises(Denied), self.db() as db:
            service.begin(db, self.request_data('ai:conversation ai:activity:read'), self.now)
        self.fetch.assert_not_called()

    def test_disabled_gate_preserves_v1_and_denies_v2_issuance_and_reads(self):
        old, _ = self.issued()
        new = self.v2()
        with self.db() as db:
            db.execute(update(s.activity_policy).values(enabled=False))
        self.assertTrue(self.inspect(old['access_token'])['active'])
        self.assertEqual(self.inspect(new['access_token']), {'active': False})
        data = {**self.request_data(), 'consent_version': CONSENT_V2}
        with self.assertRaises(Denied), self.db() as db:
            service.begin(db, data, self.now)
        with self.assertRaises(Denied) as caught:
            self.read(new)
        self.assertEqual(caught.exception.code, 'activity_not_enabled')
        self.fetch.assert_not_called()

    def test_version_and_optional_scope_cannot_be_injected_at_browser(self):
        data, identity = self.pending('ai:conversation')
        for kwargs in ({'activity': True}, {'consent_version': CONSENT_V2}, {'observation': True}):
            with self.assertRaises(Denied), self.db() as db:
                service.consent(db, identity, 1, 'browser', 'approve', now=self.now, **kwargs)

    def test_existing_encrypted_pending_v1_state_remains_usable(self):
        data, identity = self.pending()
        with self.db() as db:
            db.execute(update(s.authorizations).where(s.authorizations.c.id == identity).values(
                state_encrypted=cipher().encrypt(data['state'].encode()).decode()))
            _, query = service.consent(db, identity, 1, 'browser', 'approve', now=self.now)
        self.assertEqual(query['state'], data['state'])

    def test_receipt_has_exact_identity_no_secrets_and_original_deadline(self):
        token = self.v2()
        first, status = self.read(token)
        self.assertEqual(status, 200)
        self.clock.return_value = self.now + 15
        second, _ = self.read(token)
        self.assertEqual(first['activity_fresh_until'], second['activity_fresh_until'])
        self.assertEqual(second['activity_fresh_until'], self.now + 60)
        self.assertEqual(first['issued_at'], second['issued_at'])
        self.assertEqual(second['activity']['game']['mapping'], 'ambiguous')
        self.assertIsNone(second['activity']['game']['questlog_game_id'])
        self.fetch.assert_called_once()
        spec = document()
        Draft202012Validator({**spec, '$ref': '#/components/schemas/Receipt'}).validate(second)
        encoded = json.dumps(second)
        for forbidden in (token['access_token'], token['refresh_token'], '00000000000000001', 'synthetic-key', 'owner_id'):
            self.assertNotIn(forbidden, encoded)

    def test_refresh_at_thirty_and_failure_never_revives_prior_game(self):
        token = self.v2()
        self.read(token)
        self.clock.return_value = self.now + 30
        self.fetch.side_effect = requests.Timeout()
        result, status = self.read(token)
        self.assertEqual(status, 503)
        self.assertIsNone(result['activity_fresh_until'])
        self.assertIsNone(result['activity']['game'])
        self.clock.return_value = self.now + 45
        result, status = self.read(token)
        self.assertEqual(status, 503)
        self.assertIsNone(result['activity']['game'])
        self.assertEqual(self.fetch.call_count, 2)

    def test_all_fifteen_poll_phase_offsets_refresh_before_original_deadline(self):
        for offset in range(15):
            with self.subTest(offset=offset):
                cache.clear()
                with self.db() as db:
                    db.execute(s.steam_budgets.delete())
                    linked = shared.snapshot_in(db, 1)
                self.clock.return_value = self.now
                token = self.v2()
                observed = self.now - 15 - offset
                shared.charge('ql:steam-upstream:owner:1', 2, observed, 30)
                cache.set(shared.cache_key(linked), {'payload': steam._parse_player({'gameid': '1245620'}, observed),
                    'observed_epoch': observed}, 300)
                cached, status = self.read(token)
                self.assertEqual(status, 200)
                self.assertEqual(cached['activity_fresh_until'], observed + 60)
                self.clock.return_value = self.now + 15
                def delayed(*args):
                    self.clock.return_value += 7
                    return {'gameid': '1245620'}
                self.fetch.side_effect = delayed
                refreshed, status = self.read(token)
                self.assertEqual(status, 200)
                self.assertLess(refreshed['authorized_at'], cached['activity_fresh_until'])
                self.assertGreater(refreshed['activity_fresh_until'], cached['activity_fresh_until'])
                self.fetch.side_effect = None

    def test_cache_eviction_does_not_reset_upstream_budget_or_failure_cooldown(self):
        token = self.v2()
        self.read(token)
        cache.clear()
        self.assertEqual(self.read(token)[1], 503)
        self.fetch.assert_called_once()
        self.clock.return_value = self.now + 30
        self.fetch.side_effect = requests.Timeout()
        self.read(token)
        cache.clear()
        self.clock.return_value = self.now + 45
        self.assertEqual(self.read(token)[1], 503)
        self.assertEqual(self.fetch.call_count, 2)

    def test_expired_and_banned_ai_grant_returns_no_activity(self):
        token = self.v2()
        self.clock.return_value = self.now + 600
        with self.assertRaises(Denied) as caught:
            self.read(token)
        self.assertEqual(caught.exception.code, 'invalid_token')
        self.clock.return_value = self.now
        with self.db() as db:
            db.execute(text('UPDATE web_users SET is_banned=1 WHERE id=1'))
        with self.assertRaises(Denied):
            self.read(token)
        self.fetch.assert_not_called()

    def test_revoke_during_network_discards_result(self):
        token = self.v2()
        grant_id = self.inspect(token['access_token'])['grant_id']
        def fetch(*args):
            with self.db() as db:
                db.execute(update(s.grants).where(s.grants.c.id == grant_id).values(revoked_at=self.now))
            return {'gameid': '1282100'}
        self.fetch.side_effect = fetch
        with self.assertRaises(Denied) as caught:
            self.read(token)
        self.assertEqual(caught.exception.code, 'invalid_token')

    def test_foreign_device_audience_and_owner_override_never_fetch(self):
        token = self.v2()
        for extra in ({'device_id': 'foreign'}, {'audience': 'tracker'}, {'owner_id': '2'}, {'steamid': '00000000000000002'}):
            with self.assertRaises(Denied):
                self.read(token, **extra)
        self.fetch.assert_not_called()

    def test_owner_isolation_and_corvus_share_only_observations(self):
        first, second = self.v2(owner=1), self.v2(owner=2)
        one, _ = self.read(first)
        self.fetch.return_value = {'gameid': '1282100'}
        two, _ = self.read(second)
        self.assertNotEqual(one['subject_id'], two['subject_id'])
        self.assertNotEqual(one['grant_id'], two['grant_id'])
        self.assertEqual(self.fetch.call_count, 2)
        shared.read(SimpleNamespace(id=1), 'synthetic-key')
        self.assertEqual(self.fetch.call_count, 2)

    def test_same_identity_unlink_relink_invalidates_cache_without_resetting_budget(self):
        token = self.v2()
        self.read(token)
        with self.db() as db:
            before = shared.snapshot_in(db, 1).generation
            shared.record_link_generation(db, 1, None)
            shared.record_link_generation(db, 1, '00000000000000001')
            self.assertNotEqual(before, shared.snapshot_in(db, 1).generation)
        result, status = self.read(token)
        self.assertEqual(status, 503)
        self.assertIsNone(result['activity']['game'])
        self.fetch.assert_called_once()
        self.clock.return_value = self.now + 30
        self.assertEqual(self.read(token)[1], 200)
        self.assertEqual(self.fetch.call_count, 2)

    def test_preference_or_link_change_during_fetch_discards_evidence(self):
        token = self.v2()
        def fetch(*args):
            with self.db() as db:
                db.execute(text('UPDATE web_users SET show_playing_status=0 WHERE id=1'))
            return {'gameid': '1282100'}
        self.fetch.side_effect = fetch
        result, status = self.read(token)
        self.assertEqual((status, result['activity']['permission'], result['activity']['game']), (200, 'denied', None))

    def test_shared_owner_and_grant_budgets_are_distinct(self):
        token = self.v2()
        for _ in range(6):
            self.assertEqual(self.read(token)[1], 200)
        self.assertEqual(self.read(token)[1], 429)
        another = self.v2()
        self.assertEqual(self.read(another)[1], 200)
        self.fetch.assert_called_once()

    def test_private_listener_denies_public_header_spoof_and_malformed_bodies(self):
        self.assertEqual(views.introspect_public(self.factory.post(activity.ROUTE,
            HTTP_X_QUESTLOG_MTLS_VERIFY='SUCCESS')).status_code, 403)
        for raw in (b'{"token":"x","token":"y"}', b'{"token":NaN}', b'[]', b'{}'):
            environ = {'REQUEST_METHOD': 'POST', 'PATH_INFO': activity.ROUTE, 'CONTENT_TYPE': 'application/json',
                'CONTENT_LENGTH': str(len(raw)), 'wsgi.input': BytesIO(raw)}
            captured = []
            with patch.object(activity_wsgi, 'verify_workload'), patch.object(activity_wsgi, 'session', self.db):
                response = activity_wsgi.application(environ, lambda status, headers: captured.append((status, dict(headers))))
            self.assertTrue(captured[0][0].startswith('400'), response)
            self.assertEqual(captured[0][1]['Cache-Control'], 'private, no-store')
        self.fetch.assert_not_called()

    def test_discovery_disabled_does_not_advertise_v2_issuance(self):
        with self.db() as db:
            db.execute(update(s.activity_policy).values(enabled=False))
        with patch.object(views, 'session', self.db):
            manifest = json.loads(views.manifest(self.factory.get('/')).content)
            activity_manifest = json.loads(views.activity_manifest(self.factory.get('/')).content)
        self.assertEqual(manifest['consent_versions_supported'], [CONSENT])
        self.assertFalse(activity_manifest['enabled'])
        self.assertTrue(activity_manifest['implemented'])
