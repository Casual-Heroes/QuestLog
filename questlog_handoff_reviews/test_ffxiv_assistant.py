import json
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, insert, update

from . import ffxiv_assistant, store


class FFXIVAssistantTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.addCleanup(self.engine.dispose)
        store.metadata.create_all(self.engine)
        context = self.engine.begin()
        self.db = self.enterContext(context)
        self.db.execute(insert(store.policy).values(
            id='handoffs', enabled=True, owner_ids='[7]', generation='pilot', position=0,
        ))

    def register(self, *, prefix='inbox/'):
        return store.arrival(self.db, {
            'event': 'handoff_review_required', 'path': prefix + ffxiv_assistant.ARTIFACT,
            'sha256': ffxiv_assistant.SHA256, 'bytes': 2558, 'status': 'unreviewed',
            'execution_authorized': False, 'at_utc': '2026-11-24T18:33:00Z',
        })[0]

    def test_no_review_or_duplicate_produces_no_ready_event(self):
        self.assertEqual(ffxiv_assistant.snapshot(self.db, 7)['status'], 'awaiting_questlog_review')
        self.register()
        self.register(prefix='inbox/other/')
        result = ffxiv_assistant.snapshot(self.db, 7)
        self.assertEqual(result['status'], 'review_identity_ambiguous')
        self.assertEqual(result['scope'], 'full_game')
        self.assertEqual(result['events'], [])
        with self.assertRaises(store.Rejected):
            ffxiv_assistant.snapshot(self.db, 8)

    def test_ready_approval_and_verified_receipt_remain_distinct(self):
        row = self.register()
        with patch.object(ffxiv_assistant.execution, 'verified_completions') as completions:
            plan = {'action': 'review_only', 'target': 'addon'}
            plan_digest = store.digest(plan)
            self.db.execute(update(store.reviews).values(
                plan_json=json.dumps(plan), plan_digest=plan_digest, status='ready', revision=2,
            ))
            store.audit(self.db, row, 'acknowledge', 7)
            ready = ffxiv_assistant.snapshot(self.db, 7)
            self.assertEqual([e['type'] for e in ready['events']], ['acknowledged', 'review_ready'])
            self.assertEqual(ready, ffxiv_assistant.snapshot(self.db, 7))
            self.db.execute(update(store.reviews).values(
                status='approved', revision=3, approval_expires_at=4_000_000_000,
            ))
            store.audit(self.db, {**row, 'plan_digest': plan_digest, 'revision': 3}, 'approve', 7)
            completions.return_value = {}
            approved = ffxiv_assistant.snapshot(self.db, 7)
            self.assertEqual([e['type'] for e in approved['events']], ['acknowledged', 'approved'])
            completions.return_value = {
                row['id']: {'receipt_name': 'verified.json', 'receipt_sha256': 'a' * 64}
            }
            completed = ffxiv_assistant.snapshot(self.db, 7)
            self.assertEqual([e['type'] for e in completed['events']],
                             ['acknowledged', 'approved', 'completed'])
