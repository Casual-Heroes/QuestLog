"""Check live registration fences without mutating a Dispatcher database."""
import copy
import unittest
from unittest.mock import patch

from scripts import promote_windows_product_installers as bootstrap


class RegistrationFenceTests(unittest.TestCase):
    def setUp(self):
        self.current={k:k for k in ('worker_id','device_id','repository','worktree','chat_id','lock_id','public_key','team')}
        self.current.update(revision=7,enabled=True,binding_digest='a'*64,allowed_actions=['review'])
        self.registration=copy.deepcopy(self.current)
        self.registration['allowed_actions']=['review','install','rollback']
        self.plan={'roles':{'desktop':{'worker_id':'worker_id','expected_revision':7,'old_binding_digest':'a'*64}}}

    def validate(self,mode='check',tasks=None,current=None):
        with patch.object(bootstrap,'evidence',return_value=(self.registration,{})),\
             patch.object(bootstrap.state,'latest',return_value=current or self.current),\
             patch.object(bootstrap.state,'all_latest',return_value=tasks or []):
            return bootstrap.validate_workers(None,self.plan,mode,now=100)

    def test_exact_idle_worker_is_ready_without_changes(self):
        self.assertEqual(set(self.validate()),{'desktop'})
        self.assertTrue(self.current['enabled'])

    def test_live_queue_or_reserved_dispatch_prevents_suspension(self):
        for task in ({'state':'queued','authorized_until':101},
                     {'state':next(iter(bootstrap.service.ACTIVE)),'authorized_until':None}):
            with self.subTest(task=task),self.assertRaisesRegex(ValueError,'active_or_authorized_windows_work_preserved'):
                self.validate('suspend',[{'worker_id':'worker_id',**task}])

    def test_promotion_requires_exact_suspended_revision(self):
        with self.assertRaisesRegex(ValueError,'windows_registration_changed'):self.validate('promote')
        stopped={**self.current,'enabled':False,'revision':8}
        self.assertEqual(set(self.validate('promote',current=stopped)),{'desktop'})
        stopped['revision']=9
        with self.assertRaisesRegex(ValueError,'windows_registration_changed'):
            self.validate('promote',current=stopped)

    def test_restart_permission_or_identity_drift_is_rejected(self):
        self.registration['allowed_actions'].append('restart')
        with self.assertRaisesRegex(ValueError,'only_pinned_install_and_rollback_added'):self.validate()
        self.registration['worktree']='other-worktree'
        with self.assertRaisesRegex(ValueError,'windows_identity_reassignment_forbidden'):self.validate()
