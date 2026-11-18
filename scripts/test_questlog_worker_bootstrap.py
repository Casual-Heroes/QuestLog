"""Portable bootstrap guards; not Windows scheduler/DPAPI acceptance."""
import hashlib,importlib.util,json
from pathlib import Path
import tempfile,unittest
ROOT=Path(__file__).resolve().parents[1]
spec=importlib.util.spec_from_file_location('bootstrap',ROOT/'deploy/handoff-sync/windows/bootstrap_questlog_workers.py')
b=importlib.util.module_from_spec(spec);spec.loader.exec_module(b)

class BootstrapTests(unittest.TestCase):
    def test_complete_source_hashes_and_changed_bytes(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);path=root/'controller.py';path.write_bytes(b'public controller')
            manifest={'controller.py':hashlib.sha256(path.read_bytes()).hexdigest()};b.verify_tree(root,manifest)
            path.write_bytes(b'changed')
            with self.assertRaises(ValueError):b.verify_tree(root,manifest)
    def test_unsafe_paths_missing_and_bad_hash_refused(self):
        with tempfile.TemporaryDirectory() as folder:
            for relative in ('../outside','/absolute','C:/absolute','a\\b'):
                with self.assertRaises(ValueError):b.verify_tree(Path(folder),{relative:'a'*64})
            with self.assertRaises(ValueError):b.verify_tree(Path(folder),{'missing.py':'a'*64})
            with self.assertRaises(ValueError):b.verify_tree(Path(folder),{'missing.py':'wrong'})
    def test_exact_existing_profiles_only(self):
        for team,(worker,chat,worktree) in b.EXPECTED.items():
            profile={'team':team,'worker_id':worker,'chat_id':chat,'worktree':worktree,'recipes':{},'verification_sha256':None}
            b.check_profile(profile,team)
            for changes in ({'chat_id':'other-chat'},{'worker_id':'other-worker'},{'recipes':{'install':'a'*64}},{'verification_sha256':'a'*64}):
                with self.assertRaises(ValueError):b.check_profile({**profile,**changes},team)
    def test_installer_refuses_non_windows(self):
        if b.sys.platform!='win32':
            with self.assertRaises(RuntimeError):b.paths()
    def test_literal_powershell_quote(self):
        self.assertEqual(b.quote("a'b"),"'a''b'")

if __name__=='__main__':unittest.main()
