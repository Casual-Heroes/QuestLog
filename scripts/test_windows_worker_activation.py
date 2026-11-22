"""Activation guards and retained journal checks; no Windows task changes."""
import ast,importlib.util,json,sqlite3,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
p=Path(__file__).resolve().parents[1]/'deploy/handoff-sync/windows/activate_worker_runtime_update.py'
spec=importlib.util.spec_from_file_location('activation',p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

class ActivationTests(unittest.TestCase):
    def test_wrong_platform_cannot_stop_tasks_or_call_remote_operator(self):
        with patch.object(sys,'argv',['activate','--apply','--plan-sha256','a'*64]),patch.object(sys,'platform','linux'),patch.object(m.subprocess,'run') as run:
            with self.assertRaisesRegex(RuntimeError,'normal_owner_windows_terminal'):m.main()
            run.assert_not_called()

    def test_original_action_cannot_hide_extra_arguments(self):
        config={'runtime_dir':'/fixture/runtime','windowless_python':'/fixture/pythonw.exe'}
        action={'Execute':'/fixture/pythonw.exe','Arguments':'-I -B "/fixture/runtime/scripts/supervise_questlog_executor.py" --config "/fixture/config.json" --sha256 '+'a'*64}
        m.validate_old_action(action,config,Path('/fixture/config.json'),'a'*64)
        with self.assertRaisesRegex(RuntimeError,'unexpected'):m.validate_old_action({**action,'Arguments':action['Arguments']+' --extra'},config,Path('/fixture/config.json'),'a'*64)

    def test_uncertain_journal_is_read_only_and_never_cleared(self):
        with tempfile.TemporaryDirectory() as directory:
            p=Path(directory)/'execution.sqlite3';db=sqlite3.connect(p)
            db.execute('CREATE TABLE state(k TEXT,v TEXT)');db.execute('INSERT INTO state VALUES (?,?)',('active',json.dumps({'phase':'turn_intent'})));db.commit();db.close()
            before=p.read_bytes()
            with self.assertRaisesRegex(RuntimeError,'preserved'):m.idle({'state_dir':directory})
            self.assertEqual(before,p.read_bytes())

    def test_observed_ffxiv_launcher_repair_requires_exact_plan_and_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);launcher=root/'shared-pythonw.exe';launcher.write_bytes(b'known existing launcher')
            config={'runtime_dir':str(root/'runtime'),'windowless_python':str(root/'missing-dependency-pythonw.exe')}
            path=root/'config.json';pin='a'*64
            action={'Execute':str(launcher),'Arguments':f'-I -B "{root}/runtime/scripts/supervise_questlog_executor.py" --config "{path}" --sha256 {pin}'}
            observed={'old_scheduled_executable':str(launcher),'old_scheduled_executable_sha256':m.sha(launcher),
                'old_scheduled_arguments_sha256':m.hashlib.sha256(action['Arguments'].encode()).hexdigest()}
            with self.assertRaisesRegex(RuntimeError,'scheduled_launcher_changed'):m.validate_old_action(action,config,path,pin)
            m.validate_old_action(action,config,path,pin,observed)
            with self.assertRaisesRegex(RuntimeError,'scheduled_launcher_changed'):
                m.validate_old_action({**action,'Execute':str(root/'other.exe')},config,path,pin,observed)
            with self.assertRaisesRegex(RuntimeError,'scheduled_arguments_bytes_changed'):
                m.validate_old_action({**action,'Arguments':action['Arguments']+' --extra'},config,path,pin,observed)
            launcher.write_bytes(b'changed launcher')
            with self.assertRaisesRegex(RuntimeError,'scheduled_launcher_bytes_changed'):m.validate_old_action(action,config,path,pin,observed)

    def test_native_preflight_has_no_model_start(self):
        ast.parse(m.VERIFY)
        self.assertNotIn('turn/start',m.VERIFY)
        self.assertIn('thread/resume',m.VERIFY)

if __name__=='__main__':unittest.main()
