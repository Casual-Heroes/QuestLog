from sqlalchemy import select
from .tests import ReviewTests
from . import execution,store as h
from questlog_dispatcher.test_workflow import WorkflowTests
from questlog_dispatcher import state as s,service,workflow

class ApprovalReadinessTests(ReviewTests):
    def test_unlinked_install_approval_api_is_rejected_without_recording_false_success(self):
        row=self.ready()
        reply=self.http(__import__('questlog_handoff_reviews.views',fromlist=['change']).change,'post',
            {'action':'approve','expected_revision':row['revision'],'sha256':row['sha256'],'plan_digest':row['plan_digest']},identity=row['id'])
        self.assertEqual(reply.status_code,409)
        self.assertIn(b'execution_setup_required_no_runnable_task',reply.content)
        with self.db() as db:self.assertEqual(db.execute(select(h.reviews.c.status).where(h.reviews.c.id==row['id'])).scalar_one(),'ready')
    def test_historical_install_approval_is_visible_but_never_replayed(self):
        row=self.ready();row=self.decide(row,'approve',plan_digest=row['plan_digest'])
        with self.db() as db:
            result=execution.attach(db,[row])[0]['execution']
            self.assertEqual(result['state'],'approved_not_queued');self.assertFalse(result['approval_available'])
            self.assertIsNone(s.latest(db,'dispatcher_policy',s.SEED,required=False))
            self.assertEqual(db.execute(select(h.reviews.c.status).where(h.reviews.c.id==row['id'])).scalar_one(),'approved')
    def test_acknowledgement_stays_information_not_installation(self):
        row=self.arrived();row['status']='acknowledged'
        with self.db() as db:
            self.assertEqual(execution.attach(db,[row])[0]['execution']['state'],'acknowledged_information')

class LinkedReadinessTests(WorkflowTests):
    def test_exact_linked_review_is_approvable_before_human_decision(self):
        row,task=self.bound_handoff()
        with self.db() as db:
            self.assertTrue(execution.require_approvable(db,row)['approval_available'])
    def test_linked_install_with_no_native_proof_is_not_ready(self):
        # Exact task link exists, but permissions alone do not prove a runner.
        row,task=self.bound_handoff()
        with self.db() as db:
            current=s.latest(db,'dispatcher_task',task['id'])
            s.bump(db,'dispatcher_task',current,action='install',recipe_id='synthetic-install',recipe_sha256='f'*64)
            worker=service.registered(db,self.worker['worker_id']);s.bump(db,'dispatcher_worker',worker,verification_sha256=None)
            row['plan']={**row['plan'],'action':'install'}
            values=execution.attach(db,[row])[0]['execution']
            self.assertIn('native_worker_setup_required',values['blockers']);self.assertFalse(values['approval_available'])
