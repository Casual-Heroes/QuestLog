import ast,json,unittest
from types import SimpleNamespace
from unittest.mock import patch
from scripts import activate_operator_wait_candidate05 as activation

class ActivationTests(unittest.TestCase):
    def test_noninteractive_worker_cannot_invoke_owner_activation(self):
        with patch('sys.argv',['activate','--apply','--confirm-site-restart']),patch('sys.stdin.isatty',return_value=False),patch('subprocess.run') as run:
            with self.assertRaisesRegex(RuntimeError,'own terminal'):activation.main()
            run.assert_not_called()

    def test_root_cannot_accidentally_use_root_ssh_identity(self):
        with patch('sys.argv',['activate','--apply','--confirm-site-restart']),patch('sys.stdin.isatty',return_value=True),patch('os.geteuid',return_value=0),patch('subprocess.run') as run:
            with self.assertRaisesRegex(RuntimeError,'not under sudo'):activation.main()
            run.assert_not_called()

    def test_remote_program_has_exact_preserved_user_worker_and_no_product_restart(self):
        ast.parse(activation.REMOTE)
        self.assertIn('previous_unit_retained',activation.REMOTE)
        self.assertNotIn('alfador-core.service',activation.REMOTE)
        self.assertIn('late old task preserved',activation.REMOTE)
        self.assertIn('existing backup preserved',activation.REMOTE)

    def test_public_pins_are_closed_sha256_not_execution_credentials(self):
        for value in (activation.CONFIG,activation.PROOF,activation.REGISTRATION):
            self.assertRegex(value,r'^[a-f0-9]{64}$')

    def test_logging_failure_keeps_exact_safe_reason_not_traceback_or_stderr(self):
        result=SimpleNamespace(returncode=1,stdout=json.dumps({'status':'verification_not_complete','reason':'unexpected_https_probe_status'}),stderr='must not display')
        with patch('subprocess.run',return_value=result):
            with self.assertRaisesRegex(activation.ActivationPending,'^logging_unexpected_https_probe_status$'):
                activation.verify_logging()

    def test_invalid_logging_output_is_not_printed_or_accepted(self):
        for raw in ('not JSON','[]',json.dumps({'status':'verification_not_complete','reason':'unsafe message with spaces'})):
            with patch('subprocess.run',return_value=SimpleNamespace(returncode=1,stdout=raw)):
                with self.assertRaises(activation.ActivationPending):activation.verify_logging()

    def test_logging_success_requires_both_exit_zero_and_verified_receipt(self):
        for code,status in ((0,'verification_not_complete'),(1,'live_logging_verified')):
            with patch('subprocess.run',return_value=SimpleNamespace(returncode=code,stdout=json.dumps({'status':status}))):
                with self.assertRaises(activation.ActivationPending):activation.verify_logging()
        with patch('subprocess.run',return_value=SimpleNamespace(returncode=0,stdout=json.dumps({'status':'live_logging_verified'}))),patch('builtins.print'):
            activation.verify_logging()

    def test_resume_cannot_silently_register_another_proof(self):
        activation.require_resume_registration({'verification_sha256':activation.PROOF})
        with self.assertRaisesRegex(RuntimeError,'not current'):
            activation.require_resume_registration({'verification_sha256':'a'*64})

    def test_resume_path_skips_registration_and_production_restart(self):
        tree=ast.parse(__import__('inspect').getsource(activation.main))
        guards=[node for node in ast.walk(tree) if isinstance(node,ast.If)
            and ast.unparse(node.test)=='not a.resume_after_logging']
        self.assertEqual(len(guards),1)
        body=ast.unparse(guards[0])
        self.assertIn('register-executor',body);self.assertIn("'restart', 'casualheroes'",body)
