import hashlib,json,tempfile,unittest,zipfile
from pathlib import Path
from .file_deploy import execute
from .state import Halt,file_sha

class FileDeployTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.target=self.root/'installed';self.target.mkdir()
        (self.target/'old.txt').write_text('old')
    def archive(self,changes=None):
        p=self.root/'candidate.zip';files={'old.txt':b'new','new.txt':b'added'}
        entries=[{'path':name,'sha256':hashlib.sha256(raw).hexdigest(),
            'expected_before':file_sha(self.target/name) if (self.target/name).exists() else None,'mode':0o644} for name,raw in files.items()]
        if changes:changes(entries)
        with zipfile.ZipFile(p,'w') as z:
            z.writestr('DEPLOYMENT.json',json.dumps({'schema':'questlog.file-deployment.v1','files':entries}))
            for name,raw in files.items():z.writestr('files/'+name,raw)
        return p
    def test_real_install_verify_and_rollback_preserve_displaced_files(self):
        p=self.archive();pin=file_sha(p)
        self.assertEqual(execute('install',p,self.target)['status'],'installed_bytes_verified')
        self.assertEqual(execute('verify',p,self.target)['status'],'installed_bytes_verified')
        self.assertEqual((self.target/'old.txt').read_text(),'new')
        self.assertEqual(execute('rollback',p,self.target)['status'],'rolled_back')
        self.assertEqual((self.target/'old.txt').read_text(),'old');self.assertFalse((self.target/'new.txt').exists())
        self.assertEqual((self.target/'.questlog-backups'/pin/'rolled-back/new.txt').read_text(),'added')
        self.assertEqual(execute('verify-rollback',p,self.target)['status'],'rolled_back_bytes_verified')
    def test_baseline_conflict_changes_no_product_files(self):
        p=self.archive();(self.target/'old.txt').write_text('newer-user-change')
        with self.assertRaisesRegex(Halt,'baseline_conflict'):execute('install',p,self.target)
        self.assertEqual((self.target/'old.txt').read_text(),'newer-user-change');self.assertFalse((self.target/'new.txt').exists())
    def test_path_escape_and_case_collision_are_rejected(self):
        for name in ('../evil','CON.txt','/absolute','.questlog-backups/receipt.json'):
            p=self.archive(lambda entries:entries[0].update(path=name))
            with self.assertRaises(Halt):execute('install',p,self.target)
    def test_repeat_install_verifies_without_overwriting_newer_changes(self):
        p=self.archive();execute('install',p,self.target);execute('install',p,self.target)
        (self.target/'old.txt').write_text('newer')
        with self.assertRaisesRegex(Halt,'installed_bytes_changed'):execute('install',p,self.target)
    def test_rollback_refuses_to_overwrite_newer_product_data(self):
        p=self.archive();execute('install',p,self.target);(self.target/'new.txt').write_text('newer')
        with self.assertRaisesRegex(Halt,'newer_file'):execute('rollback',p,self.target)
        self.assertEqual((self.target/'new.txt').read_text(),'newer')
