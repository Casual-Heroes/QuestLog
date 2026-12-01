"""Real InnoDB races on isolated negative-owner fixtures, never real users.

Fake account/policy resolution is process-local. Generated fixture credentials
cannot authenticate to production because no such web_users accounts exist.
Only test-owned rows in the new tables are removed, even on verification error.
"""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from unittest.mock import patch
import secrets
import time

from sqlalchemy import select, insert, delete
from sqlalchemy.orm import Session
from . import schema as s, service
from .operations import legacy_fingerprint
from .protocol import CLIENT, SCOPES, opaque, challenge, TrackerError, purpose_hash


def verify(engine):
    if engine.dialect.name!='mysql':raise RuntimeError('Real MySQL/MariaDB is required')
    owner=-(int.from_bytes(secrets.token_bytes(6),'big')+1)
    now=int(time.time());before=None
    result={'schema':'questlog.alfador-tracker.mysql-verification.v1','backend':'mysql',
            'synthetic_accounts_only':True,'tokens_emitted':False}
    def account(db,value,lock=False):
        if value!=owner:raise RuntimeError('Unexpected verification owner')
        q=select(s.subjects.c.id).where(s.subjects.c.owner_id==owner)
        if lock:q=q.with_for_update()
        if not db.execute(q).first():raise RuntimeError('Missing verification lock row')
        return {'id':owner,'username':'Isolated verification fixture'}
    def policy(db,**kwargs):
        if kwargs.get('owner',owner)!=owner:raise RuntimeError('Unexpected verification owner')
        return {'enabled':True,'scopes':' '.join(SCOPES),'owners':[owner],'minimum_version':'1.0.15'}
    def code():
        verifier=secrets.token_urlsafe(32);state=secrets.token_urlsafe(32)
        data=dict(response_type='code',client_id=CLIENT,redirect_uri='http://127.0.0.1:49152/alfador-tracker/callback',
            scope=' '.join(SCOPES),state=state,code_challenge=challenge(verifier),code_challenge_method='S256',
            app_version='1.0.15',protocol_version='1')
        with Session(engine) as db,db.begin():
            txn=service.begin_authorization(db,data,'fixture-browser',owner=owner,now=now)
            _,reply=service.consent(db,txn,'fixture-browser',owner,'approve',data['scope'],now=now)
        return dict(client_id=CLIENT,code=reply['code'],state=state,code_verifier=verifier,
            redirect_uri=data['redirect_uri'],installation_id=opaque(),device_name='Isolated fixture')
    def call(operation,data):
        with Session(engine) as db:
            try:
                reply=operation(db,data,app_version='1.0.15',protocol_version='1',now=now)
                db.commit();return ('ok',reply)
            except TrackerError as exc:
                if exc.persist:db.commit()
                else:db.rollback()
                return (exc.code,None)
    try:
        with engine.begin() as db:
            before=legacy_fingerprint(db)
            db.execute(insert(s.subjects).values(id=opaque(),owner_id=owner))
        with patch.object(service,'account',side_effect=account),patch.object(service,'policy',side_effect=policy):
            data=code()
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures=[pool.submit(call,service.exchange,data) for _ in range(2)]
                replies=[f.result(timeout=15) for f in futures]
            if sorted(r[0] for r in replies)!=['invalid_grant','ok']:raise RuntimeError('Code replay race failed')
            token=next(r[1] for r in replies if r[0]=='ok')
            result['simultaneous_code_exchange']='exactly_one_success'
            data={'client_id':CLIENT,'refresh_token':token['refresh_token']}
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures=[pool.submit(call,service.refresh,data) for _ in range(2)]
                replies=[f.result(timeout=15) for f in futures]
            if sorted(r[0] for r in replies)!=['invalid_grant','ok']:raise RuntimeError('Refresh replay race failed')
            replacement=next(r[1] for r in replies if r[0]=='ok')
            with Session(engine) as db:
                try:service.authenticate(db,replacement['access_token'],SCOPES[0],'1.0.15','1',now=now)
                except TrackerError:result['refresh_reuse']='family_revoked'
                else:raise RuntimeError('Refresh reuse left active authority')
            fresh=call(service.exchange,code())[1]
            entered,proceed=Event(),Event()
            def read_during_revoke():
                with Session(engine) as db:
                    service.authenticate(db,fresh['access_token'],SCOPES[0],'1.0.15','1',now=now)
                    entered.set()
                    if not proceed.wait(10):raise RuntimeError('Verification barrier timed out')
                    try:service.authenticate(db,fresh['access_token'],SCOPES[0],'1.0.15','1',now=now,final=True)
                    except TrackerError:return 'denied_before_response'
                    raise RuntimeError('Revoked request passed final authorization')
            with ThreadPoolExecutor(max_workers=1) as pool:
                future=pool.submit(read_during_revoke)
                if not entered.wait(10):raise RuntimeError('Verification reader did not start')
                with Session(engine) as db,db.begin():
                    service.revoke(db,{'client_id':CLIENT,'token':fresh['refresh_token']},now=now)
                proceed.set()
                result['revoke_during_read']=future.result(timeout=15)
        with engine.connect() as db:
            result['legacy_keys_unchanged']=legacy_fingerprint(db)==before
        if not result['legacy_keys_unchanged']:raise RuntimeError('Legacy state changed during verification')
    finally:
        with engine.begin() as db:
            ids=select(s.grants.c.id).where(s.grants.c.owner_id==owner)
            grant_ids=list(db.execute(ids).scalars())
            keys=[purpose_hash('rate','refresh-grant:'+value) for value in grant_ids]
            if keys:db.execute(delete(s.rates).where(s.rates.c.key.in_(keys)))
            db.execute(delete(s.credentials).where(s.credentials.c.grant_id.in_(ids)))
            for table in (s.audits,s.authorizations,s.resources,s.grants,s.subjects):
                db.execute(delete(table).where(table.c.owner_id==owner))
        result['fixture_rows_removed']=True
    return result
