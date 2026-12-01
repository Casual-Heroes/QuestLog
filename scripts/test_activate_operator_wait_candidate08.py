import ast,copy,unittest
from unittest.mock import patch
from scripts import activate_operator_wait_candidate08 as activation

class Activation08Tests(unittest.TestCase):
    def fixture(self):
        checks={key:'passed' for key in ('binding','artifact','terminal','result')}
        task={'id':'owned-task','state':'completed','chat_id':'01a1df7b-a138-7c80-8895-9404297fd20e','turn_id':'actual-turn',
            'evidence':{'checks':checks,'artifacts':[{'name':'executor-result-owned.json','sha256':'a'*64}]}}
        records=[{'name':'executor-result-owned.json','sha256':'a'*64,'receipt':{'schema':'questlog.executor.result.v1',
            'task_id':'owned-task','turn_id':'actual-turn','native_configuration_sha256':activation.CONFIG,'checks':checks}}]
        return task,records
    def test_acceptance_needs_real_completed_turn_and_received_matching_bytes(self):
        task,records=self.fixture();self.assertTrue(activation.canary_verified(task,records))
        self.assertFalse(activation.canary_verified(task,[]))
        for state in ('queued','running','failed','blocked'):
            self.assertFalse(activation.canary_verified({**task,'state':state},records))
    def test_old_configuration_receipt_or_different_turn_is_not_live_acceptance(self):
        task,records=self.fixture();records[0]['receipt']['native_configuration_sha256']='f'*64
        self.assertFalse(activation.canary_verified(task,records))
        task,records=self.fixture();records[0]['receipt']['turn_id']='different-turn'
        self.assertFalse(activation.canary_verified(task,records))
    def test_actual_result_hash_and_check_set_required(self):
        task,records=self.fixture();records[0]['sha256']='f'*64
        self.assertFalse(activation.canary_verified(task,records))
        task,records=self.fixture();task['evidence']['checks']={'invented':'passed'}
        self.assertFalse(activation.canary_verified(task,records))
    def test_noninteractive_activation_never_reaches_sudo(self):
        with patch('sys.argv',['activate','--apply','--confirm-site-restart']),patch('sys.stdin.isatty',return_value=False),patch('subprocess.run') as run:
            with self.assertRaises(RuntimeError):activation.main()
            run.assert_not_called()
    def test_remote_program_preserves_old_user_worker_and_never_restarts_core_app(self):
        ast.parse(activation.REMOTE)
        self.assertIn('core-20261116-candidate08',activation.REMOTE)
        self.assertIn('before-candidate08',activation.REMOTE)
        self.assertIn('core-20261116-candidate05',activation.REMOTE)
        self.assertNotIn('alfador-core.service',activation.REMOTE)
    def test_warmup_retries_only_not_yet_live_not_denial_or_mismatched_contract(self):
        with patch.object(activation,'verify_receipt_discovery',side_effect=[activation.ActivationPending('signed_receipt_contract_not_live'),None]) as check,patch('time.sleep'):
            activation.wait_for_site();self.assertEqual(check.call_count,2)
        for reason in ('signed_receipt_discovery_http_403','signed_receipt_contract_mismatch'):
            with patch.object(activation,'verify_receipt_discovery',side_effect=activation.ActivationPending(reason)),patch('time.sleep') as sleep:
                with self.assertRaisesRegex(activation.ActivationPending,reason):activation.wait_for_site()
                sleep.assert_not_called()
