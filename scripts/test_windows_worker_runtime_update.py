"""Portable preparation boundaries; Windows native proofs remain separate."""
import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

path=Path(__file__).resolve().parents[1]/'deploy/handoff-sync/windows/prepare_worker_runtime_update.py'
spec=importlib.util.spec_from_file_location('worker_update',path)
update=importlib.util.module_from_spec(spec);spec.loader.exec_module(update)

class PreparationTests(unittest.TestCase):
    def test_task_discovery_does_not_assume_a_root_folder(self):
        command=update.scheduled_task_command('fixture-worker')
        self.assertNotIn('-TaskPath',command)
        self.assertIn('one_named_task_required',command)
        self.assertIn('TaskPath',command)
        self.assertIn("-TaskName 'QuestLog Native Executor fixture-worker'",command)

    def test_scheduled_config_is_hash_and_identity_bound(self):
        with tempfile.TemporaryDirectory() as directory:
            source=Path(directory)/'config with spaces.json'
            source.write_text(json.dumps({'profile':{'worker_id':'fixture-worker'}}))
            pin=hashlib.sha256(source.read_bytes()).hexdigest()
            args='-I -B supervisor.py --config "'+str(source)+'" --sha256 '+pin
            actual,got,_=update.task_config({'Arguments':args},'fixture-worker',{pin})
            self.assertEqual((actual,got),(source,pin))
            with self.assertRaisesRegex(RuntimeError,'identity_changed'):
                update.task_config({'Arguments':args},'other-worker',{pin})
            with self.assertRaisesRegex(RuntimeError,'one_scheduled_configuration'):
                update.task_config({'Arguments':args+' --config elsewhere'},'fixture-worker',{pin})
            source.write_text('{}')
            with self.assertRaisesRegex(RuntimeError,'hash_changed'):
                update.task_config({'Arguments':args},'fixture-worker',{pin})

    def test_corrupt_archive_is_rejected_before_staging(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);archive=root/'candidate.zip';runtime=root/'runtime'
            with zipfile.ZipFile(archive,'w') as z:
                z.writestr('native-runtime/runner.py',b'changed')
                z.writestr('MANIFEST.sha256','0'*64+'  native-runtime/runner.py\n')
            with self.assertRaisesRegex(RuntimeError,'member_changed'):update.stage(archive,runtime)
            self.assertFalse(runtime.exists())

    def test_reuse_requires_matching_identity_runtime_and_native_proof(self):
        import copy
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);runtime=root/'runtime';output=root/'config';state=root/'state'
            for p in [runtime,output,state]:p.mkdir()
            runner=runtime/'runner.py';runner.write_text('fixture')
            profile={k:'fixture-'+k for k in ['worker_id','device_id','chat_id','repository','worktree','lock_id','public_key','team']}
            profile['allowed_actions']=['review']
            old={'source_roots':['/fixture/source'],'profile':profile,'signer':{}}
            config={**copy.deepcopy(old),'runtime_dir':str(runtime),'runtime_manifest':{str(runner):update.sha(runner)}}
            cp=output/'config.json';cp.write_text(json.dumps(config))
            proof={'status':'passed','configuration_sha256':update.sha(cp),'command_cancellation_verified':True,
                'checks':{'source_write_allowed':True,'private_read_denied':True,'private_write_denied':True,'network_denied':True}}
            pp=state/'native-sandbox-proof.json';pp.write_text(json.dumps(proof))
            update.prepared_evidence(output,state,runtime,old)
            runner.write_text('changed')
            with self.assertRaisesRegex(RuntimeError,'runtime_hash_changed'):update.prepared_evidence(output,state,runtime,old)
            runner.write_text('fixture');config['profile']['chat_id']='foreign-thread';cp.write_text(json.dumps(config))
            proof['configuration_sha256']=update.sha(cp);pp.write_text(json.dumps(proof))
            with self.assertRaisesRegex(RuntimeError,'worker_binding_changed'):update.prepared_evidence(output,state,runtime,old)

    def test_preparation_refuses_wrong_host_without_subprocesses(self):
        with patch.object(update.sys,'argv',['prepare']),patch.object(update.sys,'platform','linux'),patch.object(update.subprocess,'run') as run:
            with self.assertRaisesRegex(RuntimeError,'registered_windows_pc'):update.main()
            run.assert_not_called()

if __name__=='__main__':unittest.main()
