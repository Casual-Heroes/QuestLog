import copy,hashlib,json
from uuid import uuid4
from unittest.mock import patch
from jsonschema import Draft202012Validator
from .tests import DispatcherTests
from . import receipts,receipt_contracts,state as s,service,views
from questlog_handoff_reviews import store as h

class ReceiptTests(DispatcherTests):
    def test_exact_review_document_requires_proven_worker_and_live_bound_approval(self):
        from . import workflow
        from questlog_handoff_reviews import context
        from questlog_handoff_reviews.test_context import descriptor,envelope

        text='Public review input\r\nRead the existing scoped evidence.\r\n'
        pin=hashlib.sha256(text.encode()).hexdigest()
        description={**descriptor(pin),'requested_action':'review_only'}
        checks=['artifact','review_document','no_tools']
        with self.db() as db:
            row,_=h.arrival(db,{**self.event,'path':'request.md','sha256':pin})
            context.configure(db,True)
            context.save(db,row['id'],pin,context.interpret(pin,envelope(description,text)))
            revision=row['revision']+1
            with self.assertRaisesRegex(h.Rejected,'review_document_worker_not_ready'):
                workflow.prepare_document_review(db,row['id'],revision,pin,self.worker['worker_id'],'document',1)
            s.append(db,'dispatcher_review_capability',self.worker['worker_id'],{
                'id':self.worker['worker_id'],'revision':1,'proof_sha256':self.worker['verification_sha256'],
                'checks':checks,'required_checks':checks})
            task=workflow.prepare_document_review(db,row['id'],revision,pin,self.worker['worker_id'],'document',1)
            self.assertIsNone(task['authorized_until'])
        self.assertIsNone(self.op('claim')['task'])
        with self.db() as db:
            plan=workflow.metadata(db,task['id'])
            approved=h.decision(db,1,row['id'],{'action':'approve','expected_revision':plan['review_revision'],
                'sha256':pin,'plan_digest':plan['review_plan_digest']})
            workflow.review_decision(db,approved,'approve',1)
        active=self.start()
        payload={**self.common(active),'dispatch_id':active['dispatch_id'],'artifact_sha256':pin}
        body={'version':receipts.VERSION,'operation':'read_review_document','operation_id':str(uuid4()),'payload':payload}
        schema=receipt_contracts.openapi()['components']
        Draft202012Validator({'$ref':'#/components/schemas/ReceiptRequest','components':schema}).validate(body)
        with patch.object(views,'session',self.db):response=views.worker(self.signed(body))
        self.assertEqual(response.status_code,200,response.content)
        value=json.loads(response.content)
        Draft202012Validator({'$ref':'#/components/schemas/ReceiptReply','components':schema}).validate(value)
        self.assertEqual(value['document'],text)
        self.assertFalse(value['execution_authorized'])
        from questlog_executor.engine import Engine
        from questlog_executor.state import Halt
        from types import SimpleNamespace
        client=SimpleNamespace(common=self.common,call=lambda *_:value)
        self.assertEqual(Engine.review_document(client,active),text)
        value['document']=text+'changed'
        with self.assertRaisesRegex(Halt,'review_document_hash_or_binding_changed'):
            Engine.review_document(client,active)
        with self.db() as db:
            worker=service.registered(db,self.worker['worker_id'])
            other={**worker,'id':str(uuid4())}
            for member,change in ((worker,{'artifact_sha256':'f'*64}),(other,{})):
                with self.assertRaises(h.Rejected):
                    receipts.read_review_document(db,member,{**payload,**change})
            service.cancel(db,active['id'],active['revision'],1)
            with self.assertRaises(h.Rejected):
                receipts.read_review_document(db,worker,payload)

    def test_schema_advertises_optional_findings_without_changing_legacy_requirements(self):
        from django.test import RequestFactory
        reply=views.receipt_schema(RequestFactory().get('/api/v1/questlog-dispatcher/receipt-openapi/'))
        self.assertEqual(reply['X-QuestLog-Findings-Receipts'],'signed-native-v1')
        result=json.loads(reply.content)['components']['schemas']['NativeResultReceipt']
        self.assertIn('findings',result['properties']);self.assertNotIn('findings',result['required'])
    def fixture_receipt(self):
        self.create('review');task=self.start()
        value={'schema':'questlog.executor.result.v1','task_id':task['id'],'dispatch_id':task['dispatch_id'],
            'execution_id':str(uuid4()),'chat_id':task['chat_id'],'turn_id':task['turn_id'],'action':task['action'],
            'checks':{key:'passed' for key in task['checks']},'step_receipts':[],
            'native_configuration_sha256':'c'*64,'artifact_sha256':task['artifact_sha256']}
        return task,value

    def payload(self,value):
        raw=json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
        name='executor-result-'+value['execution_id']+'.json' if value['schema']=='questlog.executor.result.v1' else 'executor-step-'+value['execution_id']+'-'+str(value['index'])+'.json'
        return {'task_id':value['task_id'],'name':name,'sha256':hashlib.sha256(raw).hexdigest(),'receipt':value}

    def send(self,payload,worker=None):
        with self.db() as db:return receipts.run(db,worker or self.worker['worker_id'],'deliver',str(uuid4()),payload)

    def test_own_receipt_is_stored_exactly_once_and_never_completes_task(self):
        task,value=self.fixture_receipt();body=self.payload(value)
        first=self.send(body);second=self.send(body)
        self.assertFalse(first['execution_authorized']);self.assertTrue(first['received']);self.assertTrue(second['replayed'])
        with self.db() as db:
            self.assertEqual(s.latest(db,'dispatcher_task',task['id'])['state'],'running')
            self.assertEqual(receipts.metadata(db,task['id']),[{'name':body['name'],'sha256':body['sha256']}])

    def test_signed_http_and_closed_schemas(self):
        task,value=self.fixture_receipt();body={'version':receipts.VERSION,'operation':'deliver','operation_id':str(uuid4()),'payload':self.payload(value)}
        document=receipt_contracts.openapi()
        Draft202012Validator({'$ref':'#/components/schemas/ReceiptRequest','components':document['components']}).validate(body)
        with patch.object(views,'session',self.db):reply=views.worker(self.signed(body))
        self.assertEqual(reply.status_code,200)
        Draft202012Validator({'$ref':'#/components/schemas/ReceiptReply','components':document['components']}).validate(json.loads(reply.content))

    def test_cross_worker_receipt_is_denied(self):
        task,value=self.fixture_receipt();other={**self.worker,'worker_id':str(uuid4()),'lock_id':str(uuid4()),'worktree':'/tmp/other-receipt-worker','chat_id':'other-receipt-chat'}
        with self.db() as db:service.register(db,other,0)
        with self.assertRaises(h.Rejected):self.send(self.payload(value),other['worker_id'])

    def test_optional_findings_are_authenticated_and_not_completion(self):
        task,value=self.fixture_receipt();text='Actual source review findings. '*60
        value['findings']={'text':text,'sha256':__import__('hashlib').sha256(text.encode()).hexdigest(),
            'original_characters':len(text),'truncated':False}
        body={'version':receipts.VERSION,'operation':'deliver','operation_id':str(uuid4()),'payload':self.payload(value)}
        doc=receipt_contracts.openapi()
        Draft202012Validator({'$ref':'#/components/schemas/ReceiptRequest','components':doc['components']}).validate(body)
        self.send(body['payload'])
        with self.db() as db:
            self.assertEqual(receipts.metadata(db,task['id'])[0]['findings']['text'],text)
            self.assertEqual(s.latest(db,'dispatcher_task',task['id'])['state'],'running')
        value['findings']['sha256']='f'*64
        with self.assertRaisesRegex(h.Rejected,'findings_digest_mismatch'):self.send(self.payload(value))

    def test_hash_name_and_context_must_match(self):
        task,value=self.fixture_receipt()
        for change in ({'sha256':'f'*64},{'name':'../../outside'},{'name':'executor-result-'+str(uuid4())+'.json'}):
            with self.assertRaises(h.Rejected):self.send({**self.payload(value),**change})
        for field in ('task_id','dispatch_id','chat_id','turn_id','artifact_sha256','action'):
            changed=copy.deepcopy(value);changed[field]='changed'
            with self.assertRaises(h.Rejected):self.send(self.payload(changed))

    def test_no_arbitrary_blob_stdout_or_unverified_step_references(self):
        task,value=self.fixture_receipt()
        for field in ('stdout','password','command','contents'):
            with self.assertRaises(h.Rejected):self.send(self.payload({**value,field:'not permitted'}))
        value['step_receipts']=[{'name':'executor-step-'+value['execution_id']+'-0.json','sha256':'a'*64}]
        with self.assertRaisesRegex(h.Rejected,'not_received'):self.send(self.payload(value))

    def test_changed_same_name_is_an_immutable_conflict(self):
        task,value=self.fixture_receipt();self.send(self.payload(value))
        value['native_configuration_sha256']='f'*64
        with self.assertRaisesRegex(h.Rejected,'immutable_receipt_conflict'):self.send(self.payload(value))

    def test_late_receipt_never_restores_revoked_authority(self):
        task,value=self.fixture_receipt()
        with self.db() as db:cancelled=service.cancel(db,task['id'],task['revision'],1)
        result=self.send(self.payload(value));self.assertFalse(result['execution_authorized'])
        with self.db() as db:
            current=s.latest(db,'dispatcher_task',task['id'])
            self.assertEqual(current['authorized_until'],0);self.assertEqual(current['state'],cancelled['state'])

    def test_task_checks_cannot_be_redefined_by_receipt(self):
        task,value=self.fixture_receipt();value['checks']={'invented':'passed'}
        with self.assertRaisesRegex(h.Rejected,'checks_mismatch'):self.send(self.payload(value))
