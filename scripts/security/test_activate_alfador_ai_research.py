"""Operator helper safety tests. No root/network/production changes."""
import importlib.util
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('research_activation_operator',
    Path(__file__).with_name('activate_alfador_ai_research.py'))
operator = importlib.util.module_from_spec(spec)
spec.loader.exec_module(operator)


class OperatorTests(TestCase):
    def test_non_root_stops_before_any_evidence_or_command(self):
        with patch.object(operator.os, 'geteuid', return_value=1000), patch.object(operator, 'command') as command:
            with self.assertRaisesRegex(RuntimeError, '^root_and_fixed_operator_required$'):
                operator.activate('0'*64)
            command.assert_not_called()

    def test_command_failure_does_not_publish_stderr(self):
        with patch.object(operator.subprocess, 'run', return_value=SimpleNamespace(
                returncode=1, stdout='private payload', stderr='private payload')):
            with self.assertRaisesRegex(RuntimeError, '^operator_check_failed$'):
                operator.command(['fixed-test-command'])

    def test_private_receipt_is_exclusive_and_not_overwritten(self):
        with TemporaryDirectory() as directory, patch.object(operator, 'PRIVATE', Path(directory)):
            path = operator.write_private('fixture.json', {'nonsecret': True})
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with self.assertRaises(FileExistsError):
                operator.write_private('fixture.json', {'nonsecret': False})

    def test_operator_never_restarts_installs_windows_or_changes_core(self):
        source = Path(operator.__file__).read_text()
        for forbidden in ('systemctl restart', 'systemctl reload', 'enable --now', 'CC_AI_RESEARCH_ENABLED=',
                'CC_FFXIV_ENABLED=', 'Start-Process', 'msiexec'):
            self.assertNotIn(forbidden, source)

    def test_core_receipt_bytes_must_match_reviewed_hashes(self):
        with TemporaryDirectory() as directory, patch.object(operator, 'EXCHANGE', Path(directory)):
            first = next(iter(operator.CORE_RECEIPTS))
            (Path(directory)/first).write_text('{}')
            with self.assertRaisesRegex(RuntimeError, '^reviewed_core_receipt_changed$'):
                operator.verify_core_receipts()

    def test_loaded_services_must_postdate_the_reviewed_source(self):
        with patch.object(operator.time, 'time', return_value=1000), patch.object(
                operator.time, 'monotonic', return_value=500), patch.object(operator, 'command', return_value='489000000'):
            with self.assertRaisesRegex(RuntimeError, '^reviewed_source_reload_required_casualheroes$'):
                operator.verify_source_loaded(990)
        with patch.object(operator.time, 'time', return_value=1000), patch.object(
                operator.time, 'monotonic', return_value=500), patch.object(operator, 'command', return_value='495000000') as command:
            operator.verify_source_loaded(990)
            self.assertEqual(command.call_count, 5)

    def test_publication_uses_non_root_publisher_and_fixed_recipients(self):
        owner = SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
        with patch.object(operator.pwd, 'getpwnam', return_value=owner), patch.object(
                operator.subprocess, 'run', return_value=SimpleNamespace(returncode=0, stdout='{"published":[]}')) as run:
            result = operator.publish_readiness({'source_fingerprint': 'f'*64})
            self.assertEqual(result['status'], 'published')
            argv = run.call_args.args[0]
            self.assertEqual(argv[:5], ['/usr/sbin/runuser', '-u', 'fulldata', '--', str(operator.PYTHON)])
            self.assertIn('server-b', argv)
            self.assertIn('desktop', argv)

    def test_publication_failure_does_not_claim_registration_rollback(self):
        owner = SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
        with patch.object(operator.pwd, 'getpwnam', return_value=owner), patch.object(
                operator.subprocess, 'run', return_value=SimpleNamespace(returncode=1, stdout='private failure')):
            result = operator.publish_readiness({'source_fingerprint': 'f'*64})
        self.assertEqual(result, {'status': 'publication_pending', 'root_receipt_preserved': True})
