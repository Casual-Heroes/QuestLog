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

    def decision(self,action='approve'):
        row=self.arrived();description=descriptor(row['sha256']);description['recipients']=['server-b-core','windows-desktop']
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
        self.decision()
        with patch('app.alfador_tracker.database.session',self.db),patch('questlog_handoff_reviews.transport.publish_decisions',side_effect=ValueError('unavailable')):
            with self.assertRaises(ValueError):b.run()
        with self.db() as db:self.assertEqual(len(b.outbound(db)),1)

    def test_wrong_transport_digest_not_recorded(self):
        self.decision()
        with patch('app.alfador_tracker.database.session',self.db),patch('questlog_handoff_reviews.transport.publish_decisions',return_value={}):
            with self.assertRaises(s.Rejected):b.run()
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
