"""Decision -> shared exchange -> correlated response, using isolated fixtures."""
import hashlib
import json
from pathlib import Path
import tempfile
from unittest.mock import patch
from sqlalchemy import select
from . import tests as fixture,store as s,context as c,bridge as b
from .test_context import descriptor,envelope
from scripts.handoff_team_reply import write_reply
from scripts.receive_handoff_decisions import scan
from django.test import SimpleTestCase

class BridgeTests(SimpleTestCase):
    setUp=fixture.ReviewTests.setUp
    db=fixture.ReviewTests.db
    arrived=fixture.ReviewTests.arrived
    decide=fixture.ReviewTests.decide

    def test_related_review_reports_running_and_only_verified_completion_on_parent(self):
        from uuid import uuid4

        self.decision('acknowledge')
        with self.db() as db:
            packet = b.outbound(db)[0]
        self.dispatch()
        task_id, child_id = str(uuid4()), str(uuid4())
        task = {'id':task_id, 'state':'running', 'revision':2, 'team':'server_b', 'action':'review'}
        with self.db() as db:
            parent = db.execute(select(s.reviews).where(s.reviews.c.id==packet['review_id'])).mappings().one()
            b.record(db, parent, b.RELATED_WORK, {'decision_id':packet['decision_id'],
                'child_review_id':child_id, 'task_id':task_id, 'recipient':'server_b'})
        result = {child_id:{'task_id':task_id,'receipt_name':'signed-result.json','receipt_sha256':'f'*64}}
        with patch('questlog_dispatcher.state.latest', return_value=task), \
             patch('questlog_dispatcher.workflow.metadata', return_value={'review_id':child_id}), \
             patch('questlog_handoff_reviews.execution.verified_completions', return_value={}) as verify:
            with self.db() as db:
                self.assertEqual(b.report_related_work(db), 1)
                self.assertEqual(b.report_related_work(db), 0)
                task.update(state='completed', revision=3)
                self.assertEqual(b.report_related_work(db), 0)
                verify.return_value = result
                self.assertEqual(b.report_related_work(db), 1)
                self.assertEqual(b.report_related_work(db), 0)
                parent = b.attach(db, [{'id':packet['review_id'],'status':'acknowledged'}])[0]
                reply = parent['followup']['team_reports'][0]
                self.assertEqual(reply['status'], 'in_progress')
                self.assertIn('QuestLog verified the worker result', reply['summary'])
                self.assertEqual(reply['result_artifacts'][0]['name'], 'signed-result.json')

    def test_linked_evidence_files_automatically_without_hiding_real_work(self):
        from .supporting import visible

        self.decision('acknowledge')
        with self.db() as db:
            packet = b.outbound(db)[0]
        self.dispatch()
        response = self.response(packet, 'in_progress')
        body = '{"check":"passed"}'
        pin = hashlib.sha256(body.encode()).hexdigest()
        response['result_artifacts'] = [
            {'name':'evidence.json','sha256':pin},
            {'name':'wrong-hash.json','sha256':'f'*64},
            {'name':'runnable.json','sha256':pin},
        ]
        name = f"QUESTLOG-RESPONSE-{packet['decision_id']}-server_b-1.json"
        with self.db() as db:
            receipt, _ = s.arrival(db, {**self.event, 'path':name})
            self.assertTrue(b.accept_response(db, response, receipt))
            rows = {}
            for path in ('evidence.json', 'other/evidence.json', 'wrong-hash.json', 'runnable.json'):
                row, _ = s.arrival(db, {**self.event, 'path':path, 'sha256':pin, 'bytes':len(body)})
                info = descriptor(pin) if path == 'runnable.json' else None
                c.save(db, row['id'], pin, c.interpret(pin, envelope(info, body)))
                rows[path] = row['id']
            self.assertEqual(b.file_result_evidence(db), 1)
            self.assertEqual(b.file_result_evidence(db), 0)
            open_ids = set(db.execute(select(s.reviews.c.id).where(visible())).scalars())
            self.assertNotIn(rows['evidence.json'], open_ids)
            self.assertTrue({rows[p] for p in rows if p != 'evidence.json'} <= open_ids)
            audit = db.execute(select(s.events.c.plan_json).where(
                s.events.c.review_id == rows['evidence.json'],
                s.events.c.action == 'supporting_result_filed')).scalar_one()
            self.assertEqual(s.decode(audit)['parent_review_ids'], [packet['review_id']])

    def test_archived_message_is_hidden_and_cannot_publish_but_new_decisions_can(self):
        from .supporting import visible
        row=self.decision('acknowledge')
        with self.db() as db:
            packet=b.outbound(db)[0]
            current=db.execute(select(s.reviews).where(s.reviews.c.id==row['id'])).mappings().one()
            b.record(db,current,b.ARCHIVED,{'decision_id':packet['decision_id']},revision=packet['review_revision'])
            self.assertEqual(b.outbound(db),[])
            self.assertEqual(b.queue_ids(db,visible(),{},1001),(set(),set()))
            self.assertTrue(b.attach(db,[s.public(current)])[0]['followup']['message']['archived'])
            with self.assertRaisesRegex(s.Rejected,'decision_delivery_archived'):
                b.retry_delivery(db,row['id'],packet['decision_id'])
            self.assertEqual(current['status'],'acknowledged')
            s.decision(db,1,row['id'],{'action':'acknowledge','expected_revision':current['revision'],
                'sha256':current['sha256'],'plan_digest':current['plan_digest']},1002)
            self.assertNotEqual(b.outbound(db)[0]['decision_id'],packet['decision_id'])
            self.assertEqual(b.queue_ids(db,visible(),{},1003),({row['id']},set()))

    def test_live_bridge_waits_for_every_team_and_clears_completed_message(self):
        from .supporting import visible
        from sqlalchemy import update
        import time
        row=self.decision('acknowledge')
        now=int(time.time())
        with self.db() as db:
            packet=b.outbound(db)[0]
            db.execute(update(s.events).where(s.events.c.id==packet['decision_id']).values(created_at=now))
            packet=b.outbound(db)[0]
            self.assertEqual(b.queue_ids(db,visible(),{},now),({row['id']},set()))
        self.dispatch()
        with self.db() as db:
            self.assertEqual(b.queue_ids(db,visible(),{},now+b.IDLE_SECONDS+5),(set(),{row['id']}))
            self.assertEqual(b.queue_ids(db,visible(),{row['id']:{}},now),(set(),set()))
            # A report can arrive after a document refresh bumped the handoff revision.
            db.execute(update(s.reviews).where(s.reviews.c.id==row['id']).values(revision=packet['review_revision']+1))
            b.accept_response(db,{**self.response(packet,'completed'),
                'result_artifacts':[{'name':'result.json','sha256':'e'*64}]})
            self.assertEqual(b.queue_ids(db,visible(),{},now),({row['id']},set()))
            b.accept_response(db,{**self.response(packet,'completed'),'recipient':'desktop',
                'result_artifacts':[{'name':'desktop.json','sha256':'f'*64}]})
            self.assertEqual(b.queue_ids(db,visible(),{},now),(set(),set()))

    def test_server_a_receipt_requires_exact_local_decision(self):
        self.decision('acknowledge',recipients=['server-a'])
        with self.db() as db:packet=b.outbound(db)[0]
        self.dispatch()
        raw=(json.dumps(packet,sort_keys=True,separators=(',',':'))+'\n').encode()
        with tempfile.TemporaryDirectory() as directory, self.db() as db:
            inbox=Path(directory)
            path=inbox/next(iter(self.deliver([packet])))
            self.assertEqual(b.receive_server_a(db,inbox),0)
            path.write_bytes(raw+b' ')
            self.assertEqual(b.receive_server_a(db,inbox),0)
            path.write_bytes(raw)
            self.assertEqual(b.receive_server_a(db,inbox),1)
            self.assertEqual(b.receive_server_a(db,inbox),0)

    def decision(self,action='approve',recipients=None):
        row=self.arrived();description=descriptor(row['sha256']);description['recipients']=['server-b-core','windows-desktop']
        if recipients is not None:description['recipients']=recipients
        if action=='acknowledge':description.update(kind='documentation',requested_action='acknowledge')
        with self.db() as db:c.configure(db,True);c.save(db,row['id'],row['sha256'],c.interpret(row['sha256'],envelope(description)))
        with self.db() as db:row=dict(db.execute(select(s.reviews).where(s.reviews.c.id==row['id'])).mappings().one())
        if action=='approve':
            row=self.decide(row,'prepare',plan={key:description[source] for key,source in (
                ('summary','summary'),('action','requested_action'),('target','target'),('command','proposed_command'))})
        self.decide(row,action,plan_digest=row['plan_digest'])
        return row

    @staticmethod
    def deliver(packets):
        return {'QUESTLOG-DECISION-'+p['decision_id']+'.json':hashlib.sha256((json.dumps(p,sort_keys=True,separators=(',',':'))+'\n').encode()).hexdigest() for p in packets}

    def dispatch(self):
        with patch('app.alfador_tracker.database.session',self.db),patch('questlog_handoff_reviews.transport.publish_decisions',side_effect=self.deliver):
            return b.run()

    def response(self,packet,status='received',sequence=1):
        return {'schema':b.RESPONSE,'decision_id':packet['decision_id'],
            'decision_sha256':next(iter(self.deliver([packet]).values())),
            'review_id':packet['review_id'],'review_revision':packet['review_revision'],
            'artifact_sha256':packet['artifact_sha256'],'recipient':'server_b','sequence':sequence,
            'status':status,'summary':'Team report, not runtime acceptance.','result_artifacts':[]}

    def test_acknowledgement_is_dispatched_once_not_execution(self):
        self.decision('acknowledge')
        with self.db() as db:packets=b.outbound(db)
        self.assertEqual(packets[0]['decision'],'acknowledge');self.assertFalse(packets[0]['execution_authorized'])
        self.assertEqual(packets[0]['recipients'],['desktop','server_b'])
        self.assertEqual(self.dispatch()['exchange_published'],1);self.assertEqual(self.dispatch()['exchange_published'],0)

    def test_decision_delivery_is_not_receipt_or_completion(self):
        self.decision('acknowledge')
        with self.db() as db:packet=b.outbound(db)[0]
        self.dispatch()
        def progress():
            with self.db() as db:return b.attach(db,[{'id':packet['review_id'],'status':'acknowledged'}])[0]['followup']['progress']
        self.assertEqual(progress()['state'],'awaiting_receipt')
        with self.db() as db:b.accept_response(db,self.response(packet))
        self.assertEqual(progress()['state'],'awaiting_receipt')  # Desktop has not received it.
        with self.db() as db:b.accept_response(db,{**self.response(packet),'recipient':'desktop'})
        self.assertEqual(progress()['state'],'received_not_completed')
        self.assertFalse(progress()['installation_verified'])

    def test_old_completion_does_not_complete_a_later_owner_decision(self):
        self.decision('acknowledge')
        with self.db() as db:packet=b.outbound(db)[0]
        self.dispatch()
        for recipient in ('desktop','server_b'):
            with self.db() as db:b.accept_response(db,{**self.response(packet,'completed'),
                'recipient':recipient,'result_artifacts':[{'name':'synthetic.json','sha256':'e'*64}]})
        with self.db() as db:
            row=dict(db.execute(select(s.reviews).where(s.reviews.c.id==packet['review_id'])).mappings().one())
            self.assertTrue(b.attach(db,[dict(row)])[0]['followup']['progress']['completion_reported'])
        self.decide(row,'request_info',plan_digest=row['plan_digest'])
        with self.db() as db:
            value=b.attach(db,[{'id':packet['review_id'],'status':'needs_info'}])[0]['followup']['progress']
        self.assertEqual(value['state'],'awaiting_sender_details');self.assertFalse(value['completion_reported'])

    def test_expired_approval_without_result_is_unverified_not_done(self):
        self.decision()
        with self.db() as db:packet=b.outbound(db)[0]
        self.dispatch()
        with self.db() as db:
            value=b.attach(db,[{'id':packet['review_id'],'status':'expired'}])[0]['followup']['progress']
        self.assertEqual(value['state'],'approval_expired_unverified');self.assertFalse(value['completion_reported'])

    def test_delivery_error_is_retryable_without_false_delivery(self):
        row=self.decision('acknowledge')
        with self.db() as db:original=b.outbound(db)[0]
        with patch('app.alfador_tracker.database.session',self.db),patch('questlog_handoff_reviews.transport.publish_decisions',side_effect=ValueError('handoff_source_timeout')):
            self.assertEqual(b.run()['delivery_failed'],1)
        with self.db() as db:
            status=s.public(db.execute(select(s.reviews).where(s.reviews.c.id==row['id'])).mappings().one())
            message=b.attach(db,c.attach(db,[status]))[0]['followup']['message']
            self.assertFalse(message['published'])
            self.assertEqual(message['reason'],'handoff_source_timeout')
            self.assertTrue(message['can_retry'])
        with patch('questlog_handoff_reviews.transport.publish_decisions',side_effect=self.deliver) as publish:
            with self.db() as db:
                self.assertEqual(b.retry_delivery(db,row['id'],original['decision_id']),{'delivery':'published'})
                self.assertEqual(b.retry_delivery(db,row['id'],original['decision_id']),{'delivery':'published'})
            publish.assert_called_once_with([original])
        with self.db() as db:
            revised=db.execute(select(s.reviews).where(s.reviews.c.id==row['id'])).mappings().one()
            self.assertEqual(revised['status'],'acknowledged')
            self.assertEqual(revised['revision'],original['review_revision'])

    def test_wrong_transport_digest_not_recorded(self):
        self.decision()
        with patch('app.alfador_tracker.database.session',self.db),patch('questlog_handoff_reviews.transport.publish_decisions',return_value={}):
            self.assertEqual(b.run()['delivery_failed'],1)
        with self.db() as db:self.assertEqual(len(b.outbound(db)),1)

    def test_return_response_correlated_and_deduplicated(self):
        self.decision()
        with self.db() as db:packet=b.outbound(db)[0]
        self.dispatch();value=self.response(packet)
        with self.db() as db:self.assertTrue(b.accept_response(db,value))
        with self.db() as db:self.assertFalse(b.accept_response(db,value))
        with self.db() as db:
            data=b.attach(db,[{'id':packet['review_id']}])[0]['followup']
            self.assertEqual(data['team_reports'][0]['status'],'received')
            self.assertFalse(data['execution_supported'])

    def test_wrong_team_hash_or_review_rejected(self):
        self.decision()
        with self.db() as db:packet=b.outbound(db)[0]
        self.dispatch()
        for replacement in ({'recipient':'addon'},{'decision_sha256':'d'*64},{'artifact_sha256':'f'*64},
                {'review_id':'00000000-0000-0000-0000-000000000001'}):
            with self.subTest(replacement=replacement),self.db() as db,self.assertRaises(s.Rejected):
                b.accept_response(db,{**self.response(packet),**replacement})

    def test_replay_conflict_and_completion_evidence(self):
        self.decision()
        with self.db() as db:packet=b.outbound(db)[0]
        self.dispatch();value=self.response(packet)
        with self.db() as db:b.accept_response(db,value)
        with self.db() as db,self.assertRaises(s.Rejected):b.accept_response(db,{**value,'summary':'Conflicting replay'})
        with self.db() as db,self.assertRaises(s.Rejected):b.accept_response(db,self.response(packet,'completed',2))
        done={**self.response(packet,'completed',2),'result_artifacts':[{'name':'tests.json','sha256':'e'*64}]}
        with self.db() as db:b.accept_response(db,done)
        with self.db() as db,self.assertRaises(s.Rejected):b.accept_response(db,self.response(packet,'in_progress',3))

    def test_missing_recipient_is_not_guessed(self):
        self.assertEqual(b.routes({'declared_recipients':['Core source maintainer']},'acknowledge'),['server_b'])
        self.assertEqual(b.routes({'declared_recipients':['Unknown source maintainer']},'acknowledge'),[])
        self.assertEqual(b.routes({'declared_publisher':'unidentified'},'acknowledge'),[])
        self.assertEqual(b.routes({'description':{'publisher':'Server A / QuestLog','recipients':['windows-desktop']}},'request_info'),['server_a'])

    def test_standalone_cross_platform_reply_roundtrip(self):
        self.decision()
        with self.db() as db:packet=b.outbound(db)[0]
        self.dispatch()
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);decision=root/'decision.json'
            decision.write_text(json.dumps(packet,sort_keys=True,separators=(',',':'))+'\n')
            result=write_reply(decision,'server_b','received',1,'Received by the development team.',[],root)
            value=json.loads(Path(result['file']).read_text())
            with self.db() as db:self.assertTrue(b.accept_response(db,value))
            with self.assertRaises(ValueError):write_reply(decision,'addon','received',1,'Wrong recipient.',[],root)
            with self.assertRaises(ValueError):write_reply(decision,'server_b','completed',2,'No evidence supplied.',[],root)

    def test_receiver_only_handles_addressed_packets_and_never_executes(self):
        self.decision('acknowledge')
        with self.db() as db:packet=b.outbound(db)[0]
        self.dispatch()
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);inbox=root/'inbox';outbox=root/'outbox';state=root/'state'
            for path in (inbox,outbox,state):path.mkdir()
            path=inbox/('QUESTLOG-DECISION-'+packet['decision_id']+'.json')
            path.write_text(json.dumps(packet,sort_keys=True,separators=(',',':'))+'\n')
            self.assertEqual(scan(inbox,outbox,state,'addon')['received'],0)
            self.assertEqual(scan(inbox,outbox,state,'server_b')['received'],1)
            self.assertEqual(scan(inbox,outbox,state,'server_b')['received'],0)
            response=json.loads(next(outbox.glob('QUESTLOG-RESPONSE-*.json')).read_text())
            with self.db() as db:self.assertTrue(b.accept_response(db,response))

    def test_old_v1_without_explicit_sender_keeps_exact_hash_binding(self):
        self.decision('acknowledge')
        with self.db() as db:packet=b.outbound(db)[0]
        packet.pop('sender')
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);path=root/'decision.json';path.write_text(json.dumps(packet,sort_keys=True,separators=(',',':'))+'\n')
            result=write_reply(path,'server_b','received',1,'Received original v1 decision.',[],root)
            self.assertEqual(json.loads(Path(result['file']).read_text())['decision_sha256'],hashlib.sha256(path.read_bytes()).hexdigest())
