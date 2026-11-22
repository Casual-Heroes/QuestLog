"""Verify real package/baseline/cache behavior without touching applications."""
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch,Mock

import prepare_current_product_packages as snapshot
from collect_native_worker_status import send
from questlog_executor.product_release import inventory,tree_pin,describe
from questlog_executor.state import Halt


class CurrentProductPackageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.program=self.root/'Alfador Desktop';self.program.mkdir()
        (self.program/'Alfador Desktop.exe').write_bytes(b'public executable fixture')
        (self.program/'resources').mkdir();(self.program/'resources/app.asar').write_bytes(b'public packaged application')
        self.output=self.root/'candidates';self.output.mkdir()
        self.config={'profile':{'worker_id':'test-worker','recipes':{'desktop-install':'a'*64},'worktree':'source-only'},
            'state_dir':str(self.root/'private-state'),
            'delivery':{'spool':str(self.root/'private-state/outbox'),'max_candidate_bytes':1024*1024}}
        Path(self.config['state_dir']).mkdir()
        self.path=self.root/'config.json';self.path.write_text(json.dumps(self.config))
        self.spec={'config_path':str(self.path),'config_sha256':snapshot.sha(self.path),'worker_id':'test-worker',
            'recipes':self.config['profile']['recipes'],'target':str(self.program),'product':'desktop','proof_sha256':'b'*64}
        probe=patch.object(snapshot,'probe_native',return_value={'native_candidate_and_baseline_read_verified':True})
        probe.start();self.addCleanup(probe.stop)

    def test_snapshot_matches_entire_current_tree_and_seeds_data_cache_without_install(self):
        from questlog_executor.state import Journal
        initial=Journal(self.root/'private-state/execution.sqlite3');initial.close()
        before=inventory(self.program)
        result,files=snapshot.prepare_one('desktop',self.spec,self.output)
        self.assertEqual(inventory(self.program),before)
        self.assertFalse(result['installed'])
        self.assertEqual(result['expected_tree_sha256'],tree_pin(before))
        self.assertEqual(len(files),2)
        manifest,_=describe(files[1],'desktop')
        self.assertEqual({v['path']:v['sha256'] for v in manifest['files']},before)
        journal=Journal(self.root/'private-state/execution.sqlite3')
        self.addCleanup(journal.close)
        self.assertEqual(journal.get('artifact:'+result['artifact_sha256']),str(files[1]))
        self.assertIsNone(journal.get('active'))
        self.assertNotIn(self.root/'private-state',files[1].parents)

    def test_no_existing_product_does_not_create_empty_installation_candidate(self):
        self.spec['target']=str(self.root/'absent-plugin')
        result,files=snapshot.prepare_one('desktop',self.spec,self.output)
        self.assertEqual(result['state'],'no_installed_program_at_registered_target')
        self.assertEqual(files,[]);self.assertEqual(list(self.output.iterdir()),[])

    def test_changed_activated_config_is_rejected_before_packaging(self):
        self.path.write_text('{}')
        with self.assertRaisesRegex(RuntimeError,'activated_configuration_changed'):
            snapshot.prepare_one('desktop',self.spec,self.output)
        self.assertEqual(list(self.output.iterdir()),[])

    def test_private_product_member_and_embedded_key_stop_before_cache(self):
        private=self.program/'private.key';private.write_bytes(b'private fixture')
        with self.assertRaisesRegex(Halt,'private_product_member_forbidden'):
            snapshot.prepare_one('desktop',self.spec,self.output)
        private.unlink()
        (self.program/'resources/app.asar').write_bytes(b'-----BEGIN '+b'PRIVATE KEY-----')
        with self.assertRaisesRegex(Halt,'product_package_secret_scan_failed'):
            snapshot.prepare_one('desktop',self.spec,self.output)
        self.assertFalse((self.root/'private-state/execution.sqlite3').exists())

    def test_program_drift_after_packaging_is_not_cached_or_published(self):
        from questlog_executor import product_package
        build=product_package.build
        def drift(*args):
            result=build(*args);(self.program/'late-file.txt').write_bytes(b'concurrent update');return result
        with patch.object(product_package,'build',side_effect=drift):
            with self.assertRaisesRegex(RuntimeError,'current_program_changed_during_snapshot'):
                snapshot.prepare_one('desktop',self.spec,self.output)
        self.assertFalse((self.root/'private-state/execution.sqlite3').exists())

    def test_invalid_transfer_timeout_stops_before_scp(self):
        with self.assertRaisesRegex(ValueError,'bounded_transfer_timeout_required'):
            send(self.path,self.root/'ssh-config','chcmty','/unused',transfer_timeout=301)

    def test_large_candidate_transfer_uses_explicit_bounded_timeout(self):
        import collect_native_worker_status as transport
        with patch.object(transport.subprocess,'run') as run,patch.object(
                transport.subprocess,'check_output',return_value=snapshot.sha(self.path)+'\n'):
            value=send(self.path,self.root/'ssh-config','chcmty','/unused',transfer_timeout=300)
            self.assertTrue(value['delivered'])
            self.assertEqual(run.call_args.kwargs['timeout'],300)

    def test_active_execution_state_is_preserved_and_no_lookup_is_added(self):
        from questlog_executor.state import Journal
        journal=Journal(self.root/'private-state/execution.sqlite3')
        journal.put('active',{'task_id':'existing-approved-task'})
        try:
            with self.assertRaisesRegex(RuntimeError,'active_worker_journal_preserved'):
                snapshot.prepare_one('desktop',self.spec,self.output)
            self.assertEqual(journal.get('active'),{'task_id':'existing-approved-task'})
            with self.assertRaisesRegex(RuntimeError,'active_worker_journal_preserved'):
                # Native scope remains unchanged; a different output folder
                # does not authorize interfering with the existing task.
                other=self.root/'other';other.mkdir()
                snapshot.prepare_one('desktop',self.spec,other)
        finally:journal.close()

    def test_actual_engine_denies_private_inputs_but_accepts_public_candidate(self):
        from questlog_executor.engine import Engine
        runtime=self.root/'runtime';runtime.mkdir()
        engine=object.__new__(Engine)
        engine.config={'state_dir':str(self.root/'private-state'),'private_roots':[],
            'runtime_dir':str(runtime),'codex_binary':'unused','codex_sha256':'a'*64,
            'deployment_denied_paths':[],'denied_paths':[],'source_roots':[str(self.program)]}
        engine.rpc_factory=Mock()
        with self.assertRaisesRegex(Halt,'private_state_cannot_be_command_input'):
            engine.rpc([str(self.program)],False,[str(self.root/'private-state/outbox/candidate.zip')],deployment=True)
        engine.rpc_factory.assert_not_called()
        public=self.output/'candidate.zip';public.write_bytes(b'public artifact fixture')
        engine.rpc([str(self.program)],False,[str(public)],deployment=True)
        permissions=engine.rpc_factory.call_args.args[2]
        self.assertEqual(permissions[str(public.resolve())],'read')

    def test_linux_entrypoint_stops_before_preparation(self):
        with patch.object(sys,'platform','linux'),patch.object(sys,'argv',['snapshot.py','--plan-sha256','a'*64]):
            with self.assertRaisesRegex(RuntimeError,'normal_tom_windows_terminal_required'):snapshot.main()
