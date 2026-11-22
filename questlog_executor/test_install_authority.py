import json,tempfile,unittest,uuid
from pathlib import Path
from unittest.mock import Mock,patch
from .install_authority import InstallerAuthority
from .state import Journal,Halt,digest
from .transport import FIELDS,V1

class InstallerAuthorityTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.journal=Journal(Path(self.temp.name)/'requests.sqlite3');self.addCleanup(self.journal.close)
        self.profile={k:str(uuid.uuid4()) for k in ('worker_id','device_id','chat_id','lock_id')}
        self.profile.update(team='server_b',repository='public-test',worktree='/test/source',public_key='0'*64,
            allowed_actions=['review','install'],recipes={'core-product-install':'a'*64},enabled=True,verification_sha256=None)
        self.task={**{k:self.profile[k] for k in ('worker_id','device_id','chat_id','lock_id','team','repository','worktree')},
            'id':str(uuid.uuid4()),'dispatch_id':str(uuid.uuid4()),'state':'running','action':'install',
            'artifact_sha256':'b'*64,'instructions':'Exact approved test installation.','checks':['bytes'],
            'dependencies':[],'timeout_seconds':300,'recipe_id':'core-product-install','recipe_sha256':'a'*64,
            'deployment':{'package_version':'test'},'lease_id':str(uuid.uuid4()),'fence':1}
        self.task['binding_digest']=digest({k:v for k,v in self.profile.items() if k not in ('enabled','verification_sha256')})
        self.task['instructions_digest']=digest({k:self.task[k] for k in FIELDS})
        self.headers={'X-QuestLog-Validation-Clock':'request-start-monotonic-v1',
            'X-QuestLog-Validation-Remaining-Seconds':'15','Cache-Control':'private, no-store'}
        self.reply={'version':V1,'task':self.task,'execution_authorized':True}
    def client(self):
        reply=Mock();reply.__enter__=Mock(return_value=reply);reply.__exit__=Mock(return_value=False)
        reply.headers=self.headers;reply.read.return_value=json.dumps(self.reply).encode()
        opener=Mock();opener.open.return_value=reply
        client=InstallerAuthority(self.profile,{},self.journal,opener=opener);client.signer=Mock();client.signer.sign.return_value=b'0'*64
        return client,opener
    def test_real_time_metadata_and_unchanged_fence_are_required(self):
        client,opener=self.client();self.assertGreater(client.live(self.task),0)
        request=opener.open.call_args[0][0]
        self.assertIsNone(request.get_header('Cookie'));self.assertTrue(request.full_url.startswith('https://questlog.casual-heroes.com/'))
        self.assertIn('X-questlog-signature',request.headers)
    def test_root_client_cannot_claim_approve_report_or_restart(self):
        client,opener=self.client()
        for operation in ['claim','approve','report','restart']:
            with self.assertRaisesRegex(Halt,'operation_forbidden'):client.call('test',operation,{})
        opener.open.assert_not_called()
    def test_replay_cache_or_wrong_live_clock_is_never_authority(self):
        for mutation in ['replayed','cache','clock','budget']:
            with self.subTest(mutation=mutation):
                reply=dict(self.reply);headers=dict(self.headers)
                if mutation=='replayed':reply['replayed']=True
                elif mutation=='cache':headers['Cache-Control']='public'
                elif mutation=='clock':headers['X-QuestLog-Validation-Clock']='other'
                else:headers['X-QuestLog-Validation-Remaining-Seconds']='999'
                with patch.object(self,'reply',reply),patch.object(self,'headers',headers):
                    client,_=self.client()
                    with self.assertRaises(Halt):client.live(self.task)
    def test_task_identity_and_payload_are_independently_verified(self):
        client,_=self.client()
        for change in [{'worker_id':str(uuid.uuid4())},{'instructions':'changed text'},{'recipe_sha256':'f'*64}]:
            with self.assertRaises(Halt):client.task({**self.task,**change})
