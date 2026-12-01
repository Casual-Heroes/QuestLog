"""Exercise Core install intake and owner approval against the disposable store."""

from django.test import SimpleTestCase
from sqlalchemy import select

from questlog_dispatcher import service, state, workflow
from questlog_dispatcher import tests as dispatcher_tests

from . import context, core_installs, execution, store as h
from .test_context import descriptor, envelope


class CoreInstallIntakeTests(SimpleTestCase):
    setUpBase = dispatcher_tests.DispatcherTests.setUpBase
    setUp = dispatcher_tests.DispatcherTests.setUp
    db = dispatcher_tests.DispatcherTests.db

    def request(self):
        release = '20261122-r110-synthetic'
        event = {'event': 'handoff_review_required',
                 'path': f'from-server-b/alfador-core-{release}-install.zip',
                 'sha256': 'a'*64, 'bytes': 1024, 'status': 'unreviewed',
                 'execution_authorized': False, 'at_utc': '2026-11-22T19:00:00Z'}
        with self.db() as db:
            configuration = {**self.worker, 'recipes': {core_installs.RECIPE: 'f'*64}}
            service.register(db, configuration, service.registered(db, self.worker['worker_id'])['revision'])
            context.configure(db, True)
            row, _ = h.arrival(db, event)
            description = descriptor(row['sha256'])
            description['install_location'] = '/srv/alfador-core/releases/'+release
            context.save(db, row['id'], row['sha256'], context.interpret(row['sha256'], envelope(description)))
            row = db.execute(select(h.reviews).where(h.reviews.c.id == row['id'])).mappings().one()
            proof = {'state': 'ready', 'release_id': release, 'artifact_sha256': row['sha256'],
                     'baseline_release': '20261122-r109-synthetic', 'baseline_manifest_sha256': 'b'*64}
            return dict(row), context.latest(db, [row['id']])[row['id']]['context_digest'], proof

    def test_import_binds_once_and_only_owner_decision_queues_install(self):
        row, digest, proof = self.request()
        with self.db() as db:
            task = core_installs.bind(db, row['id'], row['revision'], digest, proof)
            self.assertEqual(task['state'], 'pending_approval')
            self.assertIsNone(task['authorized_until'])
            actor = db.execute(select(h.events.c.actor_id).where(
                h.events.c.review_id == row['id'], h.events.c.action == 'prepare')).scalar_one()
            self.assertIsNone(actor)
        with self.db() as db, self.assertRaises(h.Rejected):
            core_installs.bind(db, row['id'], row['revision'], digest, proof)
        with self.db() as db:
            ready = db.execute(select(h.reviews).where(h.reviews.c.id == row['id'])).mappings().one()
            self.assertTrue(execution.require_approvable(db, dict(ready))['approval_available'])
            approved = execution.approve_sender(db, row['id'], {'action': 'approve_sender',
                'expected_revision': ready['revision'], 'sha256': row['sha256'], 'context_digest': digest}, 1)
            workflow.review_decision(db, approved, 'approve', 1, '')
            self.assertEqual(state.latest(db, 'dispatcher_task', task['id'])['state'], 'queued')

    def test_already_installed_or_changed_package_cannot_prepare_a_task(self):
        row, digest, proof = self.request()
        for changed in ({'state': 'already_current'}, {'artifact_sha256': 'c'*64}):
            with self.db() as db, self.assertRaises(h.Rejected):
                core_installs.bind(db, row['id'], row['revision'], digest, {**proof, **changed})
        with self.db() as db:
            self.assertEqual(state.all_latest(db, 'dispatcher_task'), [])
