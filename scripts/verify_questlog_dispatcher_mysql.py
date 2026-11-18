#!/usr/bin/env python3
"""Dispatcher concurrency checks on random disposable InnoDB tables only."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, contextmanager
import json
import os
from pathlib import Path
import sys
from unittest.mock import patch
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
import django
django.setup()
from sqlalchemy import MetaData
from sqlalchemy.orm import Session
from app.alfador_tracker.database import engine
from questlog_handoff_reviews import store as h
from questlog_dispatcher import state as s, service as d, pilot, workflow, operator_wait,receipts


def verify():
    dbengine = engine()
    h.require(dbengine.dialect.name in ('mysql', 'mariadb'), 'innodb_required')
    metadata = MetaData()
    prefix = 'qldsp_' + uuid4().hex[:16] + '_'
    tables = {name: getattr(h, name).to_metadata(metadata, name=prefix + name)
              for name in ('policy', 'reviews', 'events')}

    @contextmanager
    def transaction():
        with Session(dbengine) as db:
            try:
                yield db
                db.commit()
            except Exception:
                db.rollback()
                raise

    worker = {'worker_id': str(uuid4()), 'device_id': str(uuid4()), 'team': 'server_b',
              'repository': 'synthetic/core', 'worktree': '/tmp/synthetic-core',
              'lock_id': str(uuid4()), 'chat_id': 'synthetic-core-chat',
              'public_key': 'a' * 64, 'allowed_actions': ['review', 'implement'],
              'recipes': {}, 'enabled': True, 'verification_sha256': 'b' * 64}
    definition = {'worker_id': worker['worker_id'], 'action': 'implement',
                  'artifact_sha256': 'c' * 64, 'instructions': 'Disposable fixture only.',
                  'checks': ['unit_checks'], 'dependencies': [], 'timeout_seconds': 300,
                  'recipe_id': None, 'recipe_sha256': None, 'deployment': None}

    def operation(name, payload=None, operation_id=None):
        with transaction() as db:
            return d.run(db, worker['worker_id'], name, operation_id or str(uuid4()), payload or {})

    def common(task):
        return {'task_id': task['id'], 'lease_id': task['lease_id'], 'fence': task['fence']}

    def pins(task):
        return {**common(task), **{key: task[key] for key in
                ('artifact_sha256', 'instructions_digest', 'binding_digest')}}

    metadata.create_all(dbengine)
    try:
        with ExitStack() as stack:
            for name, value in {**tables, 'metadata': metadata}.items():
                stack.enter_context(patch.object(h, name, value))
            stack.enter_context(patch.object(d, 'owner_active', return_value=True))
            with transaction() as db:
                db.execute(h.policy.insert().values(id='handoffs', enabled=True, owner_ids='[1]', generation='', position=0))
                assert h.ready(db)
                s.initialize(db)
            # The exact operator batch has one winner and a replay receipt; it
            # must not duplicate registrations or six tasks on a lost response.
            import time
            entries=[]
            for index,team in enumerate(('server_b','desktop','addon')):
                profile={**worker,'worker_id':str(uuid4()),'device_id':str(uuid4()),'team':team,
                    'worktree':'/tmp/fixture-pilot-'+team,'lock_id':str(uuid4()),'chat_id':'fixture-pilot-'+team,
                    'public_key':str(index+1)*64,'allowed_actions':['review'],'recipes':{},'verification_sha256':None}
                canary={**definition,'worker_id':profile['worker_id'],'action':'review','timeout_seconds':120}
                entries.append({'registration':profile,'evidence_archive_sha256':'e'*64,'tasks':[canary,dict(canary)]})
            now=int(time.time())
            plan={'schema':pilot.SCHEMA,'owner_id':1,'prepared_at':now,'expires_at':now+3600,'contract_digest':'f'*64,
                'source_manifest':{'questlog_dispatcher/pilot.py':'e'*64},'workers':entries}
            def apply_pilot(_):
                with transaction() as db:return pilot.apply(db,plan,'d'*64)
            with ThreadPoolExecutor(2) as pool:applied=list(pool.map(apply_pilot,range(2)))
            assert sum(bool(row.get('replayed')) for row in applied)==1
            with transaction() as db:
                assert len(s.all_latest(db,'dispatcher_worker'))==3
                assert len(s.all_latest(db,'dispatcher_task'))==6
                s.lock(db)
                s.bump(db, 'dispatcher_policy', s.policy(db), enabled=True)
                d.register(db, worker, 0)
                d.create(db, definition, 1)
                d.create(db, definition, 1)

            def claim(_):
                try:
                    return operation('claim')
                except h.Rejected as error:
                    return {'error': error.status}

            with ThreadPoolExecutor(2) as pool:
                claims = list(pool.map(claim, range(2)))
            assert sorted('claimed' if row.get('task') else str(row['error']) for row in claims) == ['409', 'claimed']
            task = next(row['task'] for row in claims if row.get('task'))
            task = operation('reserve_dispatch', pins(task))['task']
            task = operation('started', {**common(task), 'dispatch_id': task['dispatch_id'],
                                        'chat_id': task['chat_id'], 'turn_id': 'synthetic-turn'})['task']
            evidence = {'checks': {'unit_checks': 'passed'}, 'artifacts': [
                {'name': 'synthetic-receipt.json', 'sha256': 'd' * 64}], 'summary': 'Disposable tests only.'}
            body = {**common(task), 'status': 'completed', 'summary': 'Complete.', 'evidence': evidence}
            op_id = str(uuid4())
            with ThreadPoolExecutor(2) as pool:
                results = list(pool.map(lambda _: operation('report', body, op_id), range(2)))
            assert sum(bool(row.get('replayed')) for row in results) == 1
            assert all(row['task']['state'] == 'completed' for row in results)

            # A fresh DB session observes the durable second queued task.
            task = operation('claim')['task']
            with transaction() as db:
                d.cancel(db, task['id'], task['revision'], 1)
            try:
                operation('validate', pins(task))
                raise AssertionError('Revoked task validated')
            except h.Rejected as error:
                assert error.status in (403, 409)
            with transaction() as db:
                d.create(db, definition, 1)
            task = operation('claim')['task']
            task = operation('reserve_dispatch', pins(task))['task']
            with transaction() as db:
                s.bump(db, 'dispatcher_task', task, lease_expires_at=0)
                d.create(db, definition, 1)
            try:
                operation('claim')
                raise AssertionError('Uncertain dispatch rerun')
            except h.Rejected as error:
                assert error.status == 409
            # New proposal protocol uses the same InnoDB lock but a separate
            # operation namespace; duplicate delivery cannot create two requests.
            proposal_id=str(uuid4())
            proposal={'candidate':definition,'parent_task_id':None,'replaces_task_id':None}
            def propose(_):
                with transaction() as db:return workflow.run(db,worker['worker_id'],'propose',proposal_id,proposal)
            with ThreadPoolExecutor(2) as pool:proposals=list(pool.map(propose,range(2)))
            assert sum(bool(row.get('replayed')) for row in proposals)==1
            assert proposals[0]['proposal']['id']==proposals[1]['proposal']['id']
            candidate=proposals[0]['proposal'];assert candidate['state']=='pending_approval'
            # Concurrent human decisions have one winner; losing revision cannot
            # approve an already rejected request or manufacture a second grant.
            def decide(action):
                try:
                    with transaction() as db:
                        if action=='approve':value=workflow.approve(db,candidate['id'],candidate['revision'],1)
                        else:value=workflow.reject(db,candidate['id'],candidate['revision'],1,'Supply the missing verification.')
                        return value['state']
                except h.Rejected as error:return error.status
            with ThreadPoolExecutor(2) as pool:decisions=list(pool.map(decide,('approve','reject')))
            assert decisions.count(409)==1 and any(value in ('queued','cancelled') for value in decisions)
            # Explicit rejection then replacement is durable across sessions and
            # never inherits approval, including on a lost proposal response.
            with transaction() as db:
                rejected=workflow.pending(db,definition,1)
                workflow.reject(db,rejected['id'],rejected['revision'],1,'Use the revised test baseline.')
            with transaction() as db:
                feedback=workflow.run(db,worker['worker_id'],'feedback',str(uuid4()),{})
                assert any(item['task_id']==rejected['id'] and item['reason']=='Use the revised test baseline.' for item in feedback['feedback'])
                revision=workflow.run(db,worker['worker_id'],'propose',str(uuid4()),
                    {'candidate':definition,'parent_task_id':None,'replaces_task_id':rejected['id']})['proposal']
                assert revision['state']=='pending_approval' and revision['authorized_until'] is None
                assert workflow.metadata(db,rejected['id'])['replacement_task_id']==revision['id']
            # Real InnoDB protocol checks for native procedures, distinct from
            # chat turns. No installer or production record is used here.
            native={**worker,'worker_id':str(uuid4()),'device_id':str(uuid4()),'lock_id':str(uuid4()),
                'chat_id':'native-fixture-chat','worktree':'/tmp/native-procedure-fixture',
                'allowed_actions':['install'],'recipes':{'fixture-install':'a'*64}}
            # Use the canonical TaskInput deployment fields from existing tests.
            from questlog_dispatcher.tests import DispatcherTests
            fixture=DispatcherTests();fixture.worker=native
            install=fixture.assignment('install')
            install.update(recipe_id='fixture-install',recipe_sha256='a'*64)
            with transaction() as db:
                d.register(db,native,0)
                task=workflow.pending(db,install,1);workflow.approve(db,task['id'],task['revision'],1)
            def native_op(operation,payload,identity=None,protocol=False):
                with transaction() as db:
                    return (workflow.run if protocol else d.run)(db,native['worker_id'],operation,identity or str(uuid4()),payload)
            task=native_op('claim',{})['task'];task=native_op('reserve_dispatch',pins(task))['task']
            identity=str(uuid4());body={**common(task),'execution_id':identity}
            native_op('procedure_started',{**body,'recipe_sha256':'a'*64,'step_count':1},protocol=True)
            native_op('procedure_step',{**body,'index':0,'phase':'intent','receipt_sha256':None},protocol=True)
            ack_id=str(uuid4());ack={**body,'index':0,'phase':'verified','receipt_sha256':'b'*64}
            with ThreadPoolExecutor(2) as pool:
                acknowledgements=list(pool.map(lambda _:native_op('procedure_step',ack,ack_id,True),range(2)))
            assert sum(bool(row.get('replayed')) for row in acknowledgements)==1
            assert all(row['procedure']['verified_steps']==[0] for row in acknowledgements)
            final={'checks':{name:'passed' for name in install['checks']},
                'artifacts':[{'name':'native-fixture-result.json','sha256':'b'*64}],'summary':'Disposable native checks.'}
            completed=native_op('procedure_report',{**body,'status':'completed','summary':'Verified.', 'evidence':final},protocol=True)
            assert completed['execution_task']['turn_id'] is None and completed['execution_task']['state']=='completed'
            # A durable human wait owns the resource lock but carries no live
            # execution authority. Two concurrent human resumes have one winner.
            with transaction() as db:
                waiting_task=workflow.pending(db,install,1)
                workflow.approve(db,waiting_task['id'],waiting_task['revision'],1)
            task=native_op('claim',{})['task'];task=native_op('reserve_dispatch',pins(task))['task']
            execution=str(uuid4());body={**common(task),'execution_id':execution}
            native_op('procedure_started',{**body,'recipe_sha256':'a'*64,'step_count':1},protocol=True)
            wait_id=str(uuid4());wait_body={**body,'index':0,'step_sha256':'d'*64,'instructions':'Disposable operator test only.'}
            def wait_request(_):
                with transaction() as db:return operator_wait.run(db,native['worker_id'],'wait',wait_id,wait_body)
            with ThreadPoolExecutor(2) as pool:waits=list(pool.map(wait_request,range(2)))
            assert sum(bool(item.get('replayed')) for item in waits)==1
            with transaction() as db:
                waiting=s.latest(db,'dispatcher_task',task['id']);wait=operator_wait.get(db,task['id'])
                assert waiting['state']=='blocked' and waiting['lease_expires_at']==0
                d.recover(db,int(time.time())+31*86400)
                assert s.latest(db,'dispatcher_task',task['id'])['state']=='blocked'
            def resume_wait(_):
                try:
                    with transaction() as db:
                        return operator_wait.resume(db,task['id'],waiting['revision'],wait['revision'],1)['task']['state']
                except h.Rejected as error:return error.status
            with ThreadPoolExecutor(2) as pool:resumes=list(pool.map(resume_wait,range(2)))
            assert sorted(str(item) for item in resumes)==['409','running']
            with transaction() as db:
                current=s.latest(db,'dispatcher_task',task['id']);d.cancel(db,current['id'],current['revision'],1)
            try:
                with transaction() as db:operator_wait.run(db,native['worker_id'],'begin',str(uuid4()),body)
                raise AssertionError('Revoked operator command began')
            except h.Rejected:pass
            # Delivery is immutable own-task evidence, not an execution grant.
            # Concurrent duplicate receipt delivery must have exactly one insert.
            import hashlib
            value={'schema':'questlog.executor.result.v1','task_id':task['id'],'dispatch_id':task['dispatch_id'],
                'execution_id':execution,'chat_id':task['chat_id'],'turn_id':None,'action':'install',
                'checks':{name:'passed' for name in task['checks']},'step_receipts':[],
                'native_configuration_sha256':'e'*64,'artifact_sha256':task['artifact_sha256']}
            pin=hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':')).encode()).hexdigest()
            payload={'task_id':task['id'],'name':'executor-result-'+execution+'.json','sha256':pin,'receipt':value}
            def deliver_receipt(_):
                with transaction() as db:return receipts.run(db,native['worker_id'],'deliver',str(uuid4()),payload)
            with ThreadPoolExecutor(2) as pool:delivered=list(pool.map(deliver_receipt,range(2)))
            assert sum(item['replayed'] for item in delivered)==1
            assert all(not item['execution_authorized'] for item in delivered)
            with transaction() as db:
                assert s.latest(db,'dispatcher_task',task['id'])['authorized_until']==0
                assert len(receipts.metadata(db,task['id']))==1
    finally:
        assert all(table.name.startswith(prefix) for table in metadata.tables.values())
        metadata.drop_all(dbengine)
    return {'schema': 'questlog.dispatcher.mysql-verification.v1', 'status': 'passed',
            'atomic_claim_one_winner': True, 'duplicate_completion_idempotent': True,
            'restart_recovery_new_db_session': True, 'revoke_before_validation': True,
            'uncertain_dispatch_not_repeated': True, 'fixture_tables_removed': True,
            'pilot_batch_concurrent_replay_idempotent':True,'pilot_exact_three_workers_six_readonly_tasks':True,
            'workflow_duplicate_proposal_idempotent':True,'workflow_concurrent_approve_reject_one_winner':True,
            'workflow_reject_reason_and_unapproved_revision_durable':True,
            'native_procedure_concurrent_receipt_idempotent':True,'native_completion_without_fake_chat_turn':True,
            'operator_wait_duplicate_delivery_idempotent':True,'operator_resume_concurrent_one_winner':True,
            'operator_wait_month_recovery_preserved':True,'operator_revoke_before_begin_denied':True,
            'signed_receipt_duplicate_concurrent_one_insert':True,'late_receipt_never_restores_authority':True,
            'production_dispatcher_initialized': False, 'player_rows_accessed': False,
            'remote_chat_execution': False}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--disposable-fixtures', action='store_true', required=True)
    parser.parse_args()
    try:
        print(json.dumps(verify(), indent=2))
    except Exception:
        print(json.dumps({'status': 'verification_failed', 'reason': 'review_disposable_fixture_checks',
                          'production_dispatcher_initialized': False}))
        sys.exit(1)
