"""Recovery must prove the exact dispatch never attempted a model turn."""
import copy
import importlib.util
from pathlib import Path
import tempfile
import unittest

spec=importlib.util.spec_from_file_location('clock_fix',Path(__file__).resolve().parents[1]/'deploy/handoff-sync/windows/apply_addon_clock_fix.py')
fix=importlib.util.module_from_spec(spec);spec.loader.exec_module(fix)

class RecoveryTests(unittest.TestCase):
    def setUp(self):
        self.task=dict(id=fix.TASK_ID,dispatch_id=fix.DISPATCH_ID,worker_id=fix.WORKER_ID,chat_id=fix.CHAT_ID,
            binding_digest='a'*64,instructions_digest='b'*64,artifact_sha256='c'*64,lease_id='lease',fence=1,
            turn_id=None,started_at=None,state='reconcile_required')
        self.active=dict(phase='reserved',task=copy.deepcopy(self.task),turn_id=None)
    def test_exact_reserved_dispatch(self):
        fix.require_never_started(self.active,self.task)
    def test_possible_start_is_never_retried(self):
        for phase in ('start_prepared','started','unknown',None):
            with self.subTest(phase=phase),self.assertRaises(RuntimeError):
                fix.require_never_started({**self.active,'phase':phase},self.task)
    def test_local_turn_is_never_retried(self):
        with self.assertRaises(RuntimeError):fix.require_never_started({**self.active,'turn_id':'old-turn'},self.task)
    def test_server_start_or_terminal_state_blocks(self):
        for update in ({'turn_id':'turn'},{'started_at':1},{'state':'completed'},{'state':'failed'}):
            with self.subTest(update=update),self.assertRaises(RuntimeError):
                fix.require_never_started(self.active,{**self.task,**update})
    def test_changed_binding_fence_and_identity_block(self):
        for key in ('id','dispatch_id','worker_id','chat_id','binding_digest','instructions_digest','artifact_sha256','lease_id','fence'):
            with self.subTest(key=key),self.assertRaises(RuntimeError):
                fix.require_never_started(self.active,{**self.task,key:'changed'})
    def test_missing_local_record_blocks(self):
        for value in (None,{}, {'phase':'reserved'}):
            with self.subTest(value=value),self.assertRaises(RuntimeError):fix.require_never_started(value,self.task)
    def test_source_hash_and_path_guards(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'ok.py';source.write_text('pass\n')
            fix.verify_files(root,{'ok.py':fix.digest(source)})
            for name,pin in (('../ok.py','a'*64),('/ok.py','a'*64),('C:evil','a'*64),('ok.py','a'*64)):
                with self.subTest(name=name),self.assertRaises(RuntimeError):fix.verify_files(root,{name:pin})
    def test_symlink_source_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);source=root/'ok.py';source.write_text('pass\n');(root/'link.py').symlink_to(source)
            with self.assertRaises(RuntimeError):fix.verify_files(root,{'link.py':fix.digest(source)})

if __name__=='__main__':unittest.main()
