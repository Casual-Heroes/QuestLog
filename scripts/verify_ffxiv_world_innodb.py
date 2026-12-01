#!/usr/bin/env python3
"""Opt-in disposable InnoDB + two-worker HTTP cancellation fixture. Never uses player rows.

Authority is synthetic and isolated in one random-named table. Real independent
v3 authentication is covered separately by test_broker. No production TLS claim.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager,ExitStack
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import sys
import threading
import time
from unittest.mock import patch
from uuid import uuid4
from wsgiref.simple_server import make_server,WSGIRequestHandler
from socketserver import ThreadingMixIn
from wsgiref.simple_server import WSGIServer

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
import django
django.setup()
from sqlalchemy import MetaData,Table,Column,String,Boolean,BigInteger,select,update
from sqlalchemy.orm import Session
from app.alfador_tracker.database import engine
from app.alfador_ai.protocol import Denied
from questlog_ffxiv_world import broker as b,broker_schema as s,broker_wsgi as w


def verify():
    dbengine=engine()
    if dbengine.dialect.name not in ('mysql','mariadb'):raise RuntimeError('innodb_required')
    prefix='qlfwtest_'+uuid4().hex[:16]+'_'
    metadata=MetaData()
    copies={name:getattr(s,name).to_metadata(metadata,name=prefix+name) for name in ('policy','sessions','calls')}
    authority=Table(prefix+'authority',metadata,Column('id',String(20),primary_key=True),
        Column('enabled',Boolean,nullable=False),Column('revision',BigInteger,nullable=False),
        mysql_engine='InnoDB',mysql_charset='utf8mb4',mysql_collate='utf8mb4_bin')
    @contextmanager
    def transaction():
        with Session(dbengine) as db:
            try:yield db;db.commit()
            except Exception:db.rollback();raise
    now=int(time.time());auth={'token':''.join(['A']*43),'device_id':'synthetic','audience':'alfador.core.ai.v1'}
    receipt={'grant_id':'G'*43,'subject_id':'S'*43,'device_id':'synthetic','expires_at':now+600}
    document={'fixture':'public-static-only'};digest=b.release.fingerprint(document)
    def authorize(db,envelope,current):
        row=db.execute(select(authority).where(authority.c.id=='authority').with_for_update()).mappings().one()
        if not row['enabled'] or envelope!=auth:raise Denied('invalid_grant',403)
        return 1,receipt
    def context(db,owner,row=None):
        state=db.execute(select(authority.c.revision).where(authority.c.id=='authority')).scalar_one()
        if state!=1:raise Denied('release_changed',409)
        return document,None
    def read(_catalog,_query):return {'fixture':'public reference'}
    def begin(request_key=None):
        with transaction() as db:return b.start(db,auth,{'request_key':request_key or str(uuid4()),'expected_release':digest})
    def request(started):return {'session_id':started['session_id'],'request_key':str(uuid4()),
        'release_digest':digest,'query':{'operation':'record','kind':'quest','row_id':1}}
    def reset():
        with transaction() as db:
            db.execute(copies['calls'].delete());db.execute(copies['sessions'].delete())
            db.execute(update(authority).values(enabled=True,revision=1))
    checks={};servers=[]
    metadata.create_all(dbengine)
    try:
        with transaction() as db:db.execute(authority.insert().values(id='authority',enabled=True,revision=1))
        with ExitStack() as stack:
            for name,value in {**copies,'metadata':metadata}.items():stack.enter_context(patch.object(s,name,value))
            # ready checks only the three ledger tables, not the fixture authority table.
            stack.enter_context(patch.object(b,'session',transaction));stack.enter_context(patch.object(w,'session',transaction))
            stack.enter_context(patch.object(b,'authorize',side_effect=authorize));stack.enter_context(patch.object(b,'context',side_effect=context))
            stack.enter_context(patch.object(b.identity,'rate'));stack.enter_context(patch.object(b.identity,'audit'))
            stack.enter_context(patch.object(b,'read_reference',side_effect=read))
            with transaction() as db:assert s.ready(db)
            checks['innodb_schema_constraints_and_collation']=True
            key=str(uuid4())
            with ThreadPoolExecutor(2) as workers:results=list(workers.map(lambda _:begin(key),range(2)))
            assert results[0]['session_id']==results[1]['session_id'];checks['simultaneous_start_single_session']=True
            started=results[0];req=request(started);first=b.execute(auth,req)
            assert first==b.execute(auth,req);checks['replay_same_receipt']=True
            entered=threading.Event();finish=threading.Event()
            def blocked(*args):entered.set();assert finish.wait(2);return read(*args)
            with patch.object(b,'read_reference',side_effect=blocked),ThreadPoolExecutor(1) as worker:
                future=worker.submit(b.execute,auth,request(started));assert entered.wait(2)
                try:b.execute(auth,request(started));raise AssertionError('concurrent execution accepted')
                except Denied as error:assert error.code=='session_busy'
                finish.set();future.result()
            checks['concurrent_call_one_winner']=True
            for action in ('end','revoke','release'):
                reset();started=begin();entered.clear();finish.clear()
                with patch.object(b,'read_reference',side_effect=blocked),ThreadPoolExecutor(1) as worker:
                    future=worker.submit(b.execute,auth,request(started));assert entered.wait(2)
                    with transaction() as db:
                        if action=='end':b.status_or_end(db,auth,{'session_id':started['session_id']},True)
                        else:db.execute(update(authority).values(**({'enabled':False} if action=='revoke' else {'revision':2})))
                    finish.set()
                    try:future.result();raise AssertionError('late result released')
                    except Denied:pass
                with transaction() as db:assert db.execute(select(copies['calls'].c.reply_json)).scalar_one() is None
                checks[action+'_during_execution_no_result']=True
            # Exercise actual HTTP requests through the production WSGI applications.
            # Loopback fixture substitutes only the already separately tested TLS verifier.
            class Quiet(WSGIRequestHandler):
                def log_message(self,*args):pass
            class Threaded(ThreadingMixIn,WSGIServer):daemon_threads=True
            pool=threading.BoundedSemaphore(2);both=threading.Event();count=[0];lock=threading.Lock()
            def delayed(*args):
                with lock:
                    count[0]+=1
                    if count[0]==2:both.set()
                assert finish.wait(2)
                return read(*args)
            def execute_app(environ,start_response):
                with pool:return w.application(environ,start_response)
            for app in (execute_app,w.control_application):
                server=make_server('127.0.0.1',0,app,server_class=Threaded,handler_class=Quiet)
                servers.append(server);threading.Thread(target=server.serve_forever,daemon=True).start()
            def http(index,path,data):
                connection=HTTPConnection('127.0.0.1',servers[index].server_port,timeout=4)
                try:
                    connection.request('POST',b.ROOT+path+'/',json.dumps({'authorization':auth,'request':data}),{'Content-Type':'application/json'})
                    response=connection.getresponse();raw=response.read();return response.status,json.loads(raw)
                finally:connection.close()
            reset();one=begin();two=begin();finish.clear()
            with patch.object(w,'verify_workload'),patch.object(b,'read_reference',side_effect=delayed),ThreadPoolExecutor(2) as worker:
                futures=[worker.submit(http,0,'execute',request(value)) for value in (one,two)]
                assert both.wait(2)
                began=time.monotonic();status,_=http(1,'end',{'session_id':one['session_id']})
                assert status==200 and time.monotonic()-began<1
                finish.set();responses=[future.result()[0] for future in futures]
                assert sorted(responses)==[200,409]
            checks['http_end_while_two_read_slots_busy']=True
            reset()
            with transaction() as db:b.prune(db,now+86401)
            checks['innodb_retention_queries']=True
    finally:
        for server in servers:server.shutdown();server.server_close()
        # Only random exact fixture names created by this invocation may be dropped.
        assert all(table.name.startswith(prefix) for table in metadata.tables.values())
        metadata.drop_all(dbengine)
    return {'schema':'questlog.ffxiv-world-innodb-receipt.v1','status':'passed','checks':checks,
        'fixture_tables_removed':True,'player_rows_accessed':False,'production_schema_installed':False,
        'production_mtls_verified':False,'authority':'isolated_synthetic; actual v3 grants separately unit-tested'}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--disposable-fixtures',action='store_true',required=True)
    parser.parse_args()
    try:print(json.dumps(verify(),indent=2))
    except Exception:
        print(json.dumps({'status':'verification_failed','production_schema_installed':False,'reason':'review_disposable_fixture_tests'}));sys.exit(1)
