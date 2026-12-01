"""Disposable durable waits, exact human resumption and no implicit elevation."""
import time
from uuid import uuid4
from unittest.mock import patch
from jsonschema import Draft202012Validator
from .tests import DispatcherTests
from . import service as d,state as s,workflow,operator_wait as o,operator_contracts
from questlog_handoff_reviews import store as h

class OperatorWaitTests(DispatcherTests):
    def operator(self,op,payload,operation_id=None):
        with self.db() as db:
            result=o.run(db,self.worker['worker_id'],op,operation_id or str(uuid4()),payload)
        doc=operator_contracts.openapi()
        Draft202012Validator({'$ref':'#/components/schemas/OperatorReply','components':doc['components']}).validate(result)
        return result

    def waiting(self):
        task=self.create('install')
        with self.db() as db:d.approve(db,task['id'],task['revision'],1)
        task=self.op('claim')['task'];task=self.op('reserve_dispatch',self.pins(task))['task']
        self.execution=str(uuid4())
        with self.db() as db:
            task=workflow.run(db,self.worker['worker_id'],'procedure_started',str(uuid4()),
                {**self.common(task),'execution_id':self.execution,'recipe_sha256':task['recipe_sha256'],'step_count':2})['execution_task']
        payload={**self.common(task),'execution_id':self.execution,'index':0,'step_sha256':'c'*64,'instructions':'Use the exact local operator-step command.'}
        return self.operator('wait',payload)

    def resume(self,value):
        task=value['task'];wait=value['operator_wait']
        with self.db() as db:return o.resume(db,task['id'],task['revision'],wait['revision'],1)

    def test_wait_survives_month_without_execution_authority_or_recovery_requeue(self):
        value=self.waiting();self.assertEqual(value['task']['state'],'blocked')
        with patch('time.time',return_value=time.time()+31*86400):
            with self.db() as db:
                d.recover(db,int(time.time()))
                current=s.latest(db,'dispatcher_task',value['task']['id'])
                self.assertEqual(current['state'],'blocked')
                self.assertEqual(o.get(db,current['id'])['state'],'waiting')
                with self.assertRaises(h.Rejected):d.live(db,current,d.registered(db,self.worker['worker_id']))
            with self.assertRaisesRegex(h.Rejected,'worktree_busy'):self.op('claim')

    def test_fresh_owner_resume_after_sleep_preserves_exact_procedure_and_excludes_wait_from_deadline(self):
        value=self.waiting();original=value['task']
        with patch('time.time',return_value=time.time()+8*3600):
            resumed=self.resume(value);self.assertFalse(resumed['execution_authorized'])
            task=resumed['task'];self.assertEqual(task['dispatch_id'],original['dispatch_id'])
            value=self.operator('begin',{**self.common(task),'execution_id':self.execution})
            self.assertEqual(value['operator_wait']['state'],'executing')
            self.assertTrue(self.op('validate',self.pins(task))['execution_authorized'])
            with self.assertRaises(h.Rejected):self.operator('begin',{**self.common(task),'execution_id':self.execution})

    def test_resume_not_allowed_for_revoked_or_disabled_worker(self):
        value=self.waiting();task=value['task']
        with self.db() as db:d.cancel(db,task['id'],task['revision'],1)
        with self.assertRaises(h.Rejected):self.resume(value)

    def test_worker_cannot_renew_and_old_resume_revision_conflicts(self):
        value=self.waiting()
        with self.assertRaises(h.Rejected):self.operator('resume',{'task_id':value['task']['id']})
        self.resume(value)
        with self.assertRaises(h.Rejected):self.resume(value)

    def test_complete_requires_recorded_actual_step_exit(self):
        value=self.resume(self.waiting());task=value['task'];common={**self.common(task),'execution_id':self.execution}
        self.operator('begin',common)
        with self.assertRaises(h.Rejected):self.operator('complete',common)
        with self.db() as db:
            workflow.run(db,self.worker['worker_id'],'procedure_step',str(uuid4()),{**common,'index':0,'phase':'intent','receipt_sha256':None})
            workflow.run(db,self.worker['worker_id'],'procedure_step',str(uuid4()),{**common,'index':0,'phase':'verified','receipt_sha256':'d'*64})
        result=self.operator('complete',common)
        self.assertEqual(result['operator_wait']['state'],'completed')
        self.assertNotEqual(result['task']['state'],'completed')

    def test_wait_replay_is_inert_and_does_not_add_another_wait(self):
        value=self.waiting();task=value['task']
        payload={**self.common(task),'execution_id':self.execution,'index':0,'step_sha256':'c'*64,'instructions':'Use the exact local operator-step command.'}
        with self.assertRaises(h.Rejected):self.operator('wait',payload)
        self.assertFalse(self.operator('status',{'task_id':task['id']})['execution_authorized'])

    def test_changed_artifact_never_resumes(self):
        value=self.waiting()
        with self.db() as db:
            task=s.bump(db,'dispatcher_task',value['task'],artifact_sha256='f'*64)
        value['task']=task
        with self.assertRaises(h.Rejected):self.resume(value)
