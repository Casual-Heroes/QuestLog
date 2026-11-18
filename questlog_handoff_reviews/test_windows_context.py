"""CRLF/hash fidelity, source-only legacy metadata and metadata-card regressions."""
import hashlib,json
from unittest.mock import patch
from django.test import SimpleTestCase
from sqlalchemy import select,func
from . import context as c,store as s,views,worker
from .tests import ReviewTests
from .test_context import envelope,descriptor

def sha(text):return hashlib.sha256(text.encode()).hexdigest()
def document(text):return {'state':'available','text':text,'sha256':sha(text)}

def intent(artifact_sha):
    return {'schema':'alfador.handoff-intent.candidate.v1','artifact':'synthetic.zip','sha256':artifact_sha,
        'sender_team':'ffxiv-addon','recipients':['server-b-core','windows-desktop','server-a-reference'],
        'kind':'implementation_request','intention':'Review and integrate matched source; not an installer.',
        'instructions':'README.md inside archive','targets':['Isolated development worktrees'],
        'expected_response':'Source review and test evidence','status':'source_only','supersedes':None,
        'auto_execute':False,'installation_available':False,'approval_boundary':'No installation or restart.',
        'rollback':'No live changes.','next_owner':'Core then Desktop/add-on.'}

class WindowsContextTests(SimpleTestCase):
    setUp=ReviewTests.setUp
    db=ReviewTests.db
    http=ReviewTests.http

    def test_crlf_json_preserves_exact_hash_and_readable_text(self):
        text=json.dumps({'schema':'synthetic.report.v1','summary':'Readable source report.'},indent=2).replace('\n','\r\n')
        value=c.interpret(sha(text),envelope(text=text))
        self.assertEqual(value['document_text'],text);self.assertEqual(value['artifact_sha256'],sha(text))
        self.assertEqual(value['document_state'],'available');self.assertEqual(value['errors'],[])
        self.assertNotEqual(sha(text),sha(text.replace('\r\n','\n')))

    def test_bare_carriage_return_and_other_controls_stay_rejected(self):
        self.assertTrue(c.safe_text('a\r\nb',100))
        for text in ('a\rb','a\x00b','a\x1bb','a\u202eb'):
            with self.subTest(text=repr(text)):self.assertFalse(c.safe_text(text,100))

    def test_source_only_legacy_intent_is_reviewable_but_never_installable(self):
        value=envelope();value['intent']=document(json.dumps(intent('a'*64),indent=2).replace('\n','\r\n'))
        result=c.interpret('a'*64,value)
        self.assertEqual(result['kind'],'documentation');self.assertEqual(result['declared_publisher'],'ffxiv-addon')
        self.assertIn('server-b-core',result['declared_recipients']);self.assertFalse(result['approval_ready'])
        self.assertEqual(result['missing_fields'],[]);self.assertEqual(result['errors'],[])
        self.assertIn('not an installer',result['document_summary'])

    def test_changed_or_installable_intent_cannot_authorize(self):
        for replacement in ({'sha256':'b'*64},{'auto_execute':True},{'installation_available':True},{'kind':'install'}):
            value=envelope();value['intent']=document(json.dumps({**intent('a'*64),**replacement}))
            with self.subTest(replacement=replacement):
                result=c.interpret('a'*64,value)
                self.assertEqual(result['kind'],'unknown');self.assertFalse(result['approval_ready']);self.assertTrue(result['errors'])

    def test_contradictory_final_descriptor_does_not_override_source_only(self):
        value=envelope(descriptor('a'*64));value['intent']=document(json.dumps(intent('a'*64)))
        result=c.interpret('a'*64,value)
        self.assertFalse(result['approval_ready']);self.assertIn('Source-only',str(result['errors']))

    def test_capability_report_and_hash_bound_companion_route_without_install(self):
        text=json.dumps({'schema':'alfador.ffxiv.activity-queue-capability-evidence.v1','installed':False,'activated':False,
            'status':'source_candidate_offline_verified_not_live'},indent=2).replace('\n','\r\n')
        support='# Evidence\r\nSender: FFXIV addon development. Recipients: Core/Server B, Desktop, Server A.\r\nSource evidence, no installation.\r\n'
        proof=sha(text)+'  evidence.json\r\n'+sha(support)+'  evidence.md\r\n'
        value=envelope(text=text)
        value.update(support={**document(support),'name':'evidence.md'},support_proof={**document(proof),'name':'evidence.json'})
        result=c.interpret(sha(text),value)
        self.assertEqual(result['kind'],'report');self.assertEqual(result['declared_publisher'],'FFXIV addon development')
        self.assertEqual(result['declared_recipients'],['Core/Server B','Desktop','Server A'])
        self.assertFalse(result['approval_ready']);self.assertEqual(result['errors'],[])
        value['support_proof']['text']=proof.replace(sha(text),'f'*64)
        value['support_proof']['sha256']=sha(value['support_proof']['text'])
        bad=c.interpret(sha(text),value)
        self.assertIsNone(bad['declared_publisher']);self.assertTrue(bad['errors'])

    def test_metadata_not_separate_card_but_history_and_identity_preserved(self):
        with self.db() as db:
            primary,_=s.arrival(db,{**self.event,'path':'synthetic.zip'})
            metadata,_=s.arrival(db,{**self.event,'path':'synthetic.zip.intent.json','sha256':'b'*64})
        result=json.loads(self.http(views.listing,data={'view':'pending'}).content)
        self.assertEqual(result['total'],1);self.assertEqual(result['reviews'][0]['id'],primary['id'])
        self.assertEqual(result['reviews'][0]['supporting_metadata'][0]['id'],metadata['id'])
        linked=json.loads(self.http(views.listing,data={'view':'pending','selected':metadata['id']}).content)
        self.assertEqual(linked['reviews'][0]['id'],primary['id'])
        with self.db() as db:
            self.assertEqual(db.execute(select(func.count()).select_from(s.reviews)).scalar_one(),2)
        self.assertEqual(self.http(views.history,identity=metadata['id']).status_code,200)

    def test_new_metadata_arrivals_are_audited_not_installation_requests(self):
        source={'generation':'1:2','position':100,'lines':[json.dumps({**self.event,'path':'synthetic.zip'+suffix})
            for suffix in ('.review.json','.intent.json','.handoff.json','.sha256')]}
        with patch.object(worker,'session',self.db),patch('questlog_handoff_reviews.transport.fetch',return_value=source):
            result=worker.poll()
        self.assertEqual(result['imported'],0)
        with self.db() as db:
            self.assertEqual(db.execute(select(func.count()).select_from(s.reviews)).scalar_one(),0)
            self.assertEqual(db.execute(select(func.count()).select_from(s.events).where(s.events.c.action=='supporting_metadata_received')).scalar_one(),4)
