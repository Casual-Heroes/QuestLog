"""Opt-in disposable InnoDB admission tests. Never mutates installed tables.

Caller explicitly supplies an engine. Uses uniquely prefixed fixture tables,
synthetic negative owners and mocked auth/native evidence in one isolated process.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack,contextmanager
import secrets
from threading import Barrier
import time
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import insert,select,update
from sqlalchemy.orm import Session

from app.alfador_ai import mysql_research_verification as existing
from app.alfador_ai import research_broker as broker,research_adapters as adapters,research_policy,schema as auth
from app.alfador_ai.protocol import Denied,opaque
from . import admission,schema


def verify(engine):
    if engine.dialect.name not in ('mysql','mariadb'):raise RuntimeError('innodb_fixture_engine_required')
    prefix='ql_airv_'+secrets.token_hex(8);tables=existing._tables(prefix)
    starts=schema.starts.to_metadata(tables.metadata,name=prefix+'_public_starts')
    created=[];owner=-secrets.randbelow(1000000000)-1;other=owner-1;now=int(time.time())
    subjects={owner:opaque(),other:opaque()}
    grant_a,grant_b,grant_c=opaque(),opaque(),opaque()
    @contextmanager
    def session():
        with Session(engine) as db:
            try:yield db;db.commit()
            except Exception:db.rollback();raise
    def authorize(db,envelope,when):
        if set(envelope)!={'fixture_owner','fixture_grant'} or envelope['fixture_owner'] not in subjects:
            raise RuntimeError('unexpected_fixture_authority')
        uid=envelope['fixture_owner']
        state=db.execute(select(tables.context.c.revision).where(tables.context.c.owner_id==uid).with_for_update()).scalar_one()
        if state!='active':raise Denied('invalid_token',401)
        return uid,{'subject_id':subjects[uid],'grant_id':envelope['fixture_grant'],'device_id':'synthetic-device'}
    def release(db,game):
        if game not in {'elden_ring','err'}:raise RuntimeError('unexpected_fixture_game')
        return {'game':game,'version':'fixture','data_digest':'a'*64,'calculator_digest':'b'*64,'binding_digest':'c'*64}
    envelope={'fixture_owner':owner,'fixture_grant':grant_a}
    def begin(request,authz=None):
        with session() as db:return admission.begin(db,authz or envelope,request,now)
    try:
        for table in tables.metadata.sorted_tables:
            table.create(engine,checkfirst=False);created.append(table)
        with session() as db:
            for uid,subject in subjects.items():
                db.execute(insert(tables.subjects).values(id=subject,owner_id=uid))
                db.execute(insert(tables.context).values(owner_id=uid,revision='active'))
            for identity in (grant_a,grant_b,grant_c):
                db.execute(insert(tables.grants).values(id=identity,owner_id=owner,device_id='synthetic-device',
                    scopes='ai:conversation ai:research',consent_version='alfador-ai-connect-v3',created_at=now,
                    absolute_expires_at=now+1800,idle_expires_at=now+1800))
        with ExitStack() as patches:
            for name in ('sessions','slots'):
                patches.enter_context(patch.object(broker.s,name,getattr(tables,name)))
            patches.enter_context(patch.object(auth,'subjects',tables.subjects))
            patches.enter_context(patch.object(auth,'grants',tables.grants))
            patches.enter_context(patch.object(auth,'audits',tables.audits))
            patches.enter_context(patch.object(schema,'starts',starts))
            patches.enter_context(patch.object(broker,'authorize',side_effect=authorize))
            patches.enter_context(patch.object(admission,'configuration',return_value={'enabled':True,'owner_ids':[owner,other]}))
            patches.enter_context(patch.object(admission.service,'rate'))
            patches.enter_context(patch.object(adapters,'release',side_effect=release))
            patches.enter_context(patch.object(adapters,'user',return_value=SimpleNamespace(id=owner)))
            patches.enter_context(patch.object(adapters,'matrix',return_value={}))
            patches.enter_context(patch.object(research_policy,'PILOT_GAMES',frozenset({'elden_ring','err'})))
            request={'game':'err','request_key':str(uuid4())};barrier=Barrier(2)
            def competing():barrier.wait(timeout=5);return begin(request)
            with ThreadPoolExecutor(max_workers=2) as executor:
                futures=[executor.submit(competing) for _ in range(2)]
                results=[future.result(timeout=10) for future in futures]
            if results[0]['session_id']!=results[1]['session_id']:raise RuntimeError('concurrent_replay_created_two_sessions')
            replay=begin(request)
            if replay!=results[0]:raise RuntimeError('replay_changed_receipt')
            try:begin({**request,'game':'elden_ring'})
            except Denied as error:
                if error.code!='idempotency_conflict':raise
            else:raise RuntimeError('request_key_conflict_not_denied')
            same=begin({'game':'err','request_key':str(uuid4())})
            if same['session_id']!=replay['session_id']:raise RuntimeError('public_reuse_reset_session')
            with session() as db:
                private=broker.begin(db,envelope,{'game':'err','mode':'selected','request_key':str(uuid4())},now)
            if private['status']!='pending':raise RuntimeError('private_auto_approval')
            begin({'game':'err','request_key':str(uuid4())})
            with session() as db:
                if db.execute(select(tables.slots.c.session_id).where(tables.slots.c.owner_id==owner)).scalar_one()!=private['session_id']:
                    raise RuntimeError('public_replaced_private_slot')
            begin({'game':'err','request_key':str(uuid4())},{'fixture_owner':owner,'fixture_grant':grant_b})
            try:begin({'game':'err','request_key':str(uuid4())},{'fixture_owner':owner,'fixture_grant':grant_c})
            except Denied as error:
                if error.code!='public_session_capacity_exhausted':raise
            else:raise RuntimeError('owner_public_capacity_not_bounded')
            foreign={'fixture_owner':other,'fixture_grant':opaque()}
            with session() as db:
                uid,receipt=authorize(db,foreign,now)
                try:broker.row_for(db,uid,receipt,replay['session_id'])
                except Denied as error:
                    if error.code!='not_found':raise
                else:raise RuntimeError('cross_owner_session_read')
            with session() as db:db.execute(update(tables.context).where(tables.context.c.owner_id==owner).values(revision='revoked'))
            try:begin({'game':'err','request_key':str(uuid4())})
            except Denied as error:
                if error.code!='invalid_token':raise
            else:raise RuntimeError('revoked_authority_started_session')
        result={'status':'passed','concurrent_same_key_one_session':True,'replay_and_conflict':True,
            'public_session_reuse':True,'private_review_and_slot_preserved':True,'owner_capacity_enforced':True,
            'cross_owner_denied':True,'revoked_authority_denied':True,'production_records_changed':False,
            'real_native_calculations_or_transport_tested':False}
    finally:existing._cleanup(engine,created)
    return {**result,'disposable_fixture_tables_removed':True}
