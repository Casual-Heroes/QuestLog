"""Real InnoDB enrollment races; isolated negative-owner metadata only.

No player Journey, account, policy, credential or legacy-key mutation. Account,
policy and parent adapters below are process-local disposable fixtures. The
actual enrollment/grant SQL, uniqueness and transaction code remain in use.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4
import json
import secrets
import time

from sqlalchemy import select, insert, delete, update, event
from sqlalchemy.orm import Session

from . import enrollment as core, enrollment_schema as e, schema as s, service
from .operations import legacy_fingerprint
from .protocol import CLIENT, AUDIENCE, SCOPES, ENROLLMENT_SCOPE, TrackerError, opaque


def verify(engine):
    if engine.dialect.name not in ('mysql', 'mariadb'):
        raise RuntimeError('Real MySQL/InnoDB required')
    owner = -(int.from_bytes(secrets.token_bytes(6), 'big')+1)
    grant_id = opaque()
    now = int(time.time())
    allowed = SCOPES[2]+' '+ENROLLMENT_SCOPE
    release = {'game':'err','version':'synthetic-mysql-fixture','sha256':'0'*64}
    parents = {}
    principal = service.Principal(owner, grant_id, frozenset(allowed.split()), 'Isolated enrollment fixture', '1.0.23')
    before = None

    def account(db, value, **kwargs):
        if value!=owner:
            raise RuntimeError('Unexpected fixture owner')
        if not db.execute(select(s.subjects.c.id).where(s.subjects.c.owner_id==owner)).first():
            raise RuntimeError('Missing fixture account mutex')
        return {'id':owner,'username':'Isolated enrollment fixture'}

    def policy(db, **kwargs):
        if kwargs.get('owner', owner)!=owner:
            raise RuntimeError('Unexpected fixture policy owner')
        return {'enabled':True,'scopes':allowed,'owners':[owner],'minimum_version':'1.0.15'}

    def owned(db, value, public):
        if value!=owner or public not in parents:
            raise TrackerError('not_found', status=404)
        db.execute(select(s.subjects.c.id).where(s.subjects.c.owner_id==owner).with_for_update()).one()
        return parents[public]

    def email_query(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith('SELECT email_verified FROM web_users WHERE id='):
            if tuple(parameters)!=(owner,):
                raise RuntimeError('Verification attempted a real account query')
            return 'SELECT 1 FROM web_alfador_tracker_subjects WHERE owner_id=%s', parameters
        return statement, parameters

    def approved(slot):
        public = opaque()
        parents[public] = dict(id=owner-slot, user_id=owner, game='elden_ring', game_mode='err',
            build_name='Isolated enrollment fixture', ended_at=None, is_hardcore=0, is_archived=0)
        data = dict(journey_id=public, game='err', release=release, save_identity=f'{slot:064x}',
            character_identity=f'{slot:032x}', save_slot=0, existing_lock_commitment='1'*64,
            character_label='Synthetic character', preserve_existing_locks=True)
        with Session(engine) as db, db.begin():
            request = core.begin(db, principal, data, str(uuid4()), now=now)
            core.review(db, owner, request['id'], 'approve', now=now)
            result = core.get(db, principal, request['id'], now=now)
        return request, {'approval_permit':result['approval_permit'],
            'existing_lock_commitment':'1'*64,'preserved_existing_locks':True}

    def consume(request, data, key, barrier=None):
        if barrier:
            barrier.wait(timeout=10)
        with Session(engine) as db:
            try:
                result = core.consume(db, principal, request['id'], data, key, now=now)
                db.commit()
                return 'ok', result['id']
            except TrackerError as exc:
                db.rollback()
                return exc.code, None

    result = {'schema':'questlog.tracker-enrollment.mysql-acceptance.v1',
        'synthetic_negative_owner_only':True, 'production_journeys_changed':False,
        'registration_changed':False,'credentials_issued':False,'services_restarted':False,
        'account_and_parent_authorization':'process_local_fixtures_not_live_owner_acceptance'}
    event.listen(engine, 'before_cursor_execute', email_query, retval=True)
    try:
        with Session(engine) as db, db.begin():
            if not core.ready(db):
                raise RuntimeError('Enrollment schema not ready')
            before = legacy_fingerprint(db)
            db.execute(insert(s.subjects).values(id=opaque(),owner_id=owner))
            db.execute(insert(s.grants).values(id=grant_id, owner_id=owner, client_id=CLIENT,
                audience=AUDIENCE, installation_id=opaque(), device_name='Isolated MySQL fixture',
                scopes=allowed, created_at=now, idle_expires_at=now+600,
                absolute_expires_at=now+600, revoked_at=None))
        with patch.object(service,'account',side_effect=account), patch.object(service,'policy',side_effect=policy), \
             patch.object(core,'_owned',side_effect=owned), patch.object(core,'release',return_value=release):
            request, data = approved(1)
            barrier = Barrier(2)
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(consume, request, data, str(uuid4()), barrier) for _ in range(2)]
                answers = [f.result(timeout=20) for f in futures]
            if sorted(row[0] for row in answers)!=['already_consumed','ok']:
                raise RuntimeError('Competing consume did not produce one winner and one conflict')
            result['competing_consume']='one_binding_one_success_one_conflict'

            request, data = approved(2)
            key = str(uuid4()); barrier = Barrier(2)
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(consume, request, data, key, barrier) for _ in range(2)]
                answers = [f.result(timeout=20) for f in futures]
            if any(row[0]!='ok' for row in answers) or answers[0][1]!=answers[1][1]:
                raise RuntimeError('Identical concurrent consume did not reconcile to one receipt')
            result['identical_concurrent_replay']='same_receipt_one_binding'

            request, data = approved(3)
            with Session(engine) as db:
                core.consume(db, principal, request['id'], data, str(uuid4()), now=now)
                db.rollback()
            with Session(engine) as db:
                binding = db.execute(select(e.bindings.c.id).where(e.bindings.c.owner_id==owner,
                    e.bindings.c.request_id==request['id'])).first()
                state = db.execute(select(e.requests.c.status).where(e.requests.c.id==request['id'],
                    e.requests.c.owner_id==owner)).scalar_one()
            if binding or state!='approved':
                raise RuntimeError('Rollback left a partial enrollment')
            result['transaction_rollback']='no_binding_approval_unconsumed'

            request, data = approved(4)
            with engine.begin() as db:
                db.execute(update(s.grants).where(s.grants.c.id==grant_id,s.grants.c.owner_id==owner).values(
                    revoked_at=now,revocation_reason='isolated_verification'))
            if consume(request,data,str(uuid4()))[0]!='invalid_token':
                raise RuntimeError('Revoked grant consumed approval')
            result['revocation_before_consume']='denied_no_binding'
        with engine.connect() as db:
            result['legacy_keys_unchanged']=legacy_fingerprint(db)==before
        if not result['legacy_keys_unchanged']:
            raise RuntimeError('Concurrent legacy-key changes detected')
    finally:
        event.remove(engine,'before_cursor_execute',email_query)
        # Exact negative fixture owner only. Never enumerate/delete real owners.
        with engine.begin() as db:
            db.execute(delete(e.bindings).where(e.bindings.c.owner_id==owner))
            db.execute(delete(e.requests).where(e.requests.c.owner_id==owner))
            db.execute(delete(s.grants).where(s.grants.c.id==grant_id,s.grants.c.owner_id==owner))
            db.execute(delete(s.subjects).where(s.subjects.c.owner_id==owner))
    with engine.connect() as db:
        result['fixture_cleanup_verified']=not any(db.execute(select(table.c.id).where(table.c.owner_id==owner)).first()
            for table in (e.bindings,e.requests,s.grants,s.subjects))
    if not result['fixture_cleanup_verified']:
        raise RuntimeError('Fixture cleanup incomplete')
    result['status']='passed'
    return result
