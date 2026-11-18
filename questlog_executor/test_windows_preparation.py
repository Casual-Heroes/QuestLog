import json,unittest
from types import SimpleNamespace
from unittest.mock import patch
from scripts import prepare_windows_native_workers as prep

class WindowsPreparationTests(unittest.TestCase):
    def test_wrong_device_exits_before_any_process_or_file_transfer(self):
        with patch('sys.argv',['prepare','--prepare']),patch.object(prep.os,'name','posix'),patch('subprocess.run') as run:
            with self.assertRaisesRegex(RuntimeError,'registered Windows'):prep.main()
            run.assert_not_called()

    def test_known_configs_and_workers_are_explicit_not_guessed(self):
        self.assertEqual(set(prep.ROLES),{'ffxiv','wow'})
        self.assertEqual(prep.ROLES['ffxiv']['worker'],'eae780be-d69d-49b8-91da-9d23d1a33e28')
        self.assertEqual(prep.ROLES['wow']['worker'],'520cc8a3-2977-42c7-a9fe-0b65c044bc9d')
        for spec in prep.ROLES.values():self.assertRegex(spec['sha256'],r'^[a-f0-9]{64}$')

    def test_error_reports_only_safe_native_reason_and_not_stderr(self):
        error=SimpleNamespace(returncode=1,stdout=json.dumps({'state':'blocked','reason':'windows_cancel_probe_did_not_start'}),stderr='private content')
        with patch('subprocess.run',return_value=error):
            with self.assertRaisesRegex(RuntimeError,'^windows_cancel_probe_did_not_start$'):prep.run(['fixture'])
        error.stdout='unstructured private output'
        with patch('subprocess.run',return_value=error):
            with self.assertRaisesRegex(RuntimeError,'^local_preparation_failed$'):prep.run(['fixture'])

    def test_secret_like_source_is_withheld_before_publication(self):
        self.assertEqual(prep.safe_bytes(b'public class Fixture {}'),b'public class Fixture {}')
        # Runtime-generated, explicitly dummy data; no PEM/credential-like
        # literal is stored in the test source or published fixture packet.
        dummy='test-only-'+('x'*32)
        with self.assertRaisesRegex(RuntimeError,'withheld'):prep.safe_bytes(json.dumps({'api_key':dummy}).encode())
        with self.assertRaisesRegex(RuntimeError,'bounded'):prep.safe_bytes(b'x'*131073)
