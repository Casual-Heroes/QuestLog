"""Real InnoDB races using disposable negative-owner AI-only fixtures.

No web_users account, production grant, pilot policy or Tracker row is changed.
Fixture authority exists only in this CLI process and is invalid to live workers.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier, Event
from contextlib import contextmanager
from types import SimpleNamespace
import secrets
import time
from unittest.mock import patch

from sqlalchemy import select, insert, delete, text
from sqlalchemy.orm import Session

from app.alfador_tracker.operations import legacy_fingerprint
from . import schema as s, service
from .protocol import CLIENT, AUDIENCE, CONSENT_V2, Denied, opaque, challenge, digest


def verify(engine):
    if engine.dialect.name != 'mysql':
        raise RuntimeError('Real MySQL/InnoDB required')
    owner = -(int.from_bytes(secrets.token_bytes(6), 'big') + 1)
    now = int(time.time())
    before = None
    receipt = {'schema': 'questlog.alfador-ai.mysql-acceptance.v1',
        'synthetic_negative_owner_only': True, 'production_credentials_issued': False,
        'fixture_tokens_emitted': False, 'registration_changed': False,
        'tracker_rows_changed': False, 'services_restarted': False}

    def account(db, value):
        if value != owner:
            raise RuntimeError('Unexpected fixture owner')
        # Same exclusive account serialization as production, without inserting
        # or modifying a real web_users account.
        row = db.execute(select(s.subjects.c.id).where(s.subjects.c.owner_id == owner).with_for_update()).first()
        if not row:
            raise RuntimeError('Fixture account lock missing')

    def policy(db, value=None):
        if value not in (None, owner):
            raise RuntimeError('Unexpected fixture policy owner')

    def code(v2=False):
        verifier, state = opaque(), opaque()
        request = {'client_id': CLIENT, 'response_type': 'code',
            'redirect_uri': 'http://127.0.0.1:49152/alfador-ai/callback',
            'scope': 'ai:conversation ai:observations', 'state': state,
            'code_challenge': challenge(verifier), 'code_challenge_method': 'S256',
            'device_id': 'isolated-inno-db-fixture'}
        if v2:
            request.update(consent_version=CONSENT_V2, scope='ai:conversation ai:activity:read')
        from urllib.parse import urlsplit, parse_qs
        with Session(engine) as db, db.begin():
            result = service.begin(db, request, now)
            identity = parse_qs(urlsplit(result['authorization_url']).query)['transaction'][0]
            _, response = service.consent(db, identity, owner, 'isolated-browser', 'approve', not v2, now, activity=v2)
        return {'grant_type': 'authorization_code', 'client_id': CLIENT,
            'code': response['code'], 'state': state, 'code_verifier': verifier,
            'redirect_uri': request['redirect_uri'], 'device_id': request['device_id']}

    def invoke(operation, data, barrier=None):
        if barrier:
            barrier.wait(timeout=8)
        with Session(engine) as db:
            try:
                result = operation(db, data, now)
                db.commit()
                return 'ok', result
            except Denied as exc:
                if exc.persist:
                    db.commit()
                else:
                    db.rollback()
                return exc.code, None

    def active(raw):
        return invoke(service.introspect, {'token': raw, 'device_id': 'isolated-inno-db-fixture', 'audience': AUDIENCE})[1]

    try:
        with engine.begin() as db:
            for table in s.metadata.sorted_tables:
                storage = db.execute(text('SELECT ENGINE FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME=:name'), {'name': table.name}).scalar_one_or_none()
                if str(storage).lower() != 'innodb':
                    raise RuntimeError('Installed AI tables must all use InnoDB')
            before = legacy_fingerprint(db)
            if db.execute(text('SELECT id FROM web_users WHERE id=:owner'), {'owner': owner}).first():
                raise RuntimeError('Fixture must not be a real account')
            db.execute(insert(s.subjects).values(id=opaque(), owner_id=owner))
        with patch.object(service, 'account', side_effect=account), patch.object(service, 'policy', side_effect=policy), \
                patch.object(service, 'activity_enabled', return_value=True):
            request, barrier = code(), Barrier(2)
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = [f.result(timeout=15) for f in [pool.submit(invoke, service.exchange, request, barrier) for _ in range(2)]]
            if sorted(r[0] for r in results) != ['invalid_grant', 'ok']:
                raise RuntimeError('Concurrent code exchange did not have exactly one winner')
            receipt['concurrent_code_exchange'] = 'exactly_one_success'
            token = next(r[1] for r in results if r[0] == 'ok')
            renewal = {'client_id': CLIENT, 'grant_type': 'refresh_token',
                'refresh_token': token['refresh_token'], 'device_id': request['device_id']}
            barrier = Barrier(2)
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = [f.result(timeout=15) for f in [pool.submit(invoke, service.refresh, renewal, barrier) for _ in range(2)]]
            if sorted(r[0] for r in results) != ['invalid_grant', 'ok']:
                raise RuntimeError('Concurrent refresh did not have exactly one winner')
            replacement = next(r[1] for r in results if r[0] == 'ok')
            if active(replacement['access_token']) != {'active': False}:
                raise RuntimeError('Refresh replay left active family')
            receipt['concurrent_refresh'] = 'one_success_then_family_revoked'

            fresh = invoke(service.exchange, code())[1]
            renewal = {**renewal, 'refresh_token': fresh['refresh_token']}
            revoke = {'client_id': CLIENT, 'token': fresh['refresh_token'], 'device_id': request['device_id'], 'token_type_hint': 'refresh_token'}
            barrier = Barrier(2)
            with ThreadPoolExecutor(max_workers=2) as pool:
                a = pool.submit(invoke, service.refresh, renewal, barrier)
                b = pool.submit(invoke, service.revoke, revoke, barrier)
                renewed, revoked = a.result(timeout=15), b.result(timeout=15)
            if revoked[0] != 'ok' or renewed[0] not in ('ok', 'invalid_grant'):
                raise RuntimeError('Concurrent revoke/renew failed')
            candidates = [fresh['access_token']]
            if renewed[0] == 'ok':
                candidates.append(renewed[1]['access_token'])
            if any(active(raw) != {'active': False} for raw in candidates):
                raise RuntimeError('Revoke/renew race left active authority')
            receipt['concurrent_revoke_refresh'] = 'no_surviving_active_family'
            receipt['revocation_before_check'] = 'inactive'
            from . import activity
            from app.questlog_web import steam_activity_shared as shared
            @contextmanager
            def fixture_session():
                with Session(engine) as db, db.begin():
                    yield db
            fresh = invoke(service.exchange, code(v2=True))[1]
            if not fresh or fresh.get('consent_version') != CONSENT_V2:
                raise RuntimeError('V2 fixture exchange failed')
            entered, release = Event(), Event()
            def delayed_provider(*args, **kwargs):
                entered.set()
                if not release.wait(timeout=8):
                    raise RuntimeError('Fixture provider timeout')
                from app.corvus_gateway.steam_activity import _base
                return {**_base(now), 'schema': 'questlog.steam-activity.v2',
                    'minimum_poll_interval_seconds': 15}, 503
            snapshot = SimpleNamespace(steam_id=None, generation='isolated-generation', show_playing_status=True)
            with patch.object(activity, 'session', fixture_session), \
                    patch.object(shared, 'snapshot_in', return_value=snapshot), \
                    patch.object(shared, 'read', side_effect=delayed_provider):
                with ThreadPoolExecutor(max_workers=1) as pool:
                    pending = pool.submit(activity.read, {'token': fresh['access_token'],
                        'device_id': request['device_id'], 'audience': AUDIENCE}, '', opaque())
                    try:
                        if not entered.wait(timeout=8):
                            raise RuntimeError('Activity initial authorization failed')
                        result = invoke(service.revoke, {**revoke, 'token': fresh['refresh_token']})
                        if result[0] != 'ok':
                            raise RuntimeError('Revoke blocked during provider I/O')
                    finally:
                        release.set()
                    try:
                        pending.result(timeout=10)
                    except Denied as exc:
                        if exc.code != 'invalid_token':
                            raise
                    else:
                        raise RuntimeError('Activity returned evidence after revocation')
            receipt['v2_revoke_during_activity_io'] = 'no_evidence_returned_no_account_lock_across_io'
            with patch.object(shared, 'session', fixture_session):
                for namespace, limit, spacing in (('verify-http:', 6, 0), ('verify-upstream:', 2, 30)):
                    key = namespace + str(owner)
                    with shared.budget_lock(owner):
                        if shared.charge(key, limit, now, spacing):
                            raise RuntimeError('Fixture initial admission failed')
                        if spacing and shared.charge(key, limit, now + 29, spacing) == 0:
                            raise RuntimeError('Upstream minimum spacing not enforced')
                        for index in range(1, limit):
                            if shared.charge(key, limit, now + index * spacing, spacing):
                                raise RuntimeError('Fixture admission failed')
                        if shared.charge(key, limit, now + 30, spacing) == 0:
                            raise RuntimeError('Durable rolling limit not enforced')
            receipt['durable_http_and_upstream_limits'] = 'verified_innodb_rows'
        with engine.connect() as db:
            if legacy_fingerprint(db) != before:
                raise RuntimeError('Legacy credentials changed during verification; inspect concurrent activity')
            receipt['legacy_keys_unchanged'] = True
    finally:
        with engine.begin() as db:
            db.execute(delete(s.steam_budgets).where(s.steam_budgets.c.key.in_([
                digest('steam-budget:' + namespace + str(owner)) for namespace in ('verify-http:', 'verify-upstream:')])))
            ids = list(db.execute(select(s.grants.c.id).where(s.grants.c.owner_id == owner)).scalars())
            if ids:
                db.execute(delete(s.credentials).where(s.credentials.c.grant_id.in_(ids)))
            # Exact negative-owner cleanup only, never another user's records.
            for table in (s.audits, s.authorizations, s.grants, s.subjects):
                db.execute(delete(table).where(table.c.owner_id == owner))
        receipt['fixture_rows_removed'] = True
    return receipt
