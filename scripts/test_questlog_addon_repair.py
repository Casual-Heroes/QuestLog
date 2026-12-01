"""Portable repair guards, not native Windows acceptance."""
import importlib.util,unittest,tempfile,json,hashlib,subprocess
from unittest.mock import patch
from types import SimpleNamespace
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('repair',ROOT/'deploy/handoff-sync/windows/repair_questlog_addon_worker.py')
r=importlib.util.module_from_spec(spec);spec.loader.exec_module(r)

class RepairTests(unittest.TestCase):
    def test_task_update_preserves_principal_and_does_not_disable_before_update(self):
        helper=SimpleNamespace(quote=lambda v:"'"+str(v)+"'")
        script=r.update_task_script(helper,{'Execute':'wscript.exe'},Path('new-runtime'),'known arguments')
        self.assertIn('-Principal $current.Principal',script)
        self.assertIn("$step='set_action'",script)
        self.assertIn("$step='start_task'",script)
        self.assertNotIn('Disable-ScheduledTask',script)
        self.assertNotIn('-Password',script)
        self.assertNotIn('-RunLevel Highest',script)
    def test_windows_failure_is_visible_without_printing_encoded_command(self):
        receipt={'status':'scheduler_update_failed','step':'set_action','error_id':'synthetic-id','category':'PermissionDenied','hresult':-1,'message':'Synthetic failure'}
        error=subprocess.CalledProcessError(1,['powershell.exe','-EncodedCommand','not-for-output'],output=json.dumps(receipt),stderr='not-for-output')
        def fail(_):raise error
        with tempfile.TemporaryDirectory() as folder,patch('builtins.print') as output:
            with self.assertRaisesRegex(RuntimeError,'saved_diagnostic'):r.run_task_update(SimpleNamespace(powershell=fail),'script',Path(folder))
            saved=json.loads((Path(folder)/'scheduler-update-failure.json').read_text())
            self.assertEqual(saved,receipt)
            self.assertNotIn('not-for-output',str(output.call_args))
    def test_scheduler_success_requires_positive_receipt(self):
        helper=SimpleNamespace(powershell=lambda _:SimpleNamespace(stdout='{"status":"scheduler_update_succeeded"}'))
        with tempfile.TemporaryDirectory() as folder:
            r.run_task_update(helper,'script',Path(folder))
            helper.powershell=lambda _:SimpleNamespace(stdout='')
            with self.assertRaisesRegex(RuntimeError,'receipt_missing'):r.run_task_update(helper,'script',Path(folder))
    def test_wrong_interpreter_reexecutes_existing_venv_before_runtime_changes(self):
        with tempfile.TemporaryDirectory() as folder:
            python=Path(folder)/'python.exe';python.write_bytes(b'not-executed')
            with patch.object(r,'ADDON_PYTHON',python),patch.object(r.sys,'executable',str(Path(folder)/'other.exe')),patch.object(r.subprocess,'run',return_value=subprocess.CompletedProcess([],0)) as run:
                with self.assertRaises(SystemExit) as raised:r.ensure_addon_python({'addon_python':str(python)})
                self.assertEqual(raised.exception.code,0)
                self.assertEqual(run.call_args.args[0][0],str(python))
                self.assertEqual(run.call_args.args[0][-1],'--apply')
    def test_current_interpreter_never_relaunches_and_unknown_python_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            python=Path(folder)/'python.exe';python.write_bytes(b'not-executed')
            with patch.object(r,'ADDON_PYTHON',python),patch.object(r.sys,'executable',str(python)),patch.object(r.subprocess,'run') as run:
                r.ensure_addon_python({'addon_python':str(python)});run.assert_not_called()
                with self.assertRaises(RuntimeError):r.ensure_addon_python({'addon_python':'other'})
    def test_matching_partial_runtime_resumes_without_overwriting_and_tamper_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);old=root/'old';new=root/'new';payload=root/'payload'
            old.mkdir();(payload/'overrides').mkdir(parents=True)
            (old/'public.py').write_bytes(b'old');(payload/'overrides/public.py').write_bytes(b'new')
            manifest={'public.py':hashlib.sha256(b'old').hexdigest()};replacements={'public.py':hashlib.sha256(b'new').hexdigest()}
            def verify(base,pins):
                for name,pin in pins.items():
                    if hashlib.sha256((base/name).read_bytes()).hexdigest()!=pin:raise RuntimeError('source_changed')
            config={'public':'value'}
            r.prepare_runtime(old,new,payload,manifest,replacements,config,verify)
            before=(new/'public.py').stat().st_mtime_ns
            r.prepare_runtime(old,new,payload,manifest,replacements,config,verify)
            self.assertEqual((new/'public.py').stat().st_mtime_ns,before)
            (new/'public.py').write_bytes(b'changed')
            with self.assertRaises(RuntimeError):r.prepare_runtime(old,new,payload,manifest,replacements,config,verify)
            self.assertEqual((new/'public.py').read_bytes(),b'changed')
    def test_effective_readonly_exact_thread_worktree(self):
        with tempfile.TemporaryDirectory() as cwd:
            profile={'chat_id':'own-addon-thread','worktree':cwd}
            valid={'thread':{'id':profile['chat_id']},'cwd':cwd,'approvalPolicy':'never','sandbox':{'type':'readOnly','networkAccess':False}}
            r.effective_readonly(valid,profile)
            for changed in ({'thread':{'id':'other'}},{'cwd':str(Path(cwd)/'other')},{'approvalPolicy':'on-request'},
                            {'sandbox':{'type':'workspaceWrite','networkAccess':False}}, {'sandbox':{'type':'readOnly','networkAccess':True}}):
                with self.assertRaises(ValueError):r.effective_readonly({**valid,**changed},profile)
    def test_only_four_known_controller_files_can_change(self):
        self.assertEqual(r.OVERRIDES,{'bootstrap_questlog_workers.py','addon/tools/dispatcher/rpc.py','addon/tools/dispatcher/adapter.py','addon/tools/dispatcher/test_adapter.py'})
        self.assertEqual(r.TASK,'QuestLog Addon Worker')
    def test_wrong_platform_refused_before_changes(self):
        if r.sys.platform!='win32':
            with self.assertRaises(RuntimeError):r.apply()

if __name__=='__main__':unittest.main()
