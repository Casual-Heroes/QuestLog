import hashlib,tempfile,unittest,zipfile
from pathlib import Path
from .installer_bootstrap import service,paths,archive_files,MODULES
from .state import Halt

class InstallerBootstrapTests(unittest.TestCase):
    def test_units_have_fixed_targets_and_never_restart_products(self):
        for product in ('core','questlog-source'):
            unit=service(product,'/usr/bin/python3.11','public-test-group')
            self.assertIn('ProtectSystem=strict',unit);self.assertIn('ProtectHome=read-only',unit)
            self.assertIn('Restart=no',unit);self.assertIn('NoNewPrivileges=yes',unit)
            self.assertNotIn('systemctl',unit);self.assertNotIn('sudo',unit)
            self.assertIn(str(paths(product)['socket'].parent.name),unit)
        with self.assertRaises(Halt):paths('arbitrary')
    def test_setup_accepts_only_complete_pinned_helper_code(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'bundle.zip';files={'questlog_executor/'+n:b'# public fixture\n' for n in MODULES}
            with zipfile.ZipFile(p,'x') as z:
                for n,raw in files.items():z.writestr(n,raw)
                z.writestr('MANIFEST.sha256',''.join(hashlib.sha256(raw).hexdigest()+'  '+n+'\n' for n,raw in files.items()))
            pin=hashlib.sha256(p.read_bytes()).hexdigest();self.assertEqual(archive_files(p,pin),files)
            with self.assertRaises(Halt):archive_files(p,'f'*64)
            with zipfile.ZipFile(p,'a') as z:z.writestr('unapproved.py',b'not approved')
            with self.assertRaisesRegex(Halt,'closed_installer_bundle_required'):archive_files(p,hashlib.sha256(p.read_bytes()).hexdigest())
