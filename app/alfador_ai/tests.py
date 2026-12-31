from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit, quote

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID, ExtendedKeyUsageOID
from django.test import SimpleTestCase, RequestFactory, Client
from django.template.loader import render_to_string
from jsonschema import Draft202012Validator
from sqlalchemy import create_engine, text, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from . import schema as s, service, views, web_grant, introspection_wsgi as mtls
from .protocol import CLIENT, AUDIENCE, CONSENT, WORKLOAD, Denied, opaque, challenge, redirect, digest
from .wire import document


class AIContractTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine('sqlite:///:memory:')
        s.metadata.create_all(self.engine)
        self.now = int(time.time())
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE web_users (id INTEGER PRIMARY KEY, is_banned INTEGER, is_disabled INTEGER)'))
            db.execute(text('INSERT INTO web_users VALUES (1,0,0),(2,0,0)'))
            db.execute(s.clients.insert().values(id=CLIENT, enabled=True, owners='[1,2]', updated_at=self.now))
        self.addCleanup(self.engine.dispose)
        self.factory = RequestFactory()

    @contextmanager
    def db(self):
        with Session(self.engine) as db:
            try:
                yield db
                db.commit()
            except Denied as exc:
                if exc.persist:
                    db.commit()
                else:
                    db.rollback()
                raise
            except Exception:
                db.rollback()
                raise

    def request_data(self, scope='ai:conversation ai:observations'):
        self.verifier, self.state = opaque(), opaque()
        return {'client_id': CLIENT, 'response_type': 'code', 'redirect_uri': 'http://127.0.0.1:49152/alfador-ai/callback',
                'scope': scope, 'state': self.state, 'code_challenge': challenge(self.verifier),
                'code_challenge_method': 'S256', 'device_id': 'synthetic-device-1'}

    def pending(self, scope='ai:conversation ai:observations'):
        data = self.request_data(scope)
        with self.db() as db:
            result = service.begin(db, data, self.now)
        return data, parse_qs(urlsplit(result['authorization_url']).query)['transaction'][0]

    def approved(self, observation=True, owner=1):
        data, identity = self.pending()
        with self.db() as db:
            uri, query = service.consent(db, identity, owner, 'synthetic-browser', 'approve', observation, self.now)
        exchange = {'grant_type': 'authorization_code', 'client_id': CLIENT, 'code': query['code'],
            'state': query['state'], 'redirect_uri': uri, 'device_id': data['device_id'], 'code_verifier': self.verifier}
        return exchange

    def issued(self, observation=True, owner=1):
        exchange = self.approved(observation, owner)
        with self.db() as db:
            result = service.exchange(db, exchange, self.now)
        return result, exchange

    def inspect(self, token, device='synthetic-device-1', now=None, **extra):
        with self.db() as db:
            return service.introspect(db, {'token': token, 'device_id': device, 'audience': AUDIENCE, **extra}, now or self.now)

    def test_full_consent_exchange_and_exact_introspection_schema(self):
        token, _ = self.issued()
        result = self.inspect(token['access_token'])
        self.assertTrue(result['active'])
        self.assertEqual(result['resources'], [])
        self.assertEqual(result['scopes'], ['ai:conversation', 'ai:observations'])
        self.assertEqual(result['expires_at'] - result['issued_at'], 600)
        spec = document()['components']['schemas']
        Draft202012Validator(spec['IntrospectionActive']).validate(result)
        Draft202012Validator(spec['TokenResponse']).validate(token)
        self.assertEqual(self.inspect(token['access_token'], now=self.now + 1)['issued_at'], self.now)

    def test_web_consent_existing_core_introspection_and_device_isolation(self):
        device = web_grant.device(1, 'a' * 32)
        with self.db() as db:
            grant_id = web_grant.create(db, 1, device, self.now)
            credential = web_grant.access(db, 1, device, grant_id, self.now)
        token = credential['access_token']
        active = self.inspect(token, device)
        self.assertTrue(active['active'])
        self.assertEqual(active['scopes'], ['ai:conversation'])
        self.assertNotIn('refresh_token', credential)
        self.assertEqual(self.inspect(token, web_grant.device(1, 'b' * 32)), {'active': False})
        with self.assertRaises(Denied):
            with self.db() as db:
                web_grant.access(db, 2, device, grant_id, self.now)
        with self.db() as db:
            db.execute(update(s.grants).where(s.grants.c.id == grant_id).values(revoked_at=self.now + 1))
        self.assertEqual(self.inspect(token, device, now=self.now + 2), {'active': False})

    def test_standalone_worker_initializes_approved_configuration_before_database_pool(self):
        with tempfile.TemporaryDirectory(prefix='ql-ai-startup-test-') as directory:
            path = Path(directory) / 'fixture.env'
            from cryptography.fernet import Fernet
            values = {
                'QUESTLOG_ENVIRONMENT': 'test', 'DJANGO_SECRET_KEY': secrets.token_hex(32),
                'DJANGO_DB_NAME': 'fixture_django_test', 'DJANGO_DB_USER': 'fixture_ai_only',
                'DJANGO_DB_PASSWORD': secrets.token_hex(32), 'WARDEN_DB_NAME': 'fixture_ai_only_test',
                'WARDEN_DB_USER': 'fixture_ai_only', 'WARDEN_DB_PASSWORD': secrets.token_hex(32),
                'WARDEN_DB_HOST': '127.0.0.1', 'BOT_INTERNAL_SECRET': secrets.token_hex(32),
                'ENCRYPTION_KEY': Fernet.generate_key().decode(),
            }
            path.write_text(''.join(key + '=' + value + '\n' for key, value in values.items()))
            path.chmod(0o600)
            code = ('from django.conf import settings; assert not settings.configured; '
                'import app.alfador_ai.introspection_wsgi; assert settings.configured; '
                'from app.alfador_tracker.database import engine; '
                'assert engine().url.username == "fixture_ai_only"; '
                'print("standalone_startup_verified_no_db_connection")')
            result = subprocess.run([sys.executable, '-c', code], cwd=Path(__file__).resolve().parents[2],
                env={'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'QUESTLOG_ENV_FILE': str(path),
                     'PYTHONPYCACHEPREFIX': str(Path(directory) / 'pycache')},
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=15, text=True)
            self.assertEqual(result.returncode, 0, 'Standalone startup failed; diagnostics deliberately omitted')
            self.assertEqual(result.stdout.strip(), 'standalone_startup_verified_no_db_connection')

    def test_unavailable_diagnostic_contains_no_exception_values_or_request_secrets(self):
        secret = opaque()
        data = json.dumps({'token': secret, 'device_id': 'probe', 'audience': AUDIENCE}).encode()
        environ = {'REQUEST_METHOD': 'POST', 'PATH_INFO': '/api/v1/alfador-ai/introspect/',
            'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(data)), 'wsgi.input': BytesIO(data)}
        with patch.object(mtls, 'verify_workload'), patch.object(mtls, 'session', side_effect=ValueError(secret)), self.assertLogs(mtls.log, 'ERROR') as logs:
            response = b''.join(mtls.application(environ, lambda *_: None))
        self.assertNotIn(secret, '\n'.join(logs.output))
        self.assertNotIn(secret.encode(), response)
        self.assertIn('stage=database_open', '\n'.join(logs.output))

    def test_introspection_classifies_database_failures_without_exposing_payloads(self):
        cases = (
            ('workload_rate', 2013, 'connection_lost'),
            ('introspection', 1205, 'lock_timeout'),
            ('introspection_metrics', 9999, 'unclassified'),
        )
        secret = opaque()
        data = json.dumps({'token': secret, 'device_id': 'probe', 'audience': AUDIENCE}).encode()
        for stage, code, category in cases:
            with self.subTest(stage=stage):
                error = OperationalError('private statement', {'token': secret}, Exception(code, secret))
                rate_results = [error] if stage == 'workload_rate' else [2, error]
                introspection_error = error if stage == 'introspection' else None
                environ = {'REQUEST_METHOD': 'POST', 'PATH_INFO': '/api/v1/alfador-ai/introspect/',
                    'CONTENT_TYPE': 'application/json', 'CONTENT_LENGTH': str(len(data)), 'wsgi.input': BytesIO(data)}
                statuses = []
                with (patch.object(mtls, 'verify_workload'), patch.object(mtls, 'session', self.db),
                      patch.object(service, 'rate', side_effect=rate_results),
                      patch.object(service, 'introspect', return_value={'active': False}, side_effect=introspection_error),
                      self.assertLogs(mtls.log, 'ERROR') as logs):
                    reply = json.loads(b''.join(mtls.application(environ, lambda status, _: statuses.append(status))))
                self.assertEqual(statuses, ['503 Service Unavailable'])
                self.assertEqual(reply['error'], 'service_unavailable')
                self.assertEqual(set(reply), {'error', 'request_id'})
                log = '\n'.join(logs.output)
                self.assertRegex(log, rf'stage={stage} error_type=OperationalError db_error={category} elapsed_ms=\d+')
                self.assertNotIn(secret, log)
                self.assertNotIn('private statement', log)

    def test_unchecked_observations_grants_conversation_only(self):
        token, _ = self.issued(False)
        self.assertEqual(self.inspect(token['access_token'])['scopes'], ['ai:conversation'])

    def test_no_implicit_tracker_private_research_or_write_scopes(self):
        for scope in ('tracker:builds:write', 'ai:observations', 'ai:conversation tracker:profile:read',
                      'ai:conversation ai:research', 'ai:conversation ai:conversation'):
            with self.subTest(scope=scope), self.db() as db, self.assertRaises(Denied):
                service.begin(db, self.request_data(scope), self.now)

    def test_wrong_pkce_state_device_redirect_and_client_cannot_consume_code(self):
        data = self.approved()
        for key, value in (('code_verifier', opaque()), ('state', opaque()), ('device_id', 'other'),
                           ('redirect_uri', 'http://127.0.0.1:49153/alfador-ai/callback'), ('client_id', 'alfador-tracker-windows')):
            with self.subTest(key=key), self.assertRaises(Denied), self.db() as db:
                service.exchange(db, {**data, key: value}, self.now)
        with self.db() as db:
            token = service.exchange(db, data, self.now)
        self.assertTrue(self.inspect(token['access_token'])['active'])
        with self.assertRaises(Denied), self.db() as db:
            service.exchange(db, data, self.now)

    def test_redirect_policy_rejects_aliases_and_port_mutations(self):
        self.assertEqual(redirect('http://127.0.0.1:1024/alfador-ai/callback'), 'http://127.0.0.1:1024/alfador-ai/callback')
        for value in ('http://localhost:5000/alfador-ai/callback', 'http://[::1]:5000/alfador-ai/callback',
            'http://127.0.0.1:80/alfador-ai/callback', 'http://127.0.0.1:65536/alfador-ai/callback',
            'http://127.0.0.1:05000/alfador-ai/callback', 'http://127.0.0.1:5000/alfador-ai/%63allback',
            'http://127.0.0.1:5000/alfador-ai/callback?', 'http://127.0.0.1:5000/alfador-ai/callback#',
            'https://127.0.0.1:5000/alfador-ai/callback', 'http://user@127.0.0.1:5000/alfador-ai/callback'):
            with self.subTest(value=value), self.assertRaises(Denied):
                redirect(value)

    def test_denial_has_only_bounded_error_and_state_and_no_code(self):
        _, identity = self.pending()
        with self.db() as db:
            _, query = service.consent(db, identity, 1, 'browser', 'deny', now=self.now)
        self.assertEqual(query, {'error': 'access_denied', 'state': self.state})
        with self.assertRaises(Denied), self.db() as db:
            service.consent(db, identity, 1, 'browser', 'approve', now=self.now)

    def test_browser_account_session_binding_and_expiry(self):
        _, identity = self.pending()
        with self.db() as db:
            service.browser_transaction(db, identity, 1, 'browser', self.now)
        for owner, binding, now in ((2, 'browser', self.now), (1, 'other', self.now), (1, 'browser', self.now + 300)):
            with self.subTest(owner=owner, binding=binding), self.assertRaises(Denied), self.db() as db:
                service.browser_transaction(db, identity, owner, binding, now)

    def test_code_expires_after_sixty_seconds(self):
        data = self.approved()
        with self.assertRaises(Denied), self.db() as db:
            service.exchange(db, data, self.now + 60)

    def test_expired_revoked_foreign_device_and_tracker_token_are_inactive(self):
        token, _ = self.issued()
        self.assertEqual(self.inspect(token['access_token'], device='other'), {'active': False})
        self.assertEqual(self.inspect(token['access_token'], now=self.now + 600), {'active': False})
        self.assertEqual(self.inspect('qata_' + opaque()), {'active': False})
        with self.db() as db:
            service.revoke(db, {'client_id': CLIENT, 'token': token['refresh_token'], 'token_type_hint': 'refresh_token', 'device_id': 'synthetic-device-1'}, self.now)
        self.assertEqual(self.inspect(token['access_token']), {'active': False})

    def test_disabled_account_or_policy_is_not_active(self):
        token, _ = self.issued()
        with self.db() as db:
            db.execute(text('UPDATE web_users SET is_banned=1 WHERE id=1'))
        self.assertEqual(self.inspect(token['access_token']), {'active': False})
        with self.db() as db:
            db.execute(text('UPDATE web_users SET is_banned=0 WHERE id=1'))
            db.execute(update(s.clients).values(enabled=False))
        self.assertEqual(self.inspect(token['access_token']), {'active': False})

    def test_refresh_rotation_and_replay_revokes_only_its_family(self):
        first, _ = self.issued()
        unrelated, _ = self.issued(owner=2)
        data = {'client_id': CLIENT, 'grant_type': 'refresh_token', 'refresh_token': first['refresh_token'], 'device_id': 'synthetic-device-1'}
        with self.db() as db:
            renewed = service.refresh(db, data, self.now + 1)
        self.assertNotEqual(first['refresh_token'], renewed['refresh_token'])
        self.assertTrue(self.inspect(renewed['access_token'], now=self.now + 1)['active'])
        with self.assertRaises(Denied), self.db() as db:
            service.refresh(db, data, self.now + 2)
        self.assertEqual(self.inspect(renewed['access_token'], now=self.now + 2), {'active': False})
        self.assertTrue(self.inspect(unrelated['access_token'], now=self.now + 2)['active'])

    def test_renewed_access_never_outlives_absolute_family_expiry(self):
        token, _ = self.issued()
        with self.db() as db:
            db.execute(update(s.grants).values(absolute_expires_at=self.now + 30))
            renewed = service.refresh(db, {'grant_type': 'refresh_token', 'client_id': CLIENT,
                'device_id': 'synthetic-device-1', 'refresh_token': token['refresh_token']}, self.now + 1)
        self.assertEqual(renewed['expires_at'], self.now + 30)
        self.assertEqual(renewed['expires_in'], 29)
        self.assertEqual(self.inspect(renewed['access_token'], now=self.now + 30), {'active': False})

    def test_public_route_never_trusts_forged_mtls_headers(self):
        request = self.factory.post('/api/v1/alfador-ai/introspect/', '{}', content_type='application/json', HTTP_X_QUESTLOG_MTLS_VERIFY='SUCCESS')
        with patch.object(views, 'session', side_effect=AssertionError('Public route must not access credentials')):
            response = views.introspect_public(request)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_ai_access_is_rejected_by_tracker_without_affecting_ai_grant(self):
        from app.alfador_tracker import schema as tracker_schema, views as tracker_views
        tracker_schema.metadata.create_all(self.engine)
        token, _ = self.issued()
        request = self.factory.get('/api/v1/alfador-tracker/me/profile/',
            HTTP_AUTHORIZATION='Bearer ' + token['access_token'])
        with patch.object(tracker_views, 'session', self.db):
            response = tracker_views.profile(request)
        self.assertEqual(response.status_code, 401)
        self.assertTrue(self.inspect(token['access_token'])['active'])
        with self.db() as db:
            self.assertEqual(list(db.execute(select(tracker_schema.grants))), [])

    def test_malformed_introspection_fields_cannot_become_authority(self):
        token, _ = self.issued()
        for extra in ({'owner_id': '2'}, {'scopes': 'ai:observations'}, {'audience': 'questlog.alfador-tracker.v1'}):
            data = {'token': token['access_token'], 'device_id': 'synthetic-device-1', 'audience': AUDIENCE, **extra}
            with self.subTest(extra=extra), self.assertRaises(Denied), self.db() as db:
                service.introspect(db, data, self.now)

    def test_native_schema_duplicate_json_cookies_and_injected_owner_rejected(self):
        for raw in ('{"client_id":"x","client_id":"y"}', '{"value":NaN}', '[]'):
            request = self.factory.post('/api/v1/alfador-ai/token/', raw, content_type='application/json')
            self.assertEqual(views.token(request).status_code, 400)
        request = self.factory.post('/api/v1/alfador-ai/token/', '{}', content_type='application/json', HTTP_COOKIE='unrelated=value')
        self.assertEqual(views.token(request).status_code, 400)
        with self.assertRaises(Denied), self.db() as db:
            service.begin(db, {**self.request_data(), 'owner_id': '2'}, self.now)

    def test_csrf_and_neutral_consent_rendering(self):
        with patch('app.context_processors._get_emoji_map_json', return_value='{}'):
            response = views.authorize(self.factory.post('/alfador-ai/authorize/', {'decision': 'approve'}))
        self.assertEqual(response.status_code, 403)
        page = render_to_string('alfador_ai/consent.html', {'web_user': SimpleNamespace(username='<script>'),
            'transaction': opaque(), 'consent_version': CONSENT, 'observations_requested': True})
        self.assertIn('&lt;script&gt;', page)
        self.assertNotIn(' checked', page)
        self.assertIn('This is separate from QuestLog Tracker', page)

    def test_complete_browser_flow_and_native_endpoint(self):
        from django.conf import settings
        from app.security_middleware import SecurityMiddleware

        data, identity = self.pending()
        def browser(request):
            request.session = {'alfador_ai_browser': 'browser'}
            with patch.object(views, 'session', self.db), patch.object(views, 'get_web_user', return_value=SimpleNamespace(id=1, username='Synthetic')), patch('app.context_processors._get_emoji_map_json', return_value='{}'):
                return SecurityMiddleware(views.authorize)(request)
        path = '/alfador-ai/authorize/'
        page = browser(self.factory.get(path, {'transaction': identity}, secure=True))
        self.assertEqual(page.status_code, 200)
        self.assertEqual(page['Referrer-Policy'], 'same-origin')
        self.assertNotIn(data['state'].encode(), page.content)
        self.assertEqual(page._csp_update['form-action'], (data['redirect_uri'],))
        csrf = page.cookies[settings.CSRF_COOKIE_NAME].value
        form = {'transaction': identity, 'decision': 'approve', 'consent_version': CONSENT,
                'csrfmiddlewaretoken': csrf}
        def submit(origin):
            request = self.factory.post(path, form, secure=True, HTTP_ORIGIN=origin)
            request.COOKIES[settings.CSRF_COOKIE_NAME] = csrf
            return browser(request)
        rejected = submit('null')
        self.assertContains(rejected, 'Return to Elric Desktop', status_code=403)
        self.assertNotContains(rejected, 'Reload this page', status_code=403)
        result = submit('https://testserver')
        self.assertEqual(result.status_code, 303)
        self.assertEqual(result['Referrer-Policy'], 'no-referrer')
        query = parse_qs(urlsplit(result['Location']).query)
        self.assertEqual(set(query), {'code', 'state'})
        exchange = {'client_id': CLIENT, 'grant_type': 'authorization_code', 'code': query['code'][0],
            'state': data['state'], 'redirect_uri': data['redirect_uri'], 'device_id': data['device_id'], 'code_verifier': self.verifier}
        request = self.factory.post('/api/v1/alfador-ai/token/', json.dumps(exchange), content_type='application/json')
        with patch.object(views, 'session', self.db):
            response = views.token(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['scope'], 'ai:conversation')

    def test_browser_revoke_cannot_select_another_owner(self):
        self.issued(owner=2)
        with self.db() as db:
            grant = db.execute(select(s.grants.c.id)).scalar_one()
        request = self.factory.post('/alfador-ai/connections/', {'grant_id': grant})
        request._dont_enforce_csrf_checks = True
        with patch.object(views, 'session', self.db), patch.object(views, 'get_web_user', return_value=SimpleNamespace(id=1)):
            self.assertEqual(views.connections(request).status_code, 404)
        with self.db() as db:
            self.assertIsNone(db.execute(select(s.grants.c.revoked_at)).scalar_one())

    def certificate(self, uri=WORKLOAD, eku=ExtendedKeyUsageOID.CLIENT_AUTH, expired=False):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, 'Synthetic fixture only')])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=2))
            .not_valid_after(now - timedelta(days=1) if expired else now + timedelta(days=1))
            .add_extension(x509.SubjectAlternativeName([x509.UniformResourceIdentifier(uri)]), critical=False)
            .add_extension(x509.ExtendedKeyUsage([eku]), critical=False).sign(key, hashes.SHA256()))
        return quote(cert.public_bytes(serialization.Encoding.PEM).decode(), safe='')

    def test_private_workload_checks_san_eku_validity_and_verified_transport(self):
        good = self.certificate()
        with patch.dict('os.environ', {'QUESTLOG_AI_PRIVATE_MTLS_LISTENER': '1'}):
            for cert, verified in ((good, 'FAILED'), (self.certificate(uri='urn:other'), 'SUCCESS'),
                (self.certificate(eku=ExtendedKeyUsageOID.SERVER_AUTH), 'SUCCESS'), (self.certificate(expired=True), 'SUCCESS')):
                with self.subTest(verified=verified), self.assertRaises(Denied):
                    mtls.verify_workload({'HTTP_X_QUESTLOG_MTLS_CERT': cert, 'HTTP_X_QUESTLOG_MTLS_VERIFY': verified})
            mtls.verify_workload({'HTTP_X_QUESTLOG_MTLS_CERT': good, 'HTTP_X_QUESTLOG_MTLS_VERIFY': 'SUCCESS'})
        with patch.dict('os.environ', {}, clear=True), self.assertRaises(Denied):
            mtls.verify_workload({'HTTP_X_QUESTLOG_MTLS_CERT': good, 'HTTP_X_QUESTLOG_MTLS_VERIFY': 'SUCCESS'})

    def test_private_introspection_receipt_end_to_end_synthetic_only(self):
        token, _ = self.issued()
        raw = json.dumps({'token': token['access_token'], 'device_id': 'synthetic-device-1', 'audience': AUDIENCE}).encode()
        environ = {'REQUEST_METHOD': 'POST', 'PATH_INFO': '/api/v1/alfador-ai/introspect/', 'CONTENT_TYPE': 'application/json',
            'CONTENT_LENGTH': str(len(raw)), 'wsgi.input': BytesIO(raw), 'HTTP_X_QUESTLOG_MTLS_VERIFY': 'SUCCESS',
            'HTTP_X_QUESTLOG_MTLS_CERT': self.certificate()}
        responses = []
        with patch.dict('os.environ', {'QUESTLOG_AI_PRIVATE_MTLS_LISTENER': '1'}), patch.object(mtls, 'session', self.db):
            result = mtls.application(environ, lambda status, headers: responses.append((status, dict(headers))))
        self.assertEqual(responses[0][0], '200 OK')
        self.assertEqual(responses[0][1]['Cache-Control'], 'no-store')
        Draft202012Validator(document()['components']['schemas']['IntrospectionActive']).validate(json.loads(result[0]))

    def test_database_contains_no_raw_codes_tokens_or_state(self):
        token, exchange = self.issued()
        with self.db() as db:
            stored = repr([list(db.execute(select(table)).mappings()) for table in s.metadata.sorted_tables])
        for secret in (token['access_token'], token['refresh_token'], exchange['code'], exchange['state'], exchange['code_verifier']):
            self.assertNotIn(secret, stored)

    def test_supplied_core_requirements_and_handoff_fixtures_match_wire(self):
        from pathlib import Path
        from .wire import fixtures
        spec = document()['components']['schemas']
        sample = fixtures()
        Draft202012Validator(spec['IntrospectionActive']).validate(sample['active'])
        Draft202012Validator(spec['IntrospectionInactive']).validate(sample['inactive'])
        contract = json.loads((Path(__file__).resolve().parents[2] / 'deploy/alfador-ai/core-trust-contract-v1.json').read_text())
        core = contract['core_service']
        self.assertEqual(core['token_audience'], AUDIENCE)
        self.assertEqual(contract['native_client']['client_id'], CLIENT)
        self.assertEqual(set(core['active_response']['required_fields']), set(spec['IntrospectionActive']['required']))
        for name, value in core['active_response']['fixed_values'].items():
            self.assertEqual(sample['active'][name], value)
