"""Verify real package/baseline/cache behavior without touching applications."""
import hashlib
import contextlib
import io
import json
from pathlib import Path
import sys
import subprocess
import tempfile
import types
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
        self.real_probe=snapshot.probe_native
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

    def test_preserved_desktop_candidate_is_reused_without_building_again(self):
        from questlog_executor.state import Journal
        initial=Journal(self.root/'private-state/execution.sqlite3');initial.close()
        failure=snapshot.NativeReadFailure({'status':'blocked','probe_step':'read_installed_program_files','errno':13})
        with patch.object(snapshot,'probe_native',side_effect=failure):
            with self.assertRaises(snapshot.NativeReadFailure):snapshot.prepare_one('desktop',self.spec,self.output)
        archive=self.output/'desktop-complete-current.zip';before=archive.read_bytes()
        with patch('questlog_executor.product_package.build',side_effect=AssertionError('must not rebuild')):
            result,files=snapshot.prepare_one('desktop',self.spec,self.output,existing_archive=archive)
        self.assertFalse(result['installed'])
        self.assertEqual(archive.read_bytes(),before)
        self.assertEqual(snapshot.sha(files[1]),hashlib.sha256(before).hexdigest())

    def test_native_wrapper_reports_phase_without_unbounded_error_text(self):
        private='private details must not escape'
        code="probe_step='initialize_read_only_sandbox';raise RuntimeError("+repr(private)+")"
        result=subprocess.run([sys.executable,'-I','-B','-c',snapshot.READ_PROBE_WRAPPER,code],capture_output=True,text=True)
        self.assertNotEqual(result.returncode,0)
        self.assertNotIn(private,result.stdout+result.stderr)
        value=json.loads(result.stdout)
        self.assertEqual(value['probe_step'],'initialize_read_only_sandbox')
        self.assertEqual(value['reason'],'RuntimeError')

    def test_native_failure_preserves_structured_rpc_category(self):
        failure={'status':'blocked','probe_step':'initialize_read_only_sandbox','rpc_code':-32603,'rpc_categories':['root_read']}
        result=Mock(returncode=1,stdout=json.dumps(failure)+'\n')
        config={'windowless_python':str(self.root/'pythonw.exe')}
        with patch.object(snapshot.subprocess,'run',return_value=result):
            with self.assertRaises(snapshot.NativeReadFailure) as caught:self.real_probe(self.spec,config,self.output/'candidate.zip')
        self.assertEqual(caught.exception.diagnostic,failure)

    def test_read_only_inspector_reports_permission_failure_without_path_text(self):
        import inspect_current_product_candidate as inspector
        from questlog_executor.product_package import build
        build(self.program,self.program,'desktop','test',self.output/'candidate.zip')
        args=['inspect.py','--artifact',str(self.output/'candidate.zip'),'--target',str(self.program),'--product','desktop']
        out=io.StringIO()
        with patch.object(sys,'argv',args),\
             patch.object(inspector,'inventory',side_effect=PermissionError(13,'Permission denied','private-path')),\
             contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit):inspector.main()
        value=json.loads(out.getvalue())
        self.assertEqual(value['probe_step'],'read_installed_program_files')
        self.assertEqual(value['errno'],13)
        self.assertNotIn('private-path',out.getvalue())

    def test_desktop_continuation_entrypoint_rejects_non_windows_before_reads(self):
        import resume_desktop_current_package as continuation
        with patch.object(sys,'platform','linux'),patch.object(sys,'argv',['resume.py','--plan-sha256','a'*64]):
            with self.assertRaisesRegex(RuntimeError,'normal_tom_windows_terminal_required'):continuation.main()

    def test_probe_uses_existing_install_roots_and_only_runs_the_reader(self):
        step={'pins':{},'read_roots':[],'cwd':str(self.program.parent)}
        roots=[str(self.program),str(self.root/'recovery')]
        c={**self.config,'runtime_dir':str(self.root/'runtime'),
            'recipes':{'desktop-install':{'write_roots':roots,'steps':[step]}}}
        self.path.write_text(json.dumps(c));pin=snapshot.sha(self.path)
        rpc=Mock();rpc.command.return_value={'exitCode':0,'stdout':json.dumps({'native_candidate_and_baseline_read_verified':True})}
        engine=Mock();engine.return_value.rpc.return_value=rpc
        policy=types.ModuleType('questlog_executor.policy');policy.check_config=Mock()
        module=types.ModuleType('questlog_executor.engine');module.Engine=engine
        args=['probe',str(self.path),pin,'desktop-install',str(self.output/'candidate.zip'),
            str(self.root/'inspect_current_product_candidate.py'),str(self.program),'desktop']
        with patch.dict(sys.modules,{'questlog_executor.policy':policy,'questlog_executor.engine':module}),\
             patch.object(sys,'argv',args),contextlib.redirect_stdout(io.StringIO()):
            exec(compile(snapshot.NATIVE_READ_PROBE,'probe','exec'),{})
        self.assertEqual(engine.return_value.rpc.call_args.args[:2],(roots,True))
        self.assertTrue(engine.return_value.rpc.call_args.kwargs['deployment'])
        argv=rpc.command.call_args.args[0]
        self.assertTrue(argv[3].endswith('inspect_current_product_candidate.py'))
        self.assertNotIn('install',argv)
        rpc.close.assert_called_once()

    def test_remaining_preparation_entrypoint_rejects_non_windows_before_reads(self):
        import continue_remaining_product_preparation as continuation
        with patch.object(sys,'platform','linux'),patch.object(sys,'argv',['continue.py','--plan-sha256','a'*64]):
            with self.assertRaisesRegex(RuntimeError,'normal_tom_windows_terminal_required'):continuation.main()

    def test_sdk_summary_keeps_generic_filesystem_error_but_withholds_auth_details(self):
        for detail,expected in [('filesystem profile rejected','filesystem profile rejected'),
                                ('Authorization Bearer synthetic','SDK detail withheld; structured categories retained')]:
            code="probe_step='execute_read_only_inspector'\nclass SDKError(RuntimeError):\n detail="+repr(detail)+"\nraise SDKError('rpc_rejected_-32603')"
            result=subprocess.run([sys.executable,'-I','-B','-c',snapshot.READ_PROBE_WRAPPER,code],capture_output=True,text=True)
            self.assertEqual(json.loads(result.stdout)['rpc_summary'],expected)
