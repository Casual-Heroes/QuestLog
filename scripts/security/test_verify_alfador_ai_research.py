"""Safe diagnostic regression tests. No commands, root access or network."""
import importlib.util
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('research_verifier_diagnostics',
    Path(__file__).with_name('verify_alfador_ai_research.py'))
verifier = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verifier)


class DiagnosticTests(unittest.TestCase):
    def test_logging_drain_reason_survives_nonzero_child_exit(self):
        result = SimpleNamespace(returncode=1, stdout='{"status":"verification_not_complete",'
            '"reason":"old_nginx_workers_still_draining"}', stderr='sensitive diagnostic')
        with patch.object(verifier.subprocess, 'run', return_value=result), self.assertRaisesRegex(
                RuntimeError, '^logging_old_nginx_workers_still_draining$'):
            verifier.run(['fixed-command'], failure_reason='logging_verifier_failed', logging_failure=True)

    def test_arbitrary_child_reason_and_stderr_are_not_exposed(self):
        for body in ('not-json sensitive diagnostic', '{"status":"verification_not_complete",'
                     '"reason":"sensitive_diagnostic"}', '[]',
                     '{"status":"live_logging_verified"}',
                     '{"status":"verification_not_complete","reason":[]}'):
            with self.subTest(body=body), patch.object(verifier.subprocess, 'run', return_value=
                    SimpleNamespace(returncode=1, stdout=body, stderr='sensitive diagnostic')):
                with self.assertRaisesRegex(RuntimeError, '^logging_verifier_failed$'):
                    verifier.run(['fixed-command'], failure_reason='logging_verifier_failed', logging_failure=True)

    def test_service_failure_has_fixed_phase_without_output(self):
        with patch.object(verifier.subprocess, 'run', return_value=SimpleNamespace(
                returncode=3, stdout='inactive', stderr='sensitive diagnostic')):
            with self.assertRaisesRegex(RuntimeError, '^service_not_active_research$'):
                verifier.run(['fixed-command'], failure_reason='service_not_active_research')

    def test_timeout_has_phase_without_exception_output(self):
        with patch.object(verifier.subprocess, 'run', side_effect=subprocess.TimeoutExpired(
                ['fixed-command'], 45, output='sensitive diagnostic')):
            with self.assertRaisesRegex(RuntimeError, '^origin_tls_probe_failed_timeout$'):
                verifier.run(['fixed-command'], failure_reason='origin_tls_probe_failed')

    def test_success_stdout_preserved(self):
        with patch.object(verifier.subprocess, 'run', return_value=SimpleNamespace(
                returncode=0, stdout='{"status":"live_logging_verified"}', stderr='')):
            self.assertEqual(verifier.run(['fixed-command']), '{"status":"live_logging_verified"}')


if __name__ == '__main__':
    unittest.main()
