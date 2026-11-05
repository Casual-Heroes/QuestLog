"""Synthetic verifier tests: never read real logs or change registration."""
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[2]
spec=importlib.util.spec_from_file_location('logging_verifier',ROOT/'scripts/security/verify_tracker_logging.py')
verifier=importlib.util.module_from_spec(spec);spec.loader.exec_module(verifier)


class LoggingVerificationTests(unittest.TestCase):
    def test_requires_root_before_reading_logs_or_network(self):
        with patch.object(verifier.os,'geteuid',return_value=1000),patch.object(verifier,'fetch') as fetch:
            with self.assertRaisesRegex(RuntimeError,'root_required'):verifier.verify()
            fetch.assert_not_called()

    def test_log_receipts_are_required_and_only_new_bytes_are_scanned(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'access.log';path.write_bytes(b'historical query=SECRET_OLD\n')
            offsets={path:(path.stat().st_ino,path.stat().st_size)}
            self.assertFalse(verifier.scan_logs(offsets,[(path,'https-marker')],['SECRET_OLD']))
            with path.open('ab') as handle:handle.write(b'https-marker http-marker\n')
            self.assertTrue(verifier.scan_logs(offsets,[(path,'https-marker'),(path,'http-marker')],['SECRET_OLD']))
            with path.open('ab') as handle:handle.write(b'query=SECRET_NEW\n')
            with self.assertRaisesRegex(RuntimeError,'probe_secret'):verifier.scan_logs(offsets,[],['SECRET_NEW'])

    def test_rotation_and_busy_logs_fail_closed(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'access.log';path.write_bytes(b'old')
            offsets={path:(path.stat().st_ino,path.stat().st_size)}
            path.write_bytes(b'')
            with self.assertRaisesRegex(RuntimeError,'rotated'):verifier.scan_logs(offsets,[],[])
            offsets={path:(path.stat().st_ino,0)};path.write_bytes(b'x'*2097153)
            with self.assertRaisesRegex(RuntimeError,'volume'):verifier.scan_logs(offsets,[],[])

    def test_journal_overflow_or_probe_leak_cannot_pass(self):
        with self.assertRaisesRegex(RuntimeError,'volume'):verifier.scan_journal('\n'.join(['event']*200),[])
        with self.assertRaisesRegex(RuntimeError,'probe_secret'):verifier.scan_journal('SECRET_QUERY',['SECRET_QUERY'])
        verifier.scan_journal('safe metadata',['SECRET_QUERY'])

    def test_failed_verification_cannot_call_registration(self):
        with patch.object(verifier.sys,'argv',['verify','--verify-active','--enable-build-write']),patch.object(verifier,'verify',side_effect=RuntimeError('probe_secret_in_log')),patch.object(verifier.os,'chdir'),patch.dict(os.environ,{}),patch.object(verifier.installer,'run') as run,patch('sys.stdout',io.StringIO()) as output:
            self.assertEqual(verifier.main(),1)
            run.assert_not_called()
            self.assertFalse(json.loads(output.getvalue())['registration_may_have_changed'])

    def test_registration_follows_verification_and_public_confirmation(self):
        response={'enabled':True,'owner_ids':[1],'write_scope_registered':True,'existing_grants_elevated':False}
        with patch.object(verifier.sys,'argv',['verify','--verify-active','--enable-build-write']),patch.object(verifier,'verify',return_value={'status':'live_logging_verified'}),patch.object(verifier.os,'chdir'),patch.dict(os.environ,{}),patch.object(verifier.installer,'run',return_value=json.dumps(response)) as run,patch.object(verifier,'fetch',return_value=(200,b'{"write_scope_registered":true}')),patch('sys.stdout',io.StringIO()) as output:
            self.assertEqual(verifier.main(),0)
            self.assertEqual(run.call_args.args[0][-2:],['allow-build-write','--confirm-log-redaction'])
            self.assertTrue(json.loads(output.getvalue())['public_write_scope_registered'])
