import hashlib,json,tempfile,unittest,uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,patch
from .install_gate import execute,approved_task
from .state import Halt

class InstallGateTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.root=Path(self.temp.name)
        inputs=self.root/'inputs';inputs.mkdir();self.candidate=inputs/'approved.zip';self.candidate.write_bytes(b'public test package')
        self.task={'id':str(uuid.uuid4()),'dispatch_id':str(uuid.uuid4()),'state':'running','action':'install',
            'recipe_id':'core-product-install','recipe_sha256':'a'*64,'artifact_sha256':hashlib.sha256(self.candidate.read_bytes()).hexdigest(),
            'binding_digest':'b'*64,'instructions_digest':'c'*64}
        self.policy={'recipe_id':self.task['recipe_id'],'recipe_sha256':self.task['recipe_sha256'],
            'artifact_roots':[str(inputs)],'max_archive_bytes':4096,'state_dir':str(self.root/'private')}
        self.request={'operation':'install','task_id':self.task['id'],'dispatch_id':self.task['dispatch_id'],'artifact_path':str(self.candidate)}
        self.client=Mock();self.client.call.return_value=({'task':self.task},None)
        self.adapter=Mock();self.adapter.prepare.return_value={'literal_target':'test program'}

    def test_exact_approved_install_and_verification_do_not_execute_twice(self):
        result=execute(self.policy,self.request,self.client,self.adapter)
        self.assertFalse(result['restart_performed']);self.adapter.install.assert_called_once()
        self.request['operation']='verify';again=execute(self.policy,self.request,self.client,self.adapter)
        self.assertTrue(again['replayed_without_install']);self.adapter.install.assert_called_once()

    def test_no_command_target_restart_or_foreign_dispatch_is_accepted(self):
        for extra in [{'argv':['untrusted']},{'target':'/etc'},{'operation':'restart'},{'dispatch_id':str(uuid.uuid4())}]:
            with self.subTest(extra=extra),self.assertRaises(Halt):execute(self.policy,{**self.request,**extra},self.client,self.adapter)
        self.adapter.install.assert_not_called()

    def test_live_approval_rejection_never_reaches_installer(self):
        self.client.live.side_effect=Halt('fresh_authority_required')
        with self.assertRaises(Halt):execute(self.policy,self.request,self.client,self.adapter)
        self.adapter.prepare.assert_not_called();self.adapter.install.assert_not_called()

    def test_changed_recipe_and_unapproved_task_state_are_rejected(self):
        for change in [{'recipe_sha256':'f'*64},{'state':'queued'},{'action':'review'}]:
            self.client.call.return_value=({'task':{**self.task,**change}},None)
            with self.assertRaises(Halt):execute(self.policy,self.request,self.client,self.adapter)
        self.adapter.install.assert_not_called()

    def test_candidate_path_and_bytes_must_match_registered_input(self):
        outside=self.root/'outside.zip';outside.write_bytes(self.candidate.read_bytes())
        with self.assertRaisesRegex(Halt,'outside_registered_inputs'):execute(self.policy,{**self.request,'artifact_path':str(outside)},self.client,self.adapter)
        self.candidate.write_bytes(b'changed package')
        with self.assertRaisesRegex(Halt,'hash_changed'):execute(self.policy,self.request,self.client,self.adapter)
        self.adapter.install.assert_not_called()

    def test_spool_parent_symlink_race_cannot_redirect_a_root_read(self):
        import os
        inputs=self.candidate.parent;outside=self.root/'outside';outside.mkdir()
        (outside/self.candidate.name).write_bytes(self.candidate.read_bytes())
        original_open=os.open;swapped=[]
        def swap_at_parent_walk(path,flags,*args,**kwargs):
            if path==self.candidate.anchor and not swapped:
                inputs.rename(inputs.with_name('preserved-inputs'));inputs.symlink_to(outside,target_is_directory=True);swapped.append(True)
            return original_open(path,flags,*args,**kwargs)
        with patch('questlog_executor.install_gate.os.open',side_effect=swap_at_parent_walk):
            with self.assertRaises(OSError):execute(self.policy,self.request,self.client,self.adapter)
        self.assertTrue(swapped);self.adapter.prepare.assert_not_called();self.adapter.install.assert_not_called()

    def test_unknown_install_outcome_is_preserved_and_never_replayed(self):
        self.adapter.install.side_effect=Halt('uncertain_child')
        with self.assertRaisesRegex(Halt,'uncertain_child'):execute(self.policy,self.request,self.client,self.adapter)
        with self.assertRaisesRegex(Halt,'uncertain_installation_preserved'):execute(self.policy,self.request,self.client,self.adapter)
        self.adapter.install.assert_called_once()

    def test_revocation_between_staging_and_install_does_not_start_install(self):
        self.client.live.side_effect=[15,Halt('revoked')]
        with self.assertRaisesRegex(Halt,'revoked'):execute(self.policy,self.request,self.client,self.adapter)
        self.adapter.install.assert_not_called()
