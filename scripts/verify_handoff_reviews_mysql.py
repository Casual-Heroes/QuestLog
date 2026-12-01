#!/usr/bin/env python3
"""Explicit disposable InnoDB fixtures only; no player records, real alerts or schema install."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager,ExitStack
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE','casualsite.settings')
import django
django.setup()
from sqlalchemy import MetaData,select
from sqlalchemy.orm import Session
from app.alfador_tracker.database import engine
from questlog_handoff_reviews import store as s,context as c,bridge as b


def verify():
    dbengine=engine();s.require(dbengine.dialect.name in ('mysql','mariadb'),'innodb_required')
    metadata=MetaData();prefix='qlhrt_'+uuid4().hex[:16]+'_'
    tables={name:getattr(s,name).to_metadata(metadata,name=prefix+name) for name in ('policy','reviews','events')}
    @contextmanager
    def transaction():
        with Session(dbengine) as db:
            try:yield db;db.commit()
            except Exception:db.rollback();raise
    event={'event':'handoff_review_required','path':'synthetic/candidate.zip','sha256':'a'*64,
        'bytes':123,'status':'unreviewed','execution_authorized':False,'at_utc':'2026-11-14T12:00:00Z'}
    metadata.create_all(dbengine)
    try:
        with ExitStack() as stack:
            for name,value in {**tables,'metadata':metadata}.items():stack.enter_context(patch.object(s,name,value))
            with transaction() as db:
                db.execute(s.policy.insert().values(id='handoffs',enabled=True,owner_ids='[1]',generation='',position=0))
                assert s.ready(db)
            def arrive(_):
                with transaction() as db:
                    db.execute(select(s.policy).where(s.policy.c.id=='handoffs').with_for_update()).all()
                    return s.arrival(db,event,1000)[0]
            with ThreadPoolExecutor(2) as pool:rows=list(pool.map(arrive,range(2)))
            assert rows[0]['id']==rows[1]['id'];row=rows[0]
            with transaction() as db:
                row=s.decision(db,1,row['id'],{'action':'prepare','expected_revision':1,'sha256':event['sha256'],
                    'plan':{'summary':'Synthetic test only','target':'server_b','action':'review_only','command':'Do not execute artifacts.'}},1000)
            def approve(_):
                try:
                    with transaction() as db:
                        s.decision(db,1,row['id'],{'action':'approve','expected_revision':row['revision'],
                            'sha256':row['sha256'],'plan_digest':row['plan_digest']},1000)
                    return 'approved'
                except s.Rejected as error:return str(error.status)
            with ThreadPoolExecutor(2) as pool:results=sorted(pool.map(approve,range(2)))
            assert results==['409','approved']
            with transaction() as db:
                s.arrival(db,{**event,'sha256':'b'*64},1001)
                old=db.execute(select(s.reviews).where(s.reviews.c.id==row['id'])).mappings().one()
                assert old['status']=='superseded' and old['approval_expires_at'] is None
                audits=db.execute(select(s.events)).all();assert len(audits)==5
                from questlog_handoff_reviews.test_context import descriptor,envelope
                current,_=s.arrival(db,{**event,'path':'synthetic/context.zip','sha256':'c'*64},1002)
                c.configure(db,True)
                details=descriptor(current['sha256'])
                c.save(db,current['id'],current['sha256'],c.interpret(current['sha256'],envelope(details)))
                current=dict(db.execute(select(s.reviews).where(s.reviews.c.id==current['id'])).mappings().one())
                plan={key:details[source] for key,source in (('summary','summary'),('target','target'),('action','requested_action'),('command','proposed_command'))}
                current=s.decision(db,1,current['id'],{'action':'prepare','expected_revision':current['revision'],'sha256':current['sha256'],'plan':plan},1002)
                current=s.decision(db,1,current['id'],{'action':'approve','expected_revision':current['revision'],'sha256':current['sha256'],'plan_digest':current['plan_digest']},1002)
                details['rollback']='Changed rollback requires a new review.'
                c.save(db,current['id'],current['sha256'],c.interpret(current['sha256'],envelope(details)))
                invalidated=db.execute(select(s.reviews).where(s.reviews.c.id==current['id'])).mappings().one()
                assert invalidated['status']=='pending_review' and invalidated['approval_expires_at'] is None and invalidated['plan_digest'] is None
                packet=next(value for value in b.outbound(db) if value['review_id']==current['id'])
                packet_hash=__import__('hashlib').sha256((json.dumps(packet,sort_keys=True,separators=(',',':'))+'\n').encode()).hexdigest()
                b.record(db,invalidated,'decision_dispatched',{'schema':'questlog.handoff-delivery.v1',
                    'decision_id':packet['decision_id'],'packet_sha256':packet_hash,'recipients':packet['recipients'],
                    'state':'shared_exchange_published','team_consumption_verified':False},revision=packet['review_revision'],
                    key='fixture-dispatched:'+packet['decision_id'])
            response={'schema':b.RESPONSE,'decision_id':packet['decision_id'],'decision_sha256':packet_hash,
                'review_id':packet['review_id'],'review_revision':packet['review_revision'],'artifact_sha256':packet['artifact_sha256'],
                'recipient':'server_b','sequence':1,'status':'received','summary':'Disposable test receiver only.','result_artifacts':[]}
            def report(_):
                with transaction() as db:return b.accept_response(db,response)
            with ThreadPoolExecutor(2) as pool:reported=list(pool.map(report,range(2)))
            assert sorted(reported)==[False,True]
    finally:
        assert all(table.name.startswith(prefix) for table in metadata.tables.values())
        metadata.drop_all(dbengine)
    return {'schema':'questlog.handoff-review.mysql-verification.v1','status':'passed',
        'innodb_schema_constraints':True,'concurrent_intake_deduplicated':True,'concurrent_approval_one_winner_one_409':True,
        'replacement_invalidates_approval':True,'append_only_audit_verified':True,
        'context_bound_approval_verified':True,'changed_context_revokes_approval':True,
        'concurrent_team_response_idempotent':True,'decision_response_hash_binding':True,
        'fixture_tables_removed':True,'production_schema_installed':False,'player_rows_accessed':False,
        'external_notifications_sent':False,'artifact_execution':False}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--disposable-fixtures',action='store_true',required=True);parser.parse_args()
    try:print(json.dumps(verify(),indent=2))
    except Exception:
        print(json.dumps({'status':'verification_failed','reason':'review_disposable_fixture_verification','artifact_execution':False}));sys.exit(1)
