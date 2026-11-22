import json
from pathlib import Path
import tempfile
import unittest
from .bootstrap import durable_thread,NOTE
from .state import Halt

class BootstrapTests(unittest.TestCase):
    def fixture(self):
        events=[]
        class Native:
            profile='questlog_executor'
            def __init__(self,*args):events.append('open')
            def call(self,method,params):
                events.append((method,params))
                if method=='thread/start':return {'thread':{'id':'fixture-thread','ephemeral':False,'path':'/fixture/rollout'}}
                if method=='thread/inject_items':return {}
                if method=='thread/resume':return {'thread':{'id':'fixture-thread'},'cwd':'/fixture/source',
                    'approvalPolicy':'never','activePermissionProfile':{'id':self.profile}}
                raise AssertionError(method)
            def close(self):events.append('close')
        config={'source_roots':['/fixture/source'],'codex_binary':'/fixture/codex','codex_sha256':'a'*64,
            'state_dir':'/fixture/private','runtime_dir':'/fixture/runtime'}
        return config,Native,events

    def test_bootstrap_is_local_and_verified_in_a_new_process(self):
        c,rpc,events=self.fixture()
        with tempfile.TemporaryDirectory() as directory:
            result=durable_thread(c,Path(directory)/'intent.json',rpc)
        calls=[e[0] for e in events if isinstance(e,tuple)]
        self.assertEqual(calls,['thread/start','thread/inject_items','thread/resume'])
        self.assertEqual(events[3:5],['close','open'])
        self.assertEqual(result['phase'],'verified_after_process_exit')
        self.assertFalse(result['model_turn_started'])
        self.assertEqual(events[2][1]['items'][0]['content'][0]['text'],NOTE)

    def test_existing_intent_never_creates_a_second_thread(self):
        c,rpc,events=self.fixture()
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'intent.json';p.write_text('{}')
            with self.assertRaisesRegex(Halt,'requires_reconciliation'):durable_thread(c,p,rpc)
        self.assertEqual(events,[])

    def test_reopen_failure_keeps_identity_for_reconciliation(self):
        c,rpc,events=self.fixture()
        class Missing(rpc):
            def call(self,method,params):
                if method=='thread/resume':raise Halt('missing_after_exit')
                return super().call(method,params)
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'intent.json'
            with self.assertRaisesRegex(Halt,'missing_after_exit'):durable_thread(c,p,Missing)
            self.assertEqual(json.loads(p.read_text())['thread_id'],'fixture-thread')
            self.assertNotEqual(json.loads(p.read_text())['phase'],'verified_after_process_exit')
