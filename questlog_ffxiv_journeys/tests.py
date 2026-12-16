"""Isolated FFXIV Journeys: real independent grants, no production or provider calls."""
from copy import deepcopy
import json
from uuid import uuid4
from unittest.mock import patch

from django.test import SimpleTestCase
from sqlalchemy import insert, select, update, func, event, text

from app.alfador_tracker import tests as auth_tests, schema as a, service as auth
from app.alfador_tracker.protocol import (SCOPES, ENROLLMENT_SCOPE, GAMEPLAY_SCOPES, TrackerError)
from . import service as core, schema as s, state
from . import wire, views
from jsonschema import Draft202012Validator
from django.test import RequestFactory, Client, override_settings
from types import SimpleNamespace
from django.template import Engine
from django.http import HttpResponseForbidden


def csrf_failure(request, reason=''):
    return HttpResponseForbidden('Blocked')


class JourneyTests(SimpleTestCase):
    db = auth_tests.TrackerTests.db
    authorization = auth_tests.TrackerTests.authorization
    issue = auth_tests.TrackerTests.issue

    def setUp(self):
        auth_tests.TrackerTests.setUp(self)
        @event.listens_for(self.engine, 'begin')
        def begin(connection):
            connection.exec_driver_sql('BEGIN')
        s.metadata.create_all(self.engine)
        self.scopes = ' '.join((*SCOPES, ENROLLMENT_SCOPE, *GAMEPLAY_SCOPES))
        with self.db() as db:
            db.execute(text('ALTER TABLE web_users ADD COLUMN email_verified INTEGER DEFAULT 1'))
            for field, definition in (('session_token','TEXT'),('session_type','TEXT'),('is_public','INTEGER DEFAULT 0'),
                ('is_hardcore','INTEGER DEFAULT 0'),('session_start_ts','BIGINT'),
                ('session_death_count','INTEGER DEFAULT 0'),('lifetime_playtime_sec','BIGINT DEFAULT 0')):
                db.execute(text('ALTER TABLE sl_collection_sessions ADD COLUMN '+field+' '+definition))
            db.execute(insert(s.policy).values(id='ffxiv', enabled=True, owner_ids='[1,2]'))
            db.execute(update(a.clients).values(scopes=self.scopes))
            self.issued, _ = self.issue(db, scope=self.scopes)
            self.principal = auth.authenticate(db, self.issued['access_token'], ENROLLMENT_SCOPE, '1.0.15', '1', now=self.now)
        self.claim = {'name': 'Synthetic FFXIV Journey', 'character_label': 'Synthetic Character',
                      'character_commitment': 'a'*64, 'journey_id': None}
        self.generation = 'b'*32

    def call(self, fn, *args, now=None):
        with self.db() as db:
            return fn(db, self.principal, *args, now=self.now if now is None else now)

    def linked(self):
        request = self.call(core.begin_link, self.claim)
        with self.db() as db:
            result = core.review(db, self.principal.owner, request['id'], 'approve', now=self.now)
        self.journey = result['journey_id']
        self.revision = 1
        return self.journey

    def mutate(self, fn, values, now=None):
        result = self.call(fn, self.journey, {'operation_id': str(uuid4()), 'expected_revision': self.revision, **values}, now=now)
        self.revision = result['revision']
        return result

    def start(self):
        self.linked()
        self.mutate(core.control, {'action': 'start', 'generation': self.generation})
        self.sequence = 0
        self.observe('context', context={'job_id': 35, 'level': 92, 'synced_level': 90,
            'territory_id': 1, 'world_id': 1, 'duty_id': 10}, life='alive')

    def observe(self, kind, now=None, **extra):
        self.sequence += 1
        return self.mutate(core.event, {'event': {'kind': kind, 'generation': self.generation,
            'sequence': self.sequence, 'observed_at': self.now if now is None else now, **extra}}, now=now)

    def snapshot(self, rows, complete=True):
        identity = core.opaque()
        self.mutate(core.watchlist, {'action': 'begin', 'snapshot_id': identity,
            'generation': self.generation, 'observed_at': self.now, 'complete': complete})
        chunks = 0
        for i in range(0, len(rows), 64):
            self.mutate(core.watchlist, {'action': 'chunk', 'snapshot_id': identity,
                'chunk_index': chunks, 'rows': rows[i:i+64]})
            chunks += 1
        self.mutate(core.watchlist, {'action': 'commit', 'snapshot_id': identity,
            'expected_chunks': chunks, 'expected_rows': len(rows)})
        return identity

    def rows(self, count=1, current=0):
        return [{'achievement_id': i+1, 'current': current, 'target': 100, 'completed': None} for i in range(count)]

    def test_resume_replaces_only_an_expired_wait_for_first_context(self):
        self.linked()
        attempt = {'expected_revision': self.revision, 'operation_id': str(uuid4()),
            'action': 'resume', 'generation': self.generation}
        started = self.call(core.control, self.journey, attempt)
        self.revision = started['revision']
        deadline = self.now + state.LEASE
        replacement = {**attempt, 'operation_id': str(uuid4()),
            'expected_revision': self.revision, 'generation': 'c' * 32}
        with self.assertRaises(TrackerError) as held:
            self.call(core.control, self.journey, replacement, now=deadline - 1)
        self.assertEqual(held.exception.code, 'already_tracking')

        context = {'kind': 'context', 'generation': self.generation, 'sequence': 1,
            'observed_at': deadline, 'life': 'alive', 'context': {
                'job_id': 35, 'level': 92, 'synced_level': None, 'territory_id': 1,
                'duty_id': None, 'world_id': 1}}
        with self.assertRaises(TrackerError) as late:
            self.mutate(core.event, {'event': context}, now=deadline)
        self.assertEqual(late.exception.code, 'source_expired_resume_required')
        self.assertEqual(self.call(core.control, self.journey, attempt, now=deadline)['revision'], self.revision)
        resumed = self.call(core.control, self.journey, replacement, now=deadline)
        self.revision = resumed['revision']
        self.assertFalse(resumed['state']['fresh'])
        self.assertEqual(resumed['state']['session_seconds'], 0)
        with self.assertRaises(TrackerError) as superseded:
            self.mutate(core.event, {'event': context}, now=deadline)
        self.assertEqual(superseded.exception.code, 'fresh_tracking_context_required')
        context['generation'] = replacement['generation']
        live = self.mutate(core.event, {'event': context}, now=deadline)
        self.assertTrue(live['state']['fresh'])
        self.assertEqual(live['state']['lease_until'], deadline + state.LEASE)

    def quest_sample(self, **changes):
        return {'schema': 'questlog.ffxiv-journey-quest-observation.v1',
                'operation_id': str(uuid4()), 'expected_revision': self.revision,
                'character_commitment': self.claim['character_commitment'], 'generation': self.generation,
                'sequence': 1, 'observed_at': self.now, 'status': 'partial',
                'normal': [{'work_id': 5061, 'step': 1}], **changes}

    def test_quest_observation_lease_retry_and_withdrawal(self):
        self.start()
        body = self.quest_sample()
        result = self.call(core.observe_quest_journal, self.journey, body)
        self.revision = result['revision']
        self.assertEqual(result['normal'], [{'work_id': 5061, 'step': 1, 'title': 'Molting Season'}])
        self.assertEqual(result['valid_until'], self.now + 10)
        self.assertEqual(self.call(core.observe_quest_journal, self.journey, body), result)
        self.assertEqual(self.call(core.operation, self.journey, body['operation_id'])['applied_revision'], self.revision)
        with self.db() as db:
            saved = db.execute(select(s.receipts.c.payload).where(
                s.receipts.c.journey_id == self.journey, s.receipts.c.operation_id == body['operation_id'])).scalar_one()
        self.assertEqual(json.loads(saved), {'kind': 'quest_journal', 'expected_revision': body['expected_revision']})
        self.observe('heartbeat', now=self.now + 7)
        expired = self.call(core.get_quest_journal, self.journey, now=self.now + 10)
        self.assertEqual((expired['status'], expired['normal']), ('unavailable', []))
        late = self.call(core.observe_quest_journal, self.journey, body, now=self.now + 10)
        self.assertEqual(late['revision'], self.revision)
        self.assertEqual(late['normal'], [])
        cleared = self.call(core.observe_quest_journal, self.journey,
            self.quest_sample(sequence=2, observed_at=self.now + 8, status='unavailable', normal=[]),
            now=self.now + 8)
        self.assertEqual((cleared['status'], cleared['normal']), ('unavailable', []))
        self.revision = cleared['revision']
        with self.assertRaisesRegex(TrackerError, 'sequence_regression'):
            self.call(core.observe_quest_journal, self.journey, self.quest_sample(observed_at=self.now + 8),
                      now=self.now + 8)

    def test_quest_observation_rejects_wrong_source_and_does_not_change_legacy_wire(self):
        self.start()
        for changes, error in (
            ({'character_commitment': 'd' * 64}, 'not_found'),
            ({'generation': 'd' * 32}, 'fresh_tracking_context_required'),
            ({'observed_at': self.now - 10}, 'stale_quest_observation'),
            ({'normal': [{'work_id': 5061, 'step': 1}, {'work_id': 5061, 'step': 2}]}, 'invalid_request'),
            ({'normal': []}, 'invalid_request'),
        ):
            with self.subTest(changes=changes), self.assertRaisesRegex(TrackerError, error):
                self.call(core.observe_quest_journal, self.journey, self.quest_sample(**changes))
        self.assertEqual(self.call(core.get, self.journey)['revision'], self.revision)
        result = self.call(core.observe_quest_journal, self.journey,
                           self.quest_sample(normal=[{'work_id': 65535, 'step': 0}]))
        self.assertIsNone(result['normal'][0]['title'])
        self.revision = result['revision']
        Draft202012Validator({**wire.document(), '$ref': '#/components/schemas/Journey'}).validate(
            self.call(core.get, self.journey))
        self.mutate(core.control, {'action': 'pause', 'generation': None})
        self.assertEqual(self.call(core.get_quest_journal, self.journey)['normal'], [])

    def test_quest_observation_missing_scope_foreign_and_revocation(self):
        self.start()
        body = self.quest_sample()
        result = self.call(core.observe_quest_journal, self.journey, body)
        with self.db() as db:
            issued, _ = self.issue(db, owner=2, scope=self.scopes)
            other = auth.authenticate(db, issued['access_token'], ENROLLMENT_SCOPE, '1.0.15', '1', now=self.now)
            issued, _ = self.issue(db, owner=1, scope=self.scopes)
            other_binding = auth.authenticate(db, issued['access_token'], ENROLLMENT_SCOPE, '1.0.15', '1', now=self.now)
            issued, _ = self.issue(db, owner=1, scope=' '.join(SCOPES))
            reader = auth.authenticate(db, issued['access_token'], SCOPES[2], '1.0.15', '1', now=self.now)
            db.execute(update(a.grants).where(a.grants.c.id == self.principal.grant).values(revoked_at=self.now))
        with self.db() as db:
            with self.assertRaisesRegex(TrackerError, 'not_found'):
                core.get_quest_journal(db, other, self.journey, self.now)
            with self.assertRaisesRegex(TrackerError, 'not_found'):
                core.observe_quest_journal(db, other, self.journey, body, self.now)
            with self.assertRaisesRegex(TrackerError, 'ffxiv_browser_link_required'):
                core.observe_quest_journal(db, other_binding, self.journey, body, self.now)
            with self.assertRaisesRegex(TrackerError, 'insufficient_scope'):
                core.observe_quest_journal(db, reader, self.journey, body, self.now)
            self.assertEqual(core.get_quest_journal(db, reader, self.journey, self.now)['normal'], [])
            self.assertEqual(core.get_quest_journal(db, reader, self.journey, self.now)['revision'], result['revision'])

    def test_reconnected_goals_wait_for_a_current_generation_snapshot(self):
        self.start()
        self.snapshot(self.rows(current=5))
        self.mutate(core.select_goals, {'achievement_ids': [1]})
        self.assertTrue(self.call(core.goals, self.journey)['results'][0]['fresh'])

        self.mutate(core.control, {'action': 'pause', 'generation': None})
        self.generation = 'c' * 32
        self.mutate(core.control, {'action': 'resume', 'generation': self.generation})
        self.sequence = 0
        self.observe('context', context={'job_id': 35, 'level': 92, 'synced_level': 90,
            'territory_id': 1, 'world_id': 1, 'duty_id': 10}, life='alive')
        retained = self.call(core.goals, self.journey)['results'][0]
        self.assertEqual(retained['current'], 5)
        self.assertIs(retained['fresh'], False)
        self.assertFalse(self.call(core.watch_page, self.journey)['fresh'])

        self.snapshot(self.rows(current=6), complete=False)
        self.assertFalse(self.call(core.goals, self.journey)['results'][0]['fresh'])
        self.snapshot(self.rows(current=7))
        current = self.call(core.goals, self.journey)['results'][0]
        self.assertEqual(current['current'], 7)
        self.assertIs(current['fresh'], True)
        self.assertTrue(self.call(core.watch_page, self.journey)['fresh'])

    def test_browser_review_required_and_disarmed_after_approval(self):
        request = self.call(core.begin_link, self.claim)
        self.assertEqual(request['status'], 'pending')
        with self.db() as db:
            self.assertEqual(db.execute(select(func.count()).select_from(s.journeys)).scalar(), 0)
            result = core.review(db, 1, request['id'], 'approve', now=self.now)
        result = self.call(core.get, result['journey_id'])
        self.assertEqual(result['state']['status'], 'paused')
        self.assertFalse(result['state']['fresh'])

    def test_review_deny_creates_no_journey(self):
        request = self.call(core.begin_link, self.claim)
        with self.db() as db:
            core.review(db, 1, request['id'], 'deny', now=self.now)
            self.assertEqual(db.execute(select(func.count()).select_from(s.journeys)).scalar(), 0)

    def test_foreign_owner_cannot_approve_request(self):
        request = self.call(core.begin_link, self.claim)
        with self.db() as db, self.assertRaises(TrackerError):
            core.review(db, 2, request['id'], 'approve', now=self.now)

    def test_expired_review_cannot_create_journey(self):
        request = self.call(core.begin_link, self.claim)
        with self.db() as db, self.assertRaises(TrackerError):
            core.review(db, 1, request['id'], 'approve', now=self.now+300)

    def test_replayed_browser_approval_rejected(self):
        request = self.call(core.begin_link, self.claim)
        with self.db() as db:
            core.review(db, 1, request['id'], 'approve', now=self.now)
        with self.db() as db, self.assertRaises(TrackerError):
            core.review(db, 1, request['id'], 'approve', now=self.now)

    def test_watchlist_full_import_not_truncated_to_display_limit(self):
        self.start()
        self.snapshot(self.rows(130))
        with self.db() as db:
            pages = [core.watch_page(db, self.principal, self.journey, offset=i, limit=50, now=self.now) for i in (0,50,100)]
        self.assertEqual(sum(len(p['results']) for p in pages), 130)
        self.assertEqual(pages[0]['count'], 130)

    def test_select_zero_one_two_three_and_reject_four(self):
        self.start()
        self.snapshot(self.rows(4))
        for ids in ([], [1], [1,2], [1,2,3]):
            result = self.mutate(core.select_goals, {'achievement_ids': ids})
            self.assertEqual(result['selected_achievements'], ids)
        with self.assertRaises(TrackerError):
            self.mutate(core.select_goals, {'achievement_ids': [1,2,3,4]})

    def test_partial_and_unavailable_do_not_clear_complete_watchlist(self):
        self.start()
        original = self.snapshot(self.rows(3))
        self.snapshot([], complete=False)
        result = self.call(core.watch_page, self.journey)
        self.assertEqual((result['count'], result['snapshot_id']), (3, original))

    def test_expired_watchlist_commit_preserves_active_membership_and_exact_replay(self):
        self.start()
        original = self.snapshot(self.rows(4))
        self.mutate(core.select_goals, {'achievement_ids': [1, 2, 3]})
        fresh_id = core.opaque()
        self.mutate(core.watchlist, {'action': 'begin', 'snapshot_id': fresh_id,
            'generation': self.generation, 'observed_at': self.now, 'complete': True})
        self.mutate(core.watchlist, {'action': 'chunk', 'snapshot_id': fresh_id,
            'chunk_index': 0, 'rows': self.rows(6)})
        fresh_commit = {'action': 'commit', 'snapshot_id': fresh_id, 'expected_chunks': 1,
            'expected_rows': 6, 'operation_id': str(uuid4()), 'expected_revision': self.revision}
        applied = self.call(core.watchlist, self.journey, fresh_commit, now=self.now + state.LEASE - 1)
        self.revision = applied['revision']
        self.assertNotEqual(fresh_id, original)
        self.assertEqual(applied['active_watchlist'], fresh_id)

        expired_id = core.opaque()
        self.mutate(core.watchlist, {'action': 'begin', 'snapshot_id': expired_id,
            'generation': self.generation, 'observed_at': self.now, 'complete': True},
            now=self.now + state.LEASE - 1)
        self.observe('heartbeat', now=self.now + state.LEASE - 1)
        after_lease = self.now + state.LEASE
        expired_commit = {'action': 'commit', 'snapshot_id': expired_id, 'expected_chunks': 0,
            'expected_rows': 0, 'operation_id': str(uuid4()), 'expected_revision': self.revision}
        before = self.call(core.get, self.journey, now=after_lease)
        with self.assertRaises(TrackerError) as failure:
            self.call(core.watchlist, self.journey, expired_commit, now=after_lease)
        self.assertEqual((failure.exception.code, failure.exception.status), ('snapshot_capture_expired', 409))
        with self.assertRaises(TrackerError) as missing:
            self.call(core.operation, self.journey, expired_commit['operation_id'], now=after_lease)
        self.assertEqual((missing.exception.code, missing.exception.status), ('not_found', 404))
        self.assertEqual(self.call(core.get, self.journey, now=after_lease), before)
        self.assertEqual(before['state']['generation'], self.generation)
        self.assertEqual(before['state']['status'], 'tracking')
        self.assertEqual(before['active_watchlist'], fresh_id)
        self.assertEqual(before['selected_achievements'], [1, 2, 3])
        replayed = self.call(core.watchlist, self.journey, fresh_commit, now=after_lease)
        self.assertEqual(replayed, before)
        receipt = self.call(core.operation, self.journey, fresh_commit['operation_id'], now=after_lease)
        self.assertEqual(receipt['applied_revision'], applied['revision'])
        self.assertEqual(receipt['current_revision'], before['revision'])
        self.assertTrue(receipt['accepted'])

    def test_watchlist_conflict_recovery_at_capture_deadline(self):
        self.start()
        saved = self.snapshot(self.rows(current=3))
        old, new = core.opaque(), core.opaque()
        begin = {'action': 'begin', 'generation': self.generation, 'complete': True,
                 'observed_at': self.now, 'snapshot_id': old}
        self.mutate(core.watchlist, begin)
        self.mutate(core.watchlist, {'action': 'chunk', 'snapshot_id': old,
                                    'chunk_index': 0, 'rows': self.rows(current=4)})
        commit = {'action': 'commit', 'snapshot_id': old, 'expected_chunks': 1,
                  'expected_rows': 1, 'expected_revision': self.revision, 'operation_id': str(uuid4())}
        self.observe('context', now=self.now + 1, life='alive',
                     context={'job_id': 35, 'level': 92, 'synced_level': 90,
                              'territory_id': 1, 'world_id': 1, 'duty_id': 10})
        with self.assertRaises(TrackerError) as conflict:
            self.call(core.watchlist, self.journey, commit, now=self.now + 1)
        self.assertEqual(conflict.exception.code, 'revision_conflict')
        deadline = self.now + state.LEASE
        self.observe('heartbeat', now=deadline - 1)
        replacement = {**begin, 'snapshot_id': new, 'observed_at': deadline - 1,
                       'operation_id': str(uuid4()), 'expected_revision': self.revision}
        with self.assertRaises(TrackerError) as overlap:
            self.call(core.watchlist, self.journey, replacement, now=deadline - 1)
        self.assertEqual(overlap.exception.code, 'snapshot_already_in_progress')
        with self.assertRaises(TrackerError):
            self.call(core.watchlist, self.journey, {**replacement, 'generation': 'c' * 32}, now=deadline)
        with self.db() as db:
            self.assertEqual(db.scalar(select(s.snapshots.c.status).where(s.snapshots.c.id == old)), 'staging')
        started = self.mutate(core.watchlist, replacement, now=deadline)
        self.assertEqual(started['active_watchlist'], saved)
        self.assertEqual(self.call(core.watchlist, self.journey, replacement, now=deadline), started)
        for late in ({'action': 'chunk', 'chunk_index': 1, 'rows': self.rows()},
                     {'action': 'commit', 'expected_chunks': 1, 'expected_rows': 1}):
            with self.assertRaises(TrackerError) as expired:
                self.mutate(core.watchlist, {**late, 'snapshot_id': old}, now=deadline)
            self.assertEqual(expired.exception.code, 'snapshot_context_expired')
        self.mutate(core.watchlist, {'action': 'chunk', 'snapshot_id': new, 'chunk_index': 0,
                                    'rows': self.rows(current=5)}, now=deadline)
        self.assertEqual(self.call(core.watch_page, self.journey, now=deadline)['snapshot_id'], saved)
        accepted = self.mutate(core.watchlist, {'action': 'commit', 'snapshot_id': new,
                               'expected_chunks': 1, 'expected_rows': 1}, now=deadline)
        self.assertEqual(accepted['active_watchlist'], new)
        self.assertEqual(self.call(core.watch_page, self.journey, now=deadline)['results'][0]['current'], 5)

    def test_watchlist_replacement_cannot_cross_pause_or_reuse_expired_capture(self):
        self.start()
        old = core.opaque()
        begin = {'action': 'begin', 'generation': self.generation, 'complete': True,
                 'observed_at': self.now, 'snapshot_id': old}
        self.mutate(core.watchlist, begin)
        deadline = self.now + state.LEASE
        self.observe('heartbeat', now=deadline - 1)
        with self.assertRaises(TrackerError):
            self.mutate(core.watchlist, {**begin, 'snapshot_id': core.opaque()}, now=deadline)
        self.mutate(core.control, {'action': 'pause', 'generation': None}, now=deadline)
        with self.assertRaises(TrackerError) as paused:
            self.mutate(core.watchlist, {**begin, 'snapshot_id': core.opaque(),
                                        'observed_at': deadline}, now=deadline)
        self.assertEqual(paused.exception.code, 'fresh_tracking_context_required')
        with self.db() as db:
            self.assertEqual(db.scalar(select(s.snapshots.c.status).where(s.snapshots.c.id == old)), 'staging')

    def test_complete_empty_is_not_unavailable(self):
        self.start()
        self.snapshot([])
        result = self.call(core.watch_page, self.journey)
        self.assertEqual((result['count'], result['completeness']), (0, 'complete'))

    def test_missing_watchlist_is_unknown_not_empty(self):
        self.start()
        result = self.call(core.watch_page, self.journey)
        self.assertEqual((result['count'], result['completeness']), (None, 'unavailable'))

    def test_removed_selection_retains_last_confirmed_progress(self):
        self.start()
        self.snapshot(self.rows(current=12))
        self.mutate(core.select_goals, {'achievement_ids': [1]})
        self.snapshot([])
        card = self.call(core.goals, self.journey)['results'][0]
        self.assertEqual(card['current'], 12)
        self.assertFalse(card['watched'])
        self.assertTrue(card['requires_attention'])

    def test_unknown_counts_rewards_and_names_not_zero_or_invented(self):
        self.start()
        self.snapshot([{'achievement_id': 1, 'current': None, 'target': None, 'completed': None}])
        self.mutate(core.select_goals, {'achievement_ids': [1]})
        card = self.call(core.goals, self.journey)['results'][0]
        for key in ('name', 'reward', 'current', 'target', 'remaining', 'completed', 'session_progress'):
            self.assertIsNone(card[key])

    def test_comparable_session_progress_uses_native_counters(self):
        self.start()
        self.snapshot(self.rows(current=12))
        self.mutate(core.select_goals, {'achievement_ids': [1]})
        self.snapshot(self.rows(current=15))
        card = self.call(core.goals, self.journey)['results'][0]
        self.assertEqual((card['remaining'], card['session_progress']), (85, 3))

    def test_goal_progress_not_inferred_from_duty_completion(self):
        self.start()
        self.snapshot(self.rows(current=12))
        self.mutate(core.select_goals, {'achievement_ids': [1]})
        self.observe('duty_started', duty_id=10)
        self.observe('duty_completed', duty_id=10)
        self.assertEqual(self.call(core.goals, self.journey)['results'][0]['current'], 12)

    def test_death_alive_death_and_wipes_are_separate(self):
        self.start()
        self.observe('duty_started', duty_id=10)
        self.observe('player_died')
        self.observe('player_died')
        self.observe('duty_wiped', duty_id=10)
        self.observe('alive_again')
        result = self.observe('player_died')
        self.assertEqual(result['state']['total_deaths'], 2)
        self.assertEqual(result['state']['duty']['reported_wipes'], 1)

    def test_baseline_dead_not_counted_as_death(self):
        self.start()
        result = self.observe('context', context={'job_id': 35, 'level': 92, 'synced_level': None,
            'territory_id': 1, 'world_id': 1, 'duty_id': 10}, life='dead')
        self.assertEqual(result['state']['total_deaths'], 0)

    def test_idempotent_event_replay_not_counted_twice(self):
        self.start()
        data = {'expected_revision': self.revision, 'operation_id': str(uuid4()),
            'event': {'kind': 'player_died', 'generation': self.generation, 'sequence': 2, 'observed_at': self.now}}
        first = self.call(core.event, self.journey, data)
        second = self.call(core.event, self.journey, data)
        self.assertEqual(first, second)
        self.assertEqual(second['state']['total_deaths'], 1)
        with self.assertRaises(TrackerError):
            self.call(core.event, self.journey, {**data, 'event': {**data['event'], 'kind': 'alive_again'}})

    def test_revision_conflict_rolls_back_snapshot_and_history(self):
        self.start()
        with self.db() as db:
            before = db.execute(select(func.count()).select_from(s.receipts)).scalar()
        with self.assertRaises(TrackerError):
            self.call(core.control, self.journey, {'expected_revision': 1, 'operation_id': str(uuid4()), 'action': 'pause', 'generation': None})
        with self.db() as db:
            self.assertEqual(db.execute(select(func.count()).select_from(s.receipts)).scalar(), before)

    def test_exact_next_context_can_cross_unrelated_revision(self):
        self.start()
        prior_revision = self.revision
        self.snapshot(self.rows(current=1))
        moved_revision = self.revision
        frame = {'kind': 'context', 'generation': self.generation, 'sequence': 2,
                 'observed_at': self.now + 1, 'life': 'alive',
                 'context': {'job_id': 35, 'level': 93, 'synced_level': 90,
                             'territory_id': 1, 'world_id': 1, 'duty_id': 10}}
        request = {'expected_revision': prior_revision, 'operation_id': str(uuid4()), 'event': frame}
        for changes, at in (
            ({'sequence': 3}, self.now + 1),
            ({'generation': 'c'*32}, self.now + 1),
            ({'kind': 'heartbeat'}, self.now + 1),
            ({'observed_at': self.now + state.LEASE}, self.now + state.LEASE),
        ):
            update_event = {**frame, **changes}
            if update_event['kind'] == 'heartbeat':
                update_event.pop('context')
                update_event.pop('life')
            with self.assertRaises(TrackerError) as error:
                self.call(core.event, self.journey, {**request, 'event': update_event}, now=at)
            self.assertEqual(error.exception.code, 'revision_conflict')
        accepted = self.call(core.event, self.journey, request, now=self.now + 1)
        self.assertEqual(accepted['revision'], moved_revision + 1)
        self.assertEqual(self.call(core.operation, self.journey, request['operation_id'])['applied_revision'],
                         accepted['revision'])
        replay = self.call(core.event, self.journey, request, now=self.now + 1)
        self.assertEqual(replay['revision'], accepted['revision'])
        self.revision = accepted['revision']
        self.mutate(core.control, {'action': 'pause', 'generation': None}, now=self.now + 2)
        with self.assertRaises(TrackerError) as paused:
            self.call(core.event, self.journey, {**request, 'operation_id': str(uuid4()),
                                                'expected_revision': accepted['revision'],
                                                'event': {**frame, 'sequence': 3}}, now=self.now + 2)
        self.assertEqual(paused.exception.code, 'revision_conflict')

    def test_clock_advances_only_during_source_lease_and_reads_are_pure(self):
        self.start()
        first = self.call(core.get, self.journey, now=self.now+5)
        late = self.call(core.get, self.journey, now=self.now+60)
        self.assertEqual(first['state']['played_seconds'], 5)
        self.assertEqual(late['state']['played_seconds'], 10)
        self.assertFalse(late['state']['fresh'])
        self.assertIsNone(late['state']['context'])
        self.assertEqual(first['revision'], late['revision'])

    def test_rates_available_after_positive_own_clock(self):
        self.start()
        self.observe('player_died')
        result = self.call(core.get, self.journey, now=self.now+1)
        self.assertEqual(result['state']['session_deaths_per_hour'], 3600)

    def test_stale_future_bool_unknown_fields_rejected(self):
        self.start()
        base = {'kind': 'heartbeat', 'generation': self.generation, 'sequence': 2, 'observed_at': self.now}
        for changed in ({'observed_at': self.now-10}, {'observed_at': self.now+1}, {'sequence': True}, {'owner_id': 2}):
            with self.subTest(changed=changed), self.assertRaises(TrackerError):
                self.mutate(core.event, {'event': {**base, **changed}})

    def test_expired_generation_requires_new_baseline(self):
        self.start()
        with self.assertRaises(TrackerError):
            self.observe('heartbeat', now=self.now+11)
        self.generation = 'c'*32
        self.mutate(core.control, {'action': 'resume', 'generation': self.generation}, now=self.now+11)
        self.sequence = 0
        self.observe('context', now=self.now+11, context={'job_id': 1, 'level': 1, 'synced_level': None,
            'territory_id': 1, 'world_id': 1, 'duty_id': None}, life='dead')
        self.assertEqual(self.call(core.get, self.journey, now=self.now+11)['state']['total_deaths'], 0)

    def test_unlink_preserves_history_and_watchlist_and_blocks_old_grant(self):
        self.start()
        self.snapshot(self.rows(current=12))
        self.observe('player_died')
        with self.db() as db:
            result = core.unlink(db, 1, self.journey, self.revision, now=self.now)
        self.assertFalse(result['linked'])
        self.assertEqual(result['state']['total_deaths'], 1)
        self.revision = result['revision']
        with self.assertRaises(TrackerError):
            self.observe('alive_again')
        self.assertEqual(self.call(core.watch_page, self.journey)['count'], 1)

    def test_same_character_relink_requires_new_browser_approval(self):
        self.start()
        with self.db() as db:
            core.unlink(db, 1, self.journey, self.revision, now=self.now)
        request = self.call(core.begin_link, {**self.claim, 'journey_id': self.journey})
        self.assertEqual(request['status'], 'pending')
        with self.db() as db:
            core.review(db, 1, request['id'], 'approve', now=self.now)
        self.assertEqual(self.call(core.get, self.journey)['state']['status'], 'paused')

    def test_wrong_character_never_replaces_existing_commitment(self):
        self.start()
        with self.db() as db:
            core.unlink(db, 1, self.journey, self.revision, now=self.now)
        with self.assertRaises(TrackerError):
            self.call(core.begin_link, {**self.claim, 'journey_id': self.journey, 'character_commitment': 'f'*64})

    def test_other_owner_and_other_grant_cannot_ingest(self):
        self.start()
        with self.db() as db:
            issued, _ = self.issue(db, owner=2, scope=self.scopes)
            other = auth.authenticate(db, issued['access_token'], ENROLLMENT_SCOPE, '1.0.15', '1', now=self.now)
        with self.db() as db, self.assertRaises(TrackerError):
            core.get(db, other, self.journey, now=self.now)
        with self.db() as db:
            issued, _ = self.issue(db, owner=1, scope=self.scopes)
            other = auth.authenticate(db, issued['access_token'], ENROLLMENT_SCOPE, '1.0.15', '1', now=self.now)
        with self.db() as db, self.assertRaises(TrackerError):
            core.control(db, other, self.journey, {'expected_revision': self.revision,
                'operation_id': str(uuid4()), 'action': 'pause', 'generation': None}, now=self.now)

    def test_revoke_before_ingest_denies_without_applying(self):
        self.start()
        with self.db() as db:
            db.execute(update(a.grants).where(a.grants.c.id == self.principal.grant).values(revoked_at=self.now))
        with self.assertRaises(TrackerError):
            self.observe('player_died')

    def test_registration_disabled_does_not_elevate_or_mutate(self):
        self.start()
        with self.db() as db:
            db.execute(update(s.policy).values(enabled=False))
        with self.assertRaises(TrackerError):
            self.observe('player_died')

    def test_no_legacy_or_competitive_records_touched(self):
        with self.db() as db:
            original = list(db.execute(select(self.users)).mappings())
        self.start()
        self.observe('player_died')
        self.snapshot(self.rows())
        with self.db() as db:
            self.assertEqual(list(db.execute(select(self.users)).mappings()), original)

    def test_incomplete_chunks_cannot_publish(self):
        self.start()
        identity = core.opaque()
        self.mutate(core.watchlist, {'action': 'begin', 'snapshot_id': identity, 'generation': self.generation,
            'observed_at': self.now, 'complete': True})
        with self.assertRaises(TrackerError):
            self.mutate(core.watchlist, {'action': 'commit', 'snapshot_id': identity, 'expected_chunks': 1, 'expected_rows': 1})
        self.assertIsNone(self.call(core.get, self.journey)['active_watchlist'])

    def test_closed_wire_request_and_response_schemas(self):
        self.start()
        self.snapshot(self.rows())
        self.mutate(core.select_goals, {'achievement_ids': [1]})
        doc = wire.document()
        for name, value in (('Journey', self.call(core.get, self.journey)),
                            ('Goals', self.call(core.goals, self.journey)),
                            ('WatchPage', self.call(core.watch_page, self.journey))):
            Draft202012Validator({**doc, '$ref': '#/components/schemas/'+name}).validate(value)
        bad = {'expected_revision': 1, 'operation_id': str(uuid4()), 'achievement_ids': [1,2,3,4]}
        self.assertFalse(Draft202012Validator({**doc, '$ref': '#/components/schemas/SelectGoalsRequest'}).is_valid(bad))

    def native(self, function, method='get', data=None, **kwargs):
        factory = RequestFactory()
        request = getattr(factory, method)('/api/v1/alfador-tracker/ffxiv/test/',
            data=json.dumps(data) if data is not None else '', content_type='application/json',
            HTTP_AUTHORIZATION='Bearer '+self.issued['access_token'], HTTP_X_APP_VERSION='1.0.15',
            HTTP_X_QUESTLOG_PROTOCOL='1')
        with patch('app.alfador_tracker.views.session', self.db):
            return function(request, **kwargs)

    def test_real_native_auth_read_and_immediate_control_response(self):
        self.linked()
        data = {'operation_id': str(uuid4()), 'expected_revision': 1, 'action': 'start', 'generation': self.generation}
        response = self.native(views.control, 'post', data, journey_id=self.journey)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)['state']['status'], 'tracking')
        self.assertEqual(response['Cache-Control'], 'no-store')

    def test_native_cookie_and_wrong_token_refused(self):
        self.linked()
        factory = RequestFactory()
        request = factory.get('/ffxiv/', HTTP_AUTHORIZATION='Bearer '+self.issued['access_token'],
            HTTP_X_APP_VERSION='1.0.15', HTTP_X_QUESTLOG_PROTOCOL='1', HTTP_COOKIE='session=synthetic')
        with patch('app.alfador_tracker.views.session', self.db):
            response = views.detail(request, journey_id=self.journey)
        self.assertEqual(response.status_code, 400)
        request = factory.get('/ffxiv/', HTTP_AUTHORIZATION='Bearer synthetic-corvus-not-tracker')
        with patch('app.alfador_tracker.views.session', self.db):
            response = views.detail(request, journey_id=self.journey)
        self.assertEqual(response.status_code, 401)

    def test_browser_post_requires_csrf(self):
        with override_settings(ROOT_URLCONF='questlog_ffxiv_journeys.urls',
                               CSRF_FAILURE_VIEW='questlog_ffxiv_journeys.tests.csrf_failure'):
            response = Client(enforce_csrf_checks=True).post('/ffxiv/journeys/', {'action': 'unlink'}, secure=True)
        self.assertEqual(response.status_code, 403)

    def test_browser_html_escapes_client_reported_names(self):
        request = self.call(core.begin_link, {**self.claim, 'name': '<script>bad()</script>'})
        web = RequestFactory().get('/alfador-tracker/ffxiv/links/'+request['id']+'/')
        engine = Engine(loaders=[('django.template.loaders.locmem.Loader', {
            'questlog_web/base_web.html': '{% block web_content %}{% endblock %}'})])
        with patch.object(views, 'session', self.db), patch.object(views, 'get_web_user', return_value=SimpleNamespace(id=1)), \
                patch.object(views, 'engines', {'django': SimpleNamespace(engine=engine)}):
            response = views.browser(web, link_id=request['id'])
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(b'<script>bad()</script>', response.content)
        self.assertIn(b'&lt;script&gt;bad()', response.content)

    def test_snapshot_generation_change_never_publishes_old_chunks(self):
        self.start()
        identity = core.opaque()
        self.mutate(core.watchlist, {'action': 'begin', 'snapshot_id': identity, 'generation': self.generation,
            'observed_at': self.now, 'complete': True})
        self.mutate(core.control, {'action': 'pause', 'generation': None})
        self.generation = 'e'*32
        self.mutate(core.control, {'action': 'resume', 'generation': self.generation})
        self.sequence = 0
        self.observe('context', context={'job_id': 35, 'level': 92, 'synced_level': None,
            'territory_id': 1, 'world_id': 1, 'duty_id': None}, life='alive')
        with self.assertRaises(TrackerError):
            self.mutate(core.watchlist, {'action': 'commit', 'snapshot_id': identity, 'expected_chunks': 0, 'expected_rows': 0})

    def test_fresh_source_cleared_for_new_reader_when_bound_grant_revoked(self):
        self.start()
        with self.db() as db:
            issued, _ = self.issue(db, scope=' '.join(SCOPES))
            reader = auth.authenticate(db, issued['access_token'], SCOPES[2], '1.0.15', '1', now=self.now)
            db.execute(update(a.grants).where(a.grants.c.id == self.principal.grant).values(revoked_at=self.now))
        with self.db() as db:
            result = core.get(db, reader, self.journey, now=self.now+1)
        self.assertFalse(result['state']['fresh'])
        self.assertIsNone(result['state']['context'])
        self.assertEqual(result['state']['played_seconds'], 0)

    def test_pagination_revision_fence_prevents_mixed_snapshots(self):
        self.start()
        self.snapshot(self.rows(65))
        old_revision = self.revision
        self.snapshot([])
        with self.db() as db, self.assertRaises(TrackerError):
            core.watch_page(db, self.principal, self.journey, offset=50, limit=50,
                expected_revision=old_revision, now=self.now)

    def test_watchlist_snapshot_paging_survives_heartbeats_and_rejects_replacement(self):
        self.start()
        snapshot = self.snapshot(self.rows(130))
        self.observe('heartbeat')
        with self.db() as db:
            page = core.watch_page(db, self.principal, self.journey, offset=100, limit=50,
                                   expected_snapshot_id=snapshot, now=self.now)
        self.assertEqual((page['snapshot_id'], len(page['results'])), (snapshot, 30))
        self.snapshot([])
        with self.db() as db, self.assertRaises(TrackerError) as failure:
            core.watch_page(db, self.principal, self.journey, expected_snapshot_id=snapshot, now=self.now)
        self.assertEqual(failure.exception.code, 'watchlist_snapshot_changed')

    def test_snapshot_pins_survive_heartbeats_and_reject_a_concurrent_edit(self):
        self.start()
        snapshot = self.snapshot(self.rows(4))
        request = {'expected_snapshot_id': snapshot, 'expected_achievement_ids': [],
                   'operation_id': str(uuid4()), 'achievement_ids': [1, 2, 3]}
        self.observe('heartbeat')
        result = self.call(core.select_goals, self.journey, request)
        self.assertEqual(result['selected_achievements'], [1, 2, 3])
        self.assertEqual(self.call(core.select_goals, self.journey, request)['revision'], result['revision'])
        with self.assertRaises(TrackerError) as failure:
            self.call(core.select_goals, self.journey, {**request, 'operation_id': str(uuid4()),
                                                       'achievement_ids': [4]})
        self.assertEqual(failure.exception.code, 'goal_selection_changed')

    def test_resume_never_reuses_retired_generation(self):
        self.start()
        self.mutate(core.control, {'action': 'pause', 'generation': None})
        with self.assertRaises(TrackerError):
            self.mutate(core.control, {'action': 'resume', 'generation': self.generation})

    def test_owner_goal_picker_never_silently_replaces_fourth(self):
        self.start()
        self.snapshot(self.rows(4))
        for item in (1, 2, 3):
            with self.db() as db:
                core.browser_selection(db, 1, self.journey, self.revision, item, True, self.now)
            self.revision += 1
        with self.db() as db, self.assertRaises(TrackerError) as caught:
            core.browser_selection(db, 1, self.journey, self.revision, 4, True, self.now)
        self.assertEqual(caught.exception.code, 'choose_a_goal_to_replace')
        self.assertEqual(self.call(core.get, self.journey)['selected_achievements'], [1,2,3])

    def test_completed_duty_clock_does_not_keep_advancing(self):
        self.start()
        self.observe('duty_started', duty_id=10)
        self.observe('duty_completed', duty_id=10, now=self.now+3)
        result = self.call(core.get, self.journey, now=self.now+5)
        self.assertEqual(result['state']['duty']['played_seconds'], 3)
        self.assertEqual(result['state']['played_seconds'], 5)

    def test_end_session_keeps_long_term_journey_and_goals_reusable(self):
        self.start()
        self.snapshot(self.rows(current=12))
        self.mutate(core.select_goals, {'achievement_ids': [1]})
        result = self.mutate(core.control, {'action': 'end_session', 'generation': None})
        self.assertEqual(result['state']['status'], 'paused')
        self.generation = 'd'*32
        result = self.mutate(core.control, {'action': 'start', 'generation': self.generation})
        self.assertEqual(result['selected_achievements'], [1])
        self.assertEqual(result['state']['session_deaths'], 0)

    def test_read_grant_cannot_start_enrollment_or_ingest(self):
        self.start()
        with self.db() as db:
            issued, _ = self.issue(db, scope=' '.join(SCOPES))
            reader = auth.authenticate(db, issued['access_token'], SCOPES[2], '1.0.15', '1', now=self.now)
        with self.db() as db, self.assertRaises(TrackerError):
            core.begin_link(db, reader, self.claim, now=self.now)

    def test_lost_response_has_read_only_operation_reconciliation(self):
        self.start()
        data = {'expected_revision': self.revision, 'operation_id': str(uuid4()), 'event': {
            'kind': 'player_died', 'generation': self.generation, 'sequence': 2, 'observed_at': self.now}}
        result = self.call(core.event, self.journey, data)
        receipt = self.call(core.operation, self.journey, data['operation_id'], now=self.now+100)
        self.assertEqual(receipt['applied_revision'], result['revision'])
        self.assertTrue(receipt['accepted'])
