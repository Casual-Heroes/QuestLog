"""Disposable task/worker fixtures; no real worker keys or runtime commands."""
import base64,json,time
from uuid import uuid4
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding,PublicFormat
from django.test import SimpleTestCase,RequestFactory,override_settings
from questlog_handoff_reviews import tests as fixtures,store as h
from . import state as s,wire as w,service as d,auth,views

class DispatcherTests(SimpleTestCase):
    def test_validation_budget_is_server_remaining_time_not_client_wall_clock(self):
        with patch.object(views.time,'time',return_value=3859.25):
            reply=views.response({'execution_authorized':True,'valid_until':3874})
        self.assertEqual(reply['X-QuestLog-Validation-Remaining-Seconds'],'14')
        self.assertEqual(reply['X-QuestLog-Validation-Clock'],'request-start-monotonic-v1')
        self.assertEqual(json.loads(reply.content),{'execution_authorized':True,'valid_until':3874})

    def test_expired_or_overlong_server_budget_fails_closed_and_replay_has_none(self):
        with patch.object(views.time,'time',return_value=1000):
            for until in (999,1000,1016,None):
                self.assertEqual(views.response({'execution_authorized':True,'valid_until':until})['X-QuestLog-Validation-Remaining-Seconds'],'0')
            for value in ({'execution_authorized':False},{'execution_authorized':True,'replayed':True,'valid_until':1015}):
                self.assertNotIn('X-QuestLog-Validation-Remaining-Seconds',views.response(value))
    setUpBase=fixtures.ReviewTests.setUp
    db=fixtures.ReviewTests.db

    def setUp(self):
        self.setUpBase()
        self.enterContext(override_settings(CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}}))
        self.enterContext(patch.object(d,'owner_active',return_value=True))
        self.private=Ed25519PrivateKey.generate()
        self.worker={'worker_id':str(uuid4()),'device_id':str(uuid4()),'team':'server_b',
            'repository':'synthetic/core','worktree':'/tmp/synthetic-core','lock_id':str(uuid4()),'chat_id':'synthetic-core-chat',
            'public_key':self.private.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw).hex(),
            'allowed_actions':list(w.DEVELOPMENT+w.PRIVILEGED),'recipes':{'synthetic-install':'f'*64},
            'enabled':True,'verification_sha256':'e'*64}
        with self.db() as db:
            s.initialize(db);s.lock(db);p=s.policy(db);s.bump(db,'dispatcher_policy',p,enabled=True)
            d.register(db,self.worker,0)

    def assignment(self,action='implement',worker=None,dependencies=None):
        return {'worker_id':(worker or self.worker)['worker_id'],'action':action,'artifact_sha256':'a'*64,
            'instructions':'Perform the exact synthetic scoped task.','checks':['unit_checks'],
            'dependencies':dependencies or [],'timeout_seconds':300,
            'recipe_id':'synthetic-install' if action in w.PRIVILEGED else None,
            'recipe_sha256':'f'*64 if action in w.PRIVILEGED else None,
            'deployment':{'package_version':'synthetic-v1','prerequisites':['Exact synthetic baseline'],
                'install_steps':'Use registered recipe.','verify_steps':'Run required checks.','rollback_steps':'Use the pinned previous fixture.',
                'restart_impact':'No real service restart in tests.'} if action in w.PRIVILEGED else None}

    def create(self,action='implement',**kwargs):
        with self.db() as db:return d.create(db,self.assignment(action,**kwargs),1)

    def op(self,operation,payload=None,op_id=None,worker=None):
        with self.db() as db:return d.run(db,(worker or self.worker)['worker_id'],operation,op_id or str(uuid4()),payload or {})

    def common(self,task):return {key:task[key] for key in ('lease_id','fence')}|{'task_id':task['id']}

    def pins(self,task):return {**self.common(task),**{key:task[key] for key in ('artifact_sha256','instructions_digest','binding_digest')}}

    def start(self):
        claimed=self.op('claim')['task'];reserved=self.op('reserve_dispatch',self.pins(claimed))['task']
        return self.op('started',{**self.common(reserved),'dispatch_id':reserved['dispatch_id'],
            'chat_id':reserved['chat_id'],'turn_id':'synthetic-turn-'+reserved['id']})['task']

    def evidence(self,check='unit_checks'):
        return {'checks':{check:'passed'},'artifacts':[{'name':'synthetic-tests.json','sha256':'b'*64}],'summary':'Synthetic checks passed.'}

    def test_acknowledging_failure_preserves_task_and_cannot_clear_reconciliation(self):
        task = self.create()
        with self.db() as db:
            unresolved = s.bump(db, 'dispatcher_task', task, state='reconcile_required')
            with self.assertRaises(h.Rejected):
                d.acknowledge_failure(db, unresolved['id'], unresolved['revision'], 1)
            failed = s.bump(db, 'dispatcher_task', unresolved, state='failed', last_report='Original failure')
            with self.assertRaises(h.Rejected):
                d.acknowledge_failure(db, failed['id'], unresolved['revision'], 1)
            for _ in range(2):
                self.assertTrue(d.acknowledge_failure(db, failed['id'], failed['revision'], 1)['failure_acknowledged'])
            self.assertEqual(s.latest(db, 'dispatcher_task', failed['id']), failed)
            from sqlalchemy import select
            events = db.execute(select(h.events).where(h.events.c.review_id == failed['id'],
                h.events.c.action == 'dispatcher_failure_ack')).mappings().all()
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0]['actor_id'], 1)

    def finish(self,task):return self.op('report',{**self.common(task),'status':'completed','summary':'Checks completed.','evidence':self.evidence()})['task']

    def signed(self,body=None,signature_private=None,request_id=None):
        body=body or {'version':w.VERSION,'operation':'poll','operation_id':str(uuid4()),'payload':{}}
        raw=json.dumps(body).encode();request_id=request_id or str(uuid4());timestamp=str(int(time.time()))
        signature=(signature_private or self.private).sign(auth.message(self.worker['worker_id'],request_id,timestamp,raw))
        return RequestFactory().post(w.WORKER_PATH,data=raw,content_type='application/json',secure=True,
            HTTP_X_QUESTLOG_WORKER_ID=self.worker['worker_id'],HTTP_X_QUESTLOG_REQUEST_ID=request_id,
            HTTP_X_QUESTLOG_TIMESTAMP=timestamp,HTTP_X_QUESTLOG_SIGNATURE=base64.b64encode(signature).decode())

    def test_dev_assignment_autoqueues_no_ack_import(self):
        task=self.create();self.assertEqual(task['state'],'queued');self.assertIsNone(task['approval_revision'])
        with self.db() as db:self.assertEqual(len(s.all_latest(db,'dispatcher_task')),1)

    def test_all_three_workers_register_independently(self):
        for team in ('desktop','addon'):
            candidate={**self.worker,'worker_id':str(uuid4()),'team':team,'chat_id':'synthetic-'+team,
                'worktree':'/tmp/synthetic-'+team,'lock_id':str(uuid4())}
            with self.db() as db:d.register(db,candidate,0)
            self.create(worker=candidate)
        with self.db() as db:self.assertEqual(len(s.all_latest(db,'dispatcher_worker')),3)

    def test_sequential_fifo_and_replay_does_not_restart(self):
        first=self.create();second=self.create();started=self.start();self.assertEqual(started['id'],first['id'])
        with self.assertRaises(h.Rejected):self.op('claim')
        operation_id=str(uuid4());payload={**self.common(started),'status':'completed','summary':'Completed.','evidence':self.evidence()}
        self.op('report',payload,operation_id);again=self.op('report',payload,operation_id)
        self.assertTrue(again['replayed']);self.assertFalse(again['execution_authorized'])
        self.assertEqual(self.op('claim')['task']['id'],second['id'])

    def test_install_cannot_run_without_distinct_approval(self):
        task=self.create('install');self.assertEqual(task['state'],'pending_approval');self.assertIsNone(self.op('claim')['task'])
        with self.db() as db:d.approve(db,task['id'],1,1)
        claimed=self.op('claim')['task'];self.assertEqual(claimed['id'],task['id']);self.assertIsNotNone(claimed['approval_revision'])

    def test_ack_does_not_change_task_authority(self):
        old=fixtures.ReviewTests.arrived(self)
        self.assertIsNotNone(old['id'])
        with self.db() as db:self.assertEqual(s.all_latest(db,'dispatcher_task'),[])

    def test_shared_worktree_aliases_require_same_lock(self):
        candidate={**self.worker,'worker_id':str(uuid4()),'chat_id':'synthetic-second','worktree':'/tmp/./synthetic-core/','lock_id':str(uuid4())}
        with self.db() as db,self.assertRaises(h.Rejected):d.register(db,candidate,0)
        candidate['lock_id']=self.worker['lock_id']
        with self.db() as db:d.register(db,candidate,0)
        self.create();self.create(worker=candidate);self.start()
        with self.assertRaises(h.Rejected):self.op('claim',worker=candidate)

    def test_wrong_worker_cannot_validate_task(self):
        other={**self.worker,'worker_id':str(uuid4()),'chat_id':'synthetic-other','worktree':'/tmp/synthetic-other','lock_id':str(uuid4())}
        with self.db() as db:d.register(db,other,0)
        self.create();task=self.op('claim')['task']
        with self.assertRaises(h.Rejected):self.op('validate',self.pins(task),worker=other)

    def test_revocation_before_start_blocks_execution(self):
        self.create();task=self.op('claim')['task']
        with self.db() as db:d.cancel(db,task['id'],task['revision'],1)
        with self.assertRaises(h.Rejected):self.op('reserve_dispatch',self.pins(task))

    def test_lease_expiry_before_dispatch_requeues_with_new_fence(self):
        self.create();task=self.op('claim')['task']
        with self.db() as db:s.bump(db,'dispatcher_task',task,lease_expires_at=0)
        replacement=self.op('claim')['task'];self.assertGreater(replacement['fence'],task['fence'])
        with self.assertRaises(h.Rejected):self.op('validate',self.pins(task))

    def test_uncertain_dispatch_keeps_lock_no_blind_retry(self):
        self.create();self.create();task=self.op('claim')['task']
        task=self.op('reserve_dispatch',self.pins(task))['task']
        with self.db() as db:s.bump(db,'dispatcher_task',task,lease_expires_at=0)
        with self.assertRaises(h.Rejected):self.op('claim')
        reply=self.op('reconcile',{**self.common(task),'dispatch_id':task['dispatch_id'],'chat_id':task['chat_id'],
            'turn_id':None,'resolution':'unknown','evidence':None})
        self.assertEqual(reply['task']['state'],'reconcile_required')

    def test_revoked_completion_retained_for_review(self):
        self.create();task=self.start()
        with self.db() as db:d.cancel(db,task['id'],task['revision'],1)
        result=self.op('report',{**self.common(task),'status':'completed','summary':'Late completion.','evidence':self.evidence()})
        self.assertFalse(result['completion_accepted']);self.assertIsNotNone(result['task']['evidence'])

    def test_completion_requires_actual_declared_checks_and_evidence(self):
        self.create();task=self.start();bad=self.evidence();bad['checks']['unit_checks']='failed'
        with self.assertRaises(h.Rejected):self.op('report',{**self.common(task),'status':'completed','summary':'Failed checks.','evidence':bad})

    def test_successful_completion_explicitly_acknowledged_to_matched_workers(self):
        self.create();task=self.start()
        reply=self.op('report',{**self.common(task),'status':'completed','summary':'Checks passed.','evidence':self.evidence()})
        self.assertIs(reply['completion_accepted'],True)
        self.assertEqual(reply['task']['state'],'completed')

    def test_lost_receipt_after_lease_expiry_retains_evidence(self):
        self.create();task=self.start()
        with self.db() as db:s.bump(db,'dispatcher_task',task,lease_expires_at=0)
        result=self.op('report',{**self.common(task),'status':'completed','summary':'Lost original receipt.','evidence':self.evidence()})
        self.assertFalse(result['completion_accepted']);self.assertEqual(result['task']['state'],'reconcile_required')
        self.assertEqual(result['task']['evidence'],self.evidence())

    def test_follow_on_install_is_new_pending_approval(self):
        self.create();parent=self.finish(self.start())
        candidate=self.assignment('install',dependencies=[parent['id']])
        result=self.op('follow_on',{'task_id':parent['id'],'candidate':candidate})
        self.assertEqual(result['follow_on']['state'],'pending_approval');self.assertFalse(result['execution_authorized'])
        self.assertIsNone(self.op('claim')['task'])

    def test_binding_change_invalidates_old_tasks(self):
        self.create();task=self.op('claim')['task']
        with self.db() as db:
            current=d.registered(db,self.worker['worker_id']);d.register(db,{**self.worker,'chat_id':'new-chat'},current['revision'])
        with self.assertRaises(h.Rejected):self.op('validate',self.pins(task))

    def test_signed_endpoint_and_request_replay(self):
        request=self.signed()
        with patch.object(views,'session',self.db):response=views.worker(request)
        self.assertEqual(response.status_code,200,response.content)
        self.assertIn('private',response['Cache-Control']);self.assertIn('no-store',response['Cache-Control'])
        with patch.object(views,'session',self.db):response=views.worker(request)
        self.assertEqual(response.status_code,409)

    def test_reference_client_identifies_application_without_changing_signature(self):
        from .client import call
        with patch('requests.Session') as factory:
            transport=factory.return_value.__enter__.return_value
            reply=transport.post.return_value;reply.ok=True
            reply.iter_content.return_value=[json.dumps({'version':w.VERSION}).encode()]
            call(self.worker['worker_id'],self.private,'poll',{})
            args=transport.post.call_args.kwargs;headers=args['headers']
            self.assertEqual(headers['User-Agent'],'QuestLogDispatcher/1.0 (reference worker)')
            self.assertNotIn('Mozilla',headers['User-Agent']);self.assertFalse(args['allow_redirects'])
            self.assertFalse(transport.trust_env)
            self.private.public_key().verify(base64.b64decode(headers['X-QuestLog-Signature']),
                auth.message(headers['X-QuestLog-Worker-ID'],headers['X-QuestLog-Request-ID'],headers['X-QuestLog-Timestamp'],args['data']))

    def test_wrong_signature_cookies_and_owner_override_fail(self):
        for request in (self.signed(signature_private=Ed25519PrivateKey.generate()),
            self.signed({'version':w.VERSION,'operation':'poll','operation_id':str(uuid4()),'payload':{},'owner_id':1})):
            with patch.object(views,'session',self.db):response=views.worker(request)
            self.assertIn(response.status_code,(400,401))
        request=self.signed();request.COOKIES['synthetic']='not-a-credential'
        with patch.object(views,'session',self.db):response=views.worker(request)
        self.assertEqual(response.status_code,403)

    def test_expired_approval_stale_hash_and_operation_conflict(self):
        self.create();task=self.op('claim')['task'];op_id=str(uuid4());self.op('validate',self.pins(task),op_id)
        with self.assertRaises(h.Rejected):self.op('heartbeat',self.common(task),op_id)
        with self.db() as db:s.bump(db,'dispatcher_task',task,authorized_until=0)
        with self.assertRaises(h.Rejected):self.op('validate',self.pins(task))

    def test_stale_artifact_or_instruction_pin_is_rejected(self):
        self.create();task=self.op('claim')['task']
        for key in ('artifact_sha256','instructions_digest','binding_digest'):
            with self.subTest(key=key),self.assertRaises(h.Rejected):self.op('validate',{**self.pins(task),key:'c'*64})

    def test_unverified_worker_only_can_claim_read_only_review(self):
        with self.db() as db:d.register(db,{**self.worker,'verification_sha256':None},1)
        self.create();review=self.create('review')
        self.assertEqual(self.op('claim')['task']['id'],review['id'])

    def test_disabled_account_or_worker_fails_closed(self):
        with patch.object(d,'owner_active',return_value=False),self.assertRaises(h.Rejected):self.op('poll')
        with self.db() as db:d.register(db,{**self.worker,'enabled':False},1)
        with self.assertRaises(h.Rejected):self.op('claim')

    def test_dependency_waits_for_parent(self):
        parent=self.create();child=self.create(dependencies=[parent['id']])
        running=self.start();self.assertEqual(running['id'],parent['id'])
        self.finish(running);self.assertEqual(self.op('claim')['task']['id'],child['id'])

    def test_expired_install_never_leaves_queue_as_authorized(self):
        task=self.create('install')
        with self.db() as db:
            approved=d.approve(db,task['id'],1,1);s.bump(db,'dispatcher_task',approved,authorized_until=0,approval_expires_at=0)
        self.assertIsNone(self.op('claim')['task'])

    def test_exact_admin_scope_and_task_shapes(self):
        with self.db() as db,self.assertRaises(h.Rejected):d.create(db,self.assignment(),2)
        with self.db() as db,self.assertRaises(h.Rejected):d.create(db,{**self.assignment(),'owner_id':2},1)
        with self.db() as db,self.assertRaises(h.Rejected):d.register(db,{**self.worker,'worktree':'../outside'},1)

    def test_contract_shapes_match_real_endpoint_outputs(self):
        from jsonschema import Draft202012Validator,RefResolver,FormatChecker
        from .contracts import openapi
        document=openapi();resolver=RefResolver.from_schema(document)
        def validate(name,value):Draft202012Validator(document['components']['schemas'][name],resolver=resolver,format_checker=FormatChecker()).validate(value)
        validate('WorkerRegistration',self.worker);validate('TaskInput',self.assignment());validate('TaskInput',self.assignment('install'))
        self.create()
        with patch.object(views,'session',self.db):reply=views.worker(self.signed())
        self.assertEqual(reply.status_code,200);validate('WorkerReply',json.loads(reply.content))
        claimed=self.op('claim')['task'];validate('TaskSnapshot',claimed)
        with self.assertRaises(Exception):validate('WorkerRequest',{'version':w.VERSION,'operation':'claim','operation_id':str(uuid4()),'payload':{'owner_id':1}})

    def test_kill_switch_does_not_block_owner_revocation(self):
        task=self.create()
        with self.db() as db:
            s.lock(db);s.bump(db,'dispatcher_policy',s.policy(db),enabled=False)
            cancelled=d.cancel(db,task['id'],task['revision'],1)
        self.assertEqual(cancelled['state'],'cancelled')

    def test_browser_dispatcher_mutations_keep_csrf(self):
        from django.middleware.csrf import CsrfViewMiddleware
        request=RequestFactory().post('/api/admin/questlog-dispatcher/',data='{}',content_type='application/json',secure=True)
        self.assertEqual(CsrfViewMiddleware(lambda _request:None).process_view(request,views.admin,[],{}).status_code,403)
