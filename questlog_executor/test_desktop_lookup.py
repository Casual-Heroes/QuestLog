import json
import time
import unittest
from unittest.mock import Mock
from uuid import uuid4

from . import desktop_lookup as lookup
from .engine import Engine
from .state import Halt


class DesktopLookupTests(unittest.TestCase):
    def test_worker_retains_failed_state_and_evidence_for_blocked_lookup(self):
        task = {'id': str(uuid4()), 'dispatch_id': str(uuid4())}
        active = {'execution_id': str(uuid4()), 'step': {
            'index': 0, 'phase': 'result', 'result': {
                'exitCode': 1, 'stderr': '', 'stdout': json.dumps({
                    'schema': 'questlog.desktop-reforged-lookup.v1',
                    'probe_id': str(uuid4()), 'result': 'blocked', 'code': 'chat_not_ready',
                }),
            },
        }}
        engine = Mock(spec=Engine)
        engine.journal = Mock()
        receipt = {'sha256': 'a' * 64}
        engine.receipt.return_value = receipt
        step = {'transport': 'desktop-reforged-lookup-v1', 'pins': {}}

        with self.assertRaisesRegex(Halt, 'desktop_lookup_chat_not_ready'):
            Engine.step(engine, task, active, step, 0, [], False)

        self.assertEqual(active['step']['phase'], 'failed')
        self.assertEqual(active['step']['artifact'], receipt)
        self.assertEqual(active['step']['desktop_lookup_failure'], 'desktop_lookup_chat_not_ready')
        engine.journal.put.assert_called_once_with('active', active)

    def test_exact_action_checks_and_live_owner_approval_required(self):
        task = {'worker_id':lookup.WORKER, 'team':'desktop', 'action':'test',
                'checks':list(lookup.REQUIRED), 'approval_revision':2, 'approval_expires_at':int(time.time())+60}
        lookup.authorize(task)
        for change in ({'action':'review'}, {'approval_revision':None}, {'approval_expires_at':1},
                       {'worker_id':str(uuid4())}, {'checks':list(lookup.REQUIRED-{'no_tools'})}):
            with self.subTest(change=change), self.assertRaisesRegex(Halt,'exact_desktop_lookup_approval_required'):
                lookup.authorize({**task, **change})

    def test_public_result_only_returns_bounded_correlation_fields(self):
        value = {'schema':'questlog.desktop-reforged-lookup.v1', 'probe_id':str(uuid4()),
                 'result':'user_interface_reply_verified', 'submitted':True, 'desktop_version':'1.0.71',
                 'target':'Reforged Greatsword', 'expected_release':'2.3.8.1',
                 'submitted_utc':'2026-11-22T22:37:00+00:00','finished_utc':'2026-11-22T22:37:02+00:00',
                 'reply':'Synthetic private clipboard text'}
        public = lookup.public_result(json.dumps(value))
        self.assertNotIn('reply', public)
        self.assertTrue(public['broker_correlation_required'])
        with self.assertRaisesRegex(Halt,'invalid_desktop_lookup_result'):
            lookup.public_result(json.dumps({**value, 'submitted':False}))
        with self.assertRaisesRegex(Halt,'desktop_lookup_chat_not_ready'):
            lookup.public_result(json.dumps({**value, 'result':'blocked', 'code':'chat_not_ready'}))
