import unittest
from sqlalchemy import create_engine, insert, text
from sqlalchemy.orm import Session
from questlog_handoff_reviews import store as h
from questlog_dispatcher import state
from scripts import optimize_dispatcher_store as plan


class DispatcherStoreIndexTests(unittest.TestCase):
    def test_existing_store_remains_ready_before_optional_online_index_is_applied(self):
        engine = create_engine('sqlite:///:memory:')
        h.metadata.create_all(engine)
        with Session(engine) as db:
            db.execute(text('DROP INDEX ' + plan.INDEX))
            self.assertTrue(h.ready(db))
        engine.dispose()

    def test_new_store_has_the_covering_index_without_a_uniqueness_change(self):
        index = next(i for i in h.events.indexes if i.name == plan.INDEX)
        self.assertEqual([c.name for c in index.columns], plan.COLUMNS)
        self.assertFalse(index.unique)

    def test_snapshot_results_ignore_newer_nonce_times_and_preserve_revisions(self):
        engine = create_engine('sqlite:///:memory:')
        h.metadata.create_all(engine)
        with Session(engine) as db:
            state.append(db, 'dispatcher_worker', 'worker-one', {'id': 'worker-one', 'revision': 1})
            state.append(db, 'dispatcher_worker', 'worker-one', {'id': 'worker-one', 'revision': 2})
            db.execute(insert(h.events), [{'id': 'nonce-' + str(i), 'review_id': 'worker-one',
                'action': 'dispatcher_nonce', 'actor_id': None, 'revision': 0, 'created_at': 2000000000 + i,
                'plan_json': '{}', 'plan_digest': None} for i in range(1000)])
            self.assertEqual(state.latest(db, 'dispatcher_worker', 'worker-one')['revision'], 2)
            self.assertEqual(state.all_latest(db, 'dispatcher_worker'), [{'id': 'worker-one', 'revision': 2}])
        engine.dispose()

    def test_existing_different_or_partial_index_is_not_silently_replaced(self):
        self.assertIsNone(plan.index_columns([]))
        rows = [{'Key_name': plan.INDEX, 'Seq_in_index': i + 1, 'Non_unique': 1,
                 'Sub_part': None, 'Column_name': c} for i, c in enumerate(plan.COLUMNS)]
        self.assertEqual(plan.index_columns(rows), plan.COLUMNS)
        with self.assertRaisesRegex(ValueError, 'different_definition'):
            plan.index_columns(rows[:-1])
        rows[0]['Non_unique'] = 0
        with self.assertRaisesRegex(ValueError, 'different_definition'):
            plan.index_columns(rows)
