"""Real disposable decision -> dispatch -> receipt -> report, then expiry."""
import hashlib,json,time
from uuid import uuid4
from sqlalchemy import select,update,func
from questlog_dispatcher.test_workflow import WorkflowTests
from questlog_dispatcher import state,workflow,receipts
from .tests import ReviewTests
from . import store,views,execution

class CompletedReviewTests(WorkflowTests):
    http=ReviewTests.http

    def completed_fixture(self,with_receipt=True,terminal_report=True):
        row,task=self.bound_handoff()
        with self.db() as db:
            approved=store.decision(db,1,row['id'],{'action':'approve','expected_revision':row['revision'],
                'sha256':row['sha256'],'plan_digest':row['plan_digest']})
            workflow.review_decision(db,approved,'approve',1)
        active=self.start()
        value={'schema':'questlog.executor.result.v1','task_id':active['id'],'dispatch_id':active['dispatch_id'],
            'execution_id':str(uuid4()),'chat_id':active['chat_id'],'turn_id':active['turn_id'],'action':active['action'],
            'checks':{key:'passed' for key in active['checks']},'step_receipts':[],
            'native_configuration_sha256':'c'*64,'artifact_sha256':active['artifact_sha256']}
        raw=json.dumps(value,sort_keys=True,separators=(',',':')).encode()
        name='executor-result-'+value['execution_id']+'.json';pin=hashlib.sha256(raw).hexdigest()
        if with_receipt:
            with self.db() as db:receipts.run(db,self.worker['worker_id'],'deliver',str(uuid4()),
                {'task_id':active['id'],'name':name,'sha256':pin,'receipt':value})
        completed=active
        if terminal_report:
            completed=self.op('report',{**self.common(active),'status':'completed','summary':'Synthetic verified result.',
                'evidence':{'checks':value['checks'],'artifacts':[{'name':name,'sha256':pin}],'summary':'Synthetic verified result.'}})['task']
        with self.db() as db:
            db.execute(update(store.reviews).where(store.reviews.c.id==row['id']).values(approval_expires_at=int(time.time())-10))
        return row,completed,name

    def test_verified_work_moves_to_completed_with_or_without_approval_expiry(self):
        row,task,name=self.completed_fixture()
        pending=json.loads(self.http(views.listing,data={'view':'pending'}).content)
        self.assertEqual(pending['pending_count'],0);self.assertEqual(pending['reviews'],[])
        approved=json.loads(self.http(views.listing,data={'view':'approved'}).content)
        self.assertEqual(approved['reviews'],[])
        self.assertEqual(approved['counts']['completed'],1)
        completed=json.loads(self.http(views.listing,data={'view':'completed'}).content)
        entry=completed['reviews'][0]
        self.assertEqual(entry['status'],'expired')  # Execution authority really expired.
        self.assertEqual(entry['execution']['state'],'completed')
        self.assertEqual(entry['execution']['verified_receipt']['receipt_name'],name)
        self.assertFalse(entry['execution']['approval_available'])
        self.assertFalse(entry['execution']['automatic_execution'])
        selected=json.loads(self.http(views.listing,data={'view':'pending','selected':row['id']}).content)
        self.assertEqual(selected['view'],'completed');self.assertEqual(selected['reviews'][0]['id'],row['id'])
        self.assertIsNone(self.op('claim')['task'])
        with self.db() as db:
            original=db.execute(select(store.reviews).where(store.reviews.c.id==row['id'])).mappings().one()
            self.assertLess(original['approval_expires_at'],time.time())
            self.assertEqual(db.execute(select(func.count()).select_from(store.events).where(
                store.events.c.review_id==row['id'],store.events.c.action=='approve')).scalar_one(),1)
            db.execute(update(store.reviews).where(store.reviews.c.id==row['id']).values(
                approval_expires_at=int(time.time())+3600))
        approved=json.loads(self.http(views.listing,data={'view':'approved'}).content)
        self.assertEqual(approved['reviews'],[])
        self.assertEqual(approved['counts']['completed'],1)

    def test_completed_label_without_receipt_remains_pending_and_unverified(self):
        row,task,_=self.completed_fixture(with_receipt=False)
        result=json.loads(self.http(views.listing,data={'view':'pending'}).content)
        self.assertEqual(result['pending_count'],1)
        self.assertEqual(result['reviews'][0]['execution']['state'],'completion_unverified')
        self.assertFalse(result['reviews'][0]['execution']['approval_available'])
        self.assertEqual(result['counts']['completed'],0)

    def test_wrong_receipt_bytes_do_not_remove_pending_work(self):
        row,task,name=self.completed_fixture()
        with self.db() as db:
            identity=receipts.record_id(self.worker['worker_id'],name)
            stored=db.execute(select(store.events.c.plan_json).where(store.events.c.id==identity)).scalar_one()
            value=json.loads(stored);value['receipt']['artifact_sha256']='f'*64
            db.execute(update(store.events).where(store.events.c.id==identity).values(plan_json=json.dumps(value)))
            self.assertEqual(execution.verified_completions(db),{})
        result=json.loads(self.http(views.listing,data={'view':'pending'}).content)
        self.assertEqual(result['pending_count'],1)

    def test_replacement_plan_does_not_inherit_old_completion(self):
        row,task,_=self.completed_fixture()
        with self.db() as db:
            current=dict(db.execute(select(store.reviews).where(store.reviews.c.id==row['id'])).mappings().one())
            store.decision(db,1,row['id'],{'action':'prepare','expected_revision':current['revision'],
                'sha256':current['sha256'],'plan':{'summary':'New exact review','action':'review_only',
                'target':'server_b','command':'A different review requires fresh approval.'}})
            self.assertEqual(execution.verified_completions(db),{})
        result=json.loads(self.http(views.listing,data={'view':'pending'}).content)
        self.assertEqual(result['pending_count'],1)

    def test_received_receipt_without_accepted_completion_stays_pending(self):
        row,task,_=self.completed_fixture(terminal_report=False)
        with self.db() as db:self.assertEqual(execution.verified_completions(db),{})
        result=json.loads(self.http(views.listing,data={'view':'pending'}).content)
        self.assertEqual(result['pending_count'],1)
        self.assertFalse(result['reviews'][0]['execution']['approval_available'])

    def test_explicit_revocation_is_not_hidden_by_old_success(self):
        row,task,_=self.completed_fixture()
        with self.db() as db:
            current=db.execute(select(store.reviews).where(store.reviews.c.id==row['id'])).mappings().one()
            store.decision(db,1,row['id'],{'action':'revoke','expected_revision':current['revision'],
                'sha256':current['sha256'],'plan_digest':current['plan_digest']})
            self.assertEqual(execution.verified_completions(db),{})
        result=json.loads(self.http(views.listing,data={'view':'rejected'}).content)
        self.assertEqual(result['reviews'][0]['status'],'revoked')
