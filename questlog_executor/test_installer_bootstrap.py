import hashlib,tempfile,unittest,zipfile
from pathlib import Path
from .installer_bootstrap import service,paths,archive_files,MODULES,wait_for_socket
from unittest.mock import patch
from types import SimpleNamespace
import stat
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

    def test_process_start_does_not_skip_waiting_for_actual_socket(self):
        ready=SimpleNamespace(st_mode=stat.S_IFSOCK|0o660,st_uid=0)
        with patch('pathlib.Path.lstat',side_effect=[FileNotFoundError,ready]) as lookup,patch('questlog_executor.installer_bootstrap.time.sleep') as sleep:
            wait_for_socket('/public/test.sock')
        self.assertEqual(lookup.call_count,2);sleep.assert_called_once()
    def test_wrong_socket_identity_stops_instead_of_retrying_an_install(self):
        wrong=SimpleNamespace(st_mode=stat.S_IFREG|0o660,st_uid=0)
        with patch('pathlib.Path.lstat',return_value=wrong),self.assertRaisesRegex(Halt,'identity_mismatch'):
            wait_for_socket('/public/test.sock')
    def test_missing_socket_has_bounded_wait_and_does_not_report_ready(self):
        with patch('questlog_executor.installer_bootstrap.time.monotonic',side_effect=[0,16]),self.assertRaisesRegex(Halt,'startup_timeout'):
            wait_for_socket('/public/test.sock')
