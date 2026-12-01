"""Owner approve/reject/revise and exact handoff binding; disposable store only."""
import copy,time
from unittest.mock import patch
from .tests import DispatcherTests
from . import workflow as flow,state as s,service as d,wire as w,views
from questlog_handoff_reviews import store as h

class WorkflowTests(DispatcherTests):
    def propose(self,candidate=None,parent=None,replaces=None,worker=None,operation_id=None):
        with self.db() as db:return flow.run(db,(worker or self.worker)['worker_id'],'propose',operation_id or str(__import__('uuid').uuid4()),
            {'candidate':candidate or self.assignment('review'),'parent_task_id':parent,'replaces_task_id':replaces})

    def test_proposal_never_auto_approves_even_with_auto_development(self):
        task=self.propose()['proposal'];self.assertEqual(task['state'],'pending_approval')
        self.assertIsNone(task['authorized_until']);self.assertIsNone(self.op('claim')['task'])

    def test_approve_runs_exact_candidate(self):
        task=self.propose()['proposal']
        with self.db() as db:approved=flow.approve(db,task['id'],task['revision'],1)
        self.assertEqual(approved['state'],'queued');self.assertEqual(self.op('claim')['task']['id'],task['id'])

    def test_reject_reason_returns_only_to_owner_worker_and_revision_needs_new_approval(self):
        task=self.propose()['proposal']
        with self.db() as db:
            rejected=flow.reject(db,task['id'],task['revision'],1,'Explain the rollback before requesting installation.')
        self.assertEqual(rejected['state'],'cancelled');self.assertIsNone(self.op('claim')['task'])
        with self.db() as db:
            feedback=flow.run(db,self.worker['worker_id'],'feedback',str(__import__('uuid').uuid4()),{})
        self.assertEqual(feedback['feedback'][0]['reason'],'Explain the rollback before requesting installation.')
        revision=self.propose(replaces=task['id'])['proposal']
        self.assertEqual(revision['state'],'pending_approval');self.assertIsNone(revision['authorized_until'])
        with self.db() as db:self.assertEqual(flow.metadata(db,task['id'])['replacement_task_id'],revision['id'])
        self.assertIsNone(self.op('claim')['task'])
        with self.db() as db:flow.approve(db,revision['id'],revision['revision'],1)
        self.assertEqual(self.op('claim')['task']['id'],revision['id'])

    def test_empty_reason_and_stale_approval_are_rejected(self):
        task=self.propose()['proposal']
        with self.db() as db,self.assertRaises(h.Rejected):flow.reject(db,task['id'],task['revision'],1,' ')
        with self.db() as db:flow.reject(db,task['id'],task['revision'],1,'Please revise.')
        with self.db() as db,self.assertRaises(h.Rejected):flow.approve(db,task['id'],task['revision'],1)

    def test_foreign_worker_cannot_propose_or_revise_someone_elses_work(self):
        other={**self.worker,'worker_id':str(__import__('uuid').uuid4()),'chat_id':'other-chat','worktree':'/tmp/other-chat'}
        with self.db() as db:d.register(db,other,0)
        with self.assertRaises(h.Rejected):self.propose(worker=other)
        task=self.propose()['proposal']
        with self.db() as db:flow.reject(db,task['id'],task['revision'],1,'Revise.')
        with self.assertRaises(h.Rejected):self.propose(candidate=self.assignment('review',worker=other),worker=other,replaces=task['id'])
        with self.db() as db:
            reply=flow.run(db,other['worker_id'],'feedback',str(__import__('uuid').uuid4()),{})
        self.assertEqual(reply['feedback'],[])

    def test_duplicate_proposal_is_one_request_never_execution_authority(self):
        op_id=str(__import__('uuid').uuid4());a=self.propose(operation_id=op_id);b=self.propose(operation_id=op_id)
        self.assertEqual(a['proposal']['id'],b['proposal']['id']);self.assertTrue(b['replayed']);self.assertFalse(b['execution_authorized'])
        changed=self.assignment('review');changed['artifact_sha256']='b'*64
        with self.assertRaises(h.Rejected):self.propose(candidate=changed,operation_id=op_id)

    def test_completion_can_propose_install_but_install_remains_pending(self):
        self.create('review');started=self.start();self.finish(started)
        candidate=self.assignment('install',dependencies=[started['id']])
        task=self.propose(candidate,parent=started['id'])['proposal']
        self.assertEqual(task['state'],'pending_approval');self.assertIsNone(self.op('claim')['task'])

    def test_unregistered_install_recipe_is_not_invented(self):
        candidate=self.assignment('install');candidate['recipe_sha256']='0'*64
        with self.assertRaises(h.Rejected):self.propose(candidate)

    def test_cross_device_install_rejection_returns_to_publisher_not_receiver(self):
        from uuid import uuid4
        self.create('review');parent=self.start();self.finish(parent)
        receiver={**self.worker,'worker_id':str(uuid4()),'device_id':str(uuid4()),'lock_id':str(uuid4()),
            'team':'desktop','chat_id':'receiver-chat','worktree':'/tmp/receiver-worktree'}
        with self.db() as db:d.register(db,receiver,0)
        candidate=self.assignment('install',worker=receiver,dependencies=[parent['id']])
        request=self.propose(candidate,parent=parent['id'])['proposal']
        self.assertEqual(request['state'],'pending_approval')
        with self.db() as db:
            flow.reject(db,request['id'],request['revision'],1,'Clarify rollback.')
            publisher=flow.run(db,self.worker['worker_id'],'feedback',str(uuid4()),{})
            target=flow.run(db,receiver['worker_id'],'feedback',str(uuid4()),{})
            self.assertEqual(publisher['feedback'][0]['task_id'],request['id']);self.assertEqual(target['feedback'],[])
            meta=flow.metadata(db,request['id'])
            planned=flow.run(db,self.worker['worker_id'],'plan_revision',str(uuid4()),
                {'task_id':request['id'],'expected_revision':meta['revision'],'checks':['unit_checks']})['revision_task']
            self.assertEqual(planned['worker_id'],self.worker['worker_id'])
        active=self.start();self.finish(active)
        revised=self.propose(candidate,parent=parent['id'],replaces=request['id'])['proposal']
        self.assertEqual(revised['worker_id'],receiver['worker_id']);self.assertEqual(revised['state'],'pending_approval')

    def ready_handoff(self):
        from questlog_handoff_reviews.tests import ReviewTests
        row=ReviewTests.arrived(self)
        with self.db() as db:
            row=h.decision(db,1,row['id'],{'action':'prepare','expected_revision':row['revision'],'sha256':row['sha256'],
                'plan':{'summary':'Exact bounded review','action':'review_only','target':'server_b','command':'Read the exact public text. No execution.'}})
        return row

    def bound_handoff(self):
        row=self.ready_handoff();candidate=self.assignment('review');candidate['instructions']=row['plan']['command']
        with self.db() as db:task=flow.bind_review(db,row['id'],row['revision'],row['plan_digest'],candidate,1)
        return row,task

    def start_work_request(self, action, continuation=None, confirm_continuation=True):
        from sqlalchemy import select
        from questlog_handoff_reviews import context, views as handoff_views
        from questlog_handoff_reviews.test_context import descriptor, envelope
        from questlog_handoff_reviews.tests import ReviewTests

        row = ReviewTests.arrived(self)
        candidate = self.assignment(action)
        requested = 'review_only' if action == 'review' else action
        description = descriptor(row['sha256'])
        description.update(requested_action=requested, proposed_command=candidate['instructions'])
        current = context.interpret(row['sha256'], envelope(description))
        with self.db() as db:
            context.configure(db, True)
            context.save(db, row['id'], row['sha256'], current)
            row = db.execute(select(h.reviews).where(h.reviews.c.id == row['id'])).mappings().one()
            ready = h.decision(db, 1, row['id'], {'action':'prepare', 'expected_revision':row['revision'],
                'sha256':row['sha256'], 'plan':{'summary':description['summary'], 'action':requested,
                    'target':'server_b', 'command':candidate['instructions']}})
            task = flow.bind_review(db, row['id'], ready['revision'], ready['plan_digest'], candidate, 1,
                continuation=continuation)
            context_digest = context.latest(db, [row['id']])[row['id']]['context_digest']
        request = {
            'action':'start_work', 'expected_revision':ready['revision'], 'sha256':ready['sha256'],
            'context_digest':context_digest}
        if continuation and confirm_continuation:
            request['continuation_digest'] = h.digest({**continuation, 'dependencies':[task['id']]})
        response = ReviewTests.http(self, handoff_views.change, 'post', request, identity=ready['id'])
        return task, response

    def test_cross_device_continuation_requires_verified_result_and_releases_once(self):
        from uuid import uuid4
        receiver = {**self.worker, 'worker_id':str(uuid4()), 'team':'desktop',
            'worktree':'/tmp/synthetic-desktop', 'chat_id':'synthetic-desktop-chat', 'lock_id':str(uuid4())}
        with self.db() as db:
            d.register(db,receiver,0)
        candidate = self.assignment('review',worker=receiver)
        task, response = self.start_work_request('review',continuation=candidate)
        self.assertEqual(response.status_code,200,response.content)
        self.assertIsNone(self.op('claim',worker=receiver)['task'])
        self.finish(self.start())
        with self.db() as db:
            self.assertEqual(flow.release_continuations(db),0)
            meta = flow.metadata(db,task['id'])
        with patch('questlog_handoff_reviews.execution.verified_completions',
                   return_value={meta['review_id']:{'task_id':task['id']}}):
            with self.db() as db:
                self.assertEqual(flow.release_continuations(db),1)
                self.assertEqual(flow.release_continuations(db),0)
                child = s.latest(db,'dispatcher_task',s.latest(db,flow.CONTINUATION,task['id'])['task_id'])
                self.assertEqual(child['dependencies'],[task['id']])
        self.assertEqual(self.op('claim',worker=receiver)['task']['id'],child['id'])

    def test_continuation_cannot_be_hidden_from_owner_or_install(self):
        _, response = self.start_work_request('review',continuation=self.assignment('review'),
                                              confirm_continuation=False)
        self.assertEqual(response.status_code,409,response.content)
        self.assertIn(b'reviewed_continuation_confirmation_required',response.content)
        self.assertIsNone(self.op('claim')['task'])

    def test_privileged_continuation_cannot_be_bound(self):
        with self.assertRaisesRegex(h.Rejected,'continuation_requires_pre_install_work'):
            self.start_work_request('review',continuation=self.assignment('install'))

    def test_start_work_dispatches_exact_task_and_install_proposal_waits(self):
        task, response = self.start_work_request('review')
        self.assertEqual(response.status_code, 200, response.content)
        started = self.start()
        self.assertEqual(started['id'], task['id'])
        self.finish(started)
        proposal = self.propose(self.assignment('install', dependencies=[task['id']]), parent=task['id'])['proposal']
        self.assertEqual(proposal['state'], 'pending_approval')
        self.assertIsNone(self.op('claim')['task'])

    def test_start_work_cannot_queue_a_bound_install(self):
        _, response = self.start_work_request('install')
        self.assertEqual(response.status_code, 409, response.content)
        self.assertIn(b'pre_install_work_binding_required', response.content)
        self.assertIsNone(self.op('claim')['task'])

    def test_handoff_approval_and_queue_transition_are_atomic_and_revocation_stops_validation(self):
        row,task=self.bound_handoff()
        with self.db() as db:
            approved=h.decision(db,1,row['id'],{'action':'approve','expected_revision':row['revision'],'sha256':row['sha256'],'plan_digest':row['plan_digest']})
            flow.review_decision(db,approved,'approve',1)
        claimed=self.op('claim')['task'];self.assertEqual(claimed['id'],task['id'])
        with self.db() as db:
            revoked=h.decision(db,1,row['id'],{'action':'revoke','expected_revision':approved['revision'],'sha256':row['sha256'],'plan_digest':row['plan_digest']})
            flow.review_decision(db,revoked,'revoke',1)
        with self.assertRaises(h.Rejected):self.op('validate',self.pins(claimed))

    def test_linked_review_cannot_be_approved_using_queue_button_first(self):
        row,task=self.bound_handoff()
        with self.db() as db,self.assertRaises(h.Rejected):flow.approve(db,task['id'],task['revision'],1)

    def test_unchanged_context_refresh_preserves_approval_and_live_task_binding(self):
        from questlog_handoff_reviews import context,execution
        from sqlalchemy import select
        row,task=self.bound_handoff()
        with self.db() as db:
            current=dict(db.execute(select(h.reviews).where(h.reviews.c.id==row['id'])).mappings().one())
            refreshed=context.request_refresh(db,current)
            refreshed=h.public(refreshed)
            self.assertTrue(execution.require_approvable(db,refreshed)['approval_available'])
            approved=h.decision(db,1,row['id'],{'action':'approve','expected_revision':refreshed['revision'],
                'sha256':row['sha256'],'plan_digest':row['plan_digest']})
            flow.review_decision(db,approved,'approve',1)
            current=dict(db.execute(select(h.reviews).where(h.reviews.c.id==row['id'])).mappings().one())
            context.request_refresh(db,current)
        claimed=self.op('claim')['task']
        self.assertEqual(claimed['id'],task['id'])

    def test_new_prepare_cannot_reuse_old_task_even_with_identical_plan_digest(self):
        from sqlalchemy import select
        row,task=self.bound_handoff()
        with self.db() as db:
            again=h.decision(db,1,row['id'],{'action':'prepare','expected_revision':row['revision'],
                'sha256':row['sha256'],'plan':row['plan']})
            current=dict(db.execute(select(h.reviews).where(h.reviews.c.id==row['id'])).mappings().one())
            self.assertFalse(flow.review_binding_matches(db,flow.metadata(db,task['id']),current))

    def test_queue_failure_rolls_back_the_human_handoff_decision(self):
        from sqlalchemy import select
        row,task=self.bound_handoff()
        with self.assertRaises(h.Rejected):
            with self.db() as db:
                rejected=h.decision(db,1,row['id'],{'action':'reject','expected_revision':row['revision'],
                    'sha256':row['sha256'],'plan_digest':row['plan_digest']})
                flow.review_decision(db,rejected,'reject',1,'')
        with self.db() as db:
            self.assertEqual(db.execute(select(h.reviews.c.status).where(h.reviews.c.id==row['id'])).scalar_one(),'ready')
            self.assertEqual(s.latest(db,'dispatcher_task',task['id'])['state'],'pending_approval')

    def test_new_owner_mutations_keep_csrf_and_worker_key_is_not_admin(self):
        from django.middleware.csrf import CsrfViewMiddleware
        from django.test import RequestFactory
        request=RequestFactory().post('/api/admin/questlog-dispatcher/workflow/',data='{}',content_type='application/json',secure=True)
        self.assertEqual(CsrfViewMiddleware(lambda _request:None).process_view(request,views.workflow_admin,[],{}).status_code,403)
        body={'version':flow.VERSION,'operation':'approve','operation_id':str(__import__('uuid').uuid4()),'payload':{}}
        with patch.object(views,'session',self.db):reply=views.worker(self.signed(body))
        self.assertEqual(reply.status_code,400)

    def test_fyi_and_unbound_old_approval_do_not_create_work(self):
        row=self.ready_handoff()
        with self.db() as db:
            approved=h.decision(db,1,row['id'],{'action':'approve','expected_revision':row['revision'],'sha256':row['sha256'],'plan_digest':row['plan_digest']})
            flow.review_decision(db,approved,'approve',1)
            self.assertEqual(s.all_latest(db,'dispatcher_task'),[])

    def test_reject_linked_handoff_delivers_reason_without_execution(self):
        row,task=self.bound_handoff()
        with self.db() as db:
            rejected=h.decision(db,1,row['id'],{'action':'reject','expected_revision':row['revision'],'sha256':row['sha256'],
                'plan_digest':row['plan_digest'],'reason':'Use the correct release.'})
            flow.review_decision(db,rejected,'reject',1,'Use the correct release.')
            self.assertEqual(flow.metadata(db,task['id'])['reason'],'Use the correct release.')
        self.assertIsNone(self.op('claim')['task'])

    def test_candidate_action_and_source_hash_cannot_diverge_from_review(self):
        row=self.ready_handoff()
        for changes in ({'artifact_sha256':'b'*64},{'action':'implement'},{'instructions':'Other command'}):
            candidate={**self.assignment('review'),'instructions':row['plan']['command'],**changes}
            with self.db() as db,self.assertRaises(h.Rejected):flow.bind_review(db,row['id'],row['revision'],row['plan_digest'],candidate,1)

    def test_disabled_worker_blocks_workflow_approval(self):
        task=self.propose()['proposal']
        with self.db() as db:
            worker=d.registered(db,self.worker['worker_id']);s.bump(db,'dispatcher_worker',worker,enabled=False)
        with self.db() as db,self.assertRaises(h.Rejected):flow.approve(db,task['id'],task['revision'],1)

    def test_nullable_parent_ids_are_not_falsy_type_bypasses(self):
        for value in (0,False,'',[],{}):
            with self.subTest(value=value),self.assertRaises(h.Rejected):self.propose(parent=value)

    def test_multiple_approved_requests_keep_fifo_and_single_worktree_execution(self):
        first=self.propose()['proposal'];second=self.propose()['proposal']
        with self.db() as db:
            flow.approve(db,second['id'],second['revision'],1)
            flow.approve(db,first['id'],first['revision'],1)
        active=self.start();self.assertEqual(active['id'],first['id'])
        with self.assertRaises(h.Rejected):self.op('claim')
        self.finish(active)
        self.assertEqual(self.op('claim')['task']['id'],second['id'])

    def test_rejection_can_authorize_planning_only_not_the_rejected_action(self):
        candidate=self.assignment('install');task=self.propose(candidate)['proposal']
        with self.db() as db:
            flow.reject(db,task['id'],task['revision'],1,'Explain verification.')
            meta=flow.metadata(db,task['id']);payload={'task_id':task['id'],'expected_revision':meta['revision'],'checks':['unit_checks']}
            op_id=str(__import__('uuid').uuid4())
            planned=flow.run(db,self.worker['worker_id'],'plan_revision',op_id,payload)['revision_task']
            replay=flow.run(db,self.worker['worker_id'],'plan_revision',op_id,payload)
            self.assertEqual(replay['revision_task']['id'],planned['id']);self.assertFalse(replay['execution_authorized'])
        self.assertEqual(planned['action'],'review');self.assertIsNone(planned['deployment'])
        with self.assertRaises(h.Rejected):self.propose(candidate,replaces=task['id'])
        active=self.start();self.assertEqual(active['id'],planned['id']);self.finish(active)
        revised=self.propose(candidate,replaces=task['id'])['proposal']
        self.assertEqual(revised['state'],'pending_approval');self.assertIsNone(self.op('claim')['task'])

    def test_wow_revision_planning_preserves_explicit_edition(self):
        candidate=self.assignment('review');candidate['instructions']='Edition: Retail\nReview this item.'
        task=self.propose(candidate)['proposal']
        with self.db() as db:
            flow.reject(db,task['id'],task['revision'],1,'Clarify the source.')
            meta=flow.metadata(db,task['id'])
            planned=flow.run(db,self.worker['worker_id'],'plan_revision',str(__import__('uuid').uuid4()),
                {'task_id':task['id'],'expected_revision':meta['revision'],'checks':['unit_checks']})['revision_task']
        self.assertTrue(planned['instructions'].startswith('Edition: Retail\n'))

    def test_revision_planning_expiry_cannot_be_renewed_from_static_feedback(self):
        task=self.propose()['proposal']
        with self.db() as db:
            flow.reject(db,task['id'],task['revision'],1,'Clarify.')
            meta=flow.metadata(db,task['id']);stamp=meta['decision_at']
        with patch.object(flow.time,'time',return_value=stamp+3601),self.db() as db,self.assertRaises(h.Rejected):
            flow.run(db,self.worker['worker_id'],'plan_revision',str(__import__('uuid').uuid4()),
                {'task_id':task['id'],'expected_revision':meta['revision'],'checks':['unit_checks']})

    def test_new_envelope_does_not_turn_legacy_operations_into_proposals(self):
        for version,operation in ((flow.VERSION,'claim'),(w.VERSION,'propose')):
            request={'version':version,'operation':operation,'operation_id':str(__import__('uuid').uuid4()),'payload':{}}
            with patch.object(views,'session',self.db):reply=views.worker(self.signed(request))
            self.assertEqual(reply.status_code,400)

    def test_signed_workflow_envelope_preserves_legacy_reply_contract(self):
        body={'version':flow.VERSION,'operation':'propose','operation_id':str(__import__('uuid').uuid4()),
            'payload':{'candidate':self.assignment('review'),'parent_task_id':None,'replaces_task_id':None}}
        with patch.object(views,'session',self.db):reply=views.worker(self.signed(body))
        self.assertEqual(reply.status_code,200);self.assertEqual(__import__('json').loads(reply.content)['version'],flow.VERSION)
        legacy=self.op('poll');self.assertNotIn('feedback',legacy)

    def test_exact_workflow_contract_validates_real_envelopes_and_reply(self):
        from jsonschema import Draft202012Validator
        from .workflow_contracts import openapi
        doc=openapi();schemas=doc['components']['schemas']
        def validate(name,value):Draft202012Validator({'$ref':'#/components/schemas/'+name,'components':doc['components']}).validate(value)
        candidate=self.assignment('review');request={'version':flow.VERSION,'operation':'propose',
            'operation_id':str(__import__('uuid').uuid4()),'payload':{'candidate':candidate,'parent_task_id':None,'replaces_task_id':None}}
        validate('WorkflowRequest',request)
        reply=self.propose(candidate);validate('WorkflowReply',reply)
        task=reply['proposal']
        with self.db() as db:
            flow.reject(db,task['id'],task['revision'],1,'Supply missing checks.')
            feedback=flow.run(db,self.worker['worker_id'],'feedback',str(__import__('uuid').uuid4()),{})
            validate('WorkflowReply',feedback)
            received=flow.run(db,self.worker['worker_id'],'feedback_received',str(__import__('uuid').uuid4()),
                {'task_id':task['id'],'expected_revision':feedback['feedback'][0]['revision']})
            validate('WorkflowReply',received)
            self.assertEqual(len(s.all_latest(db,'dispatcher_task')),1)

    def test_rejected_install_revision_keeps_parent_link_and_requires_fresh_decision(self):
        self.create('review');started=self.start();self.finish(started)
        candidate=self.assignment('install',dependencies=[started['id']]);first=self.propose(candidate,parent=started['id'])['proposal']
        with self.db() as db:flow.reject(db,first['id'],first['revision'],1,'Use a rollback procedure.')
        revised=copy.deepcopy(candidate);revised['deployment']['rollback_steps']='Use the reviewed pinned rollback procedure.'
        new=self.propose(revised,parent=started['id'],replaces=first['id'])['proposal']
        with self.db() as db:self.assertEqual(s.latest(db,'dispatcher_task',started['id'])['follow_on_id'],new['id'])
        self.assertEqual(new['state'],'pending_approval');self.assertIsNone(self.op('claim')['task'])
