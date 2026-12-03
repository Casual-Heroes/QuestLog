"""Disposable setup lifecycle checks using the real Tracker and Journey services."""
import json
from unittest.mock import patch
from uuid import uuid4

from django.test import SimpleTestCase, override_settings
from sqlalchemy import func, select, text, update

from questlog_ffxiv_journeys import schema as ffxiv_schema, service as ffxiv
from questlog_ffxiv_journeys import collections_pilot, tests as ffxiv_fixtures
from . import enrollment_schema, gameplay, gameplay_schema, schema
from . import tracking_setup as setup, tracking_setup_views as views
from .protocol import ENROLLMENT_SCOPE, SCOPES, TrackerError
from . import test_gameplay as souls_fixtures


class SetupFixture:
    def invoke(self, fn, *args, now=None):
        with self.db() as db:
            return fn(db, self.principal, *args, now=self.now if now is None else now)

    def request(self, game, journey, evidence):
        reference = self.invoke(setup.issue_proof, {
            'schema': setup.tag('proof-request'), 'game': game, 'journey_id': journey, 'evidence': evidence,
        })['proof_reference']
        return {'schema': setup.tag('request'), 'game': game, 'journey_id': journey,
                'operation_id': str(uuid4()), 'proof_reference': reference}

    def review_setup(self, receipt, decision='approve', owner=None):
        with self.db() as db:
            return setup.review(db, owner or self.principal.owner,
                                receipt['review_path'].split('/')[-2], decision, now=self.now)

    def narrow(self):
        # Keep the original grant and binding. Remove global gameplay rights.
        baseline = SCOPES[2] + ' ' + ENROLLMENT_SCOPE
        with self.db() as db:
            db.execute(update(schema.grants).where(schema.grants.c.id == self.principal.grant).values(scopes=baseline))
        from dataclasses import replace
        self.principal = replace(self.principal, scopes=frozenset(baseline.split()))


class FfxivSetupTests(SetupFixture, SimpleTestCase):
    for name in ('db', 'authorization', 'issue', 'call', 'start', 'linked', 'mutate', 'observe', 'quest_sample'):
        locals()[name] = getattr(ffxiv_fixtures.JourneyTests, name)

    def setUp(self):
        ffxiv_fixtures.JourneyTests.setUp(self)
        self.evidence = {key: value for key, value in self.claim.items() if key != 'journey_id'}
        setup.metadata.create_all(self.engine)

    def replacement_grant(self, *, same_installation=True, scope=None, owner=1):
        with self.db() as db:
            installation = db.execute(select(schema.grants.c.installation_id).where(
                schema.grants.c.id == self.principal.grant)).scalar_one()
            self.now += 1
            issued, _ = self.issue(db, owner=owner, installation=installation if same_installation else None,
                                   scope=scope or self.scopes)
            return setup.service.authenticate(db, issued['access_token'], ENROLLMENT_SCOPE,
                                              '1.0.15', '1', now=self.now)

    def test_handover_preserves_journey_and_requires_owner_approval(self):
        self.start()
        self.mutate(ffxiv.control, {'action': 'pause', 'generation': None}, now=self.now + 1)
        old_principal = self.principal
        with self.db() as db:
            saved = dict(ffxiv.owned(db, old_principal.owner, self.journey))
            history_count = db.execute(select(func.count()).select_from(ffxiv_schema.receipts)).scalar_one()
        self.principal = self.replacement_grant()
        request = self.request('ffxiv', self.journey, self.evidence)
        pending = self.invoke(setup.begin, request)
        self.assertEqual(pending['state'], 'pending_review')
        self.assertEqual(self.invoke(setup.begin, request), pending)
        self.assertTrue(self.review_setup(pending, decision=None)['handover'])
        with self.assertRaises(TrackerError) as foreign:
            self.review_setup(pending, owner=2)
        self.assertEqual(foreign.exception.status, 404)
        with self.assertRaises(TrackerError) as unapproved:
            self.invoke(setup.ffxiv_binding, request['operation_id'])
        self.assertEqual(unapproved.exception.code, 'tracking_binding_not_ready')
        with self.db() as db:
            self.assertEqual(dict(ffxiv.owned(db, old_principal.owner, self.journey)), saved)
        self.assertEqual(self.review_setup(pending)['state'], 'active')
        with self.assertRaises(TrackerError):
            self.review_setup(pending)
        active = self.invoke(setup.status, request['operation_id'])
        self.assertEqual(active, self.invoke(setup.begin, request))
        self.assertEqual(active['journey_id'], self.journey)
        binding = self.invoke(setup.ffxiv_binding, request['operation_id'])
        self.assertEqual(binding['device_grant_id'], self.principal.grant)
        self.assertEqual(binding['character_commitment'], saved['character_commitment'])
        with self.db() as db:
            self.assertEqual(dict(ffxiv.owned(db, old_principal.owner, self.journey)),
                             {**saved, 'grant_id': self.principal.grant, 'revision': saved['revision'] + 1})
            self.assertEqual(db.execute(select(func.count()).select_from(ffxiv_schema.journeys)).scalar_one(), 1)
            self.assertEqual(db.execute(select(func.count()).select_from(ffxiv_schema.receipts)).scalar_one(),
                             history_count)
            self.assertIsNone(db.execute(select(schema.grants.c.revoked_at).where(
                schema.grants.c.id == old_principal.grant)).scalar_one())
            with self.assertRaises(TrackerError) as old_write:
                ffxiv.control(db, old_principal, self.journey, {
                    'expected_revision': saved['revision'] + 1, 'operation_id': str(uuid4()),
                    'action': 'resume', 'generation': 'c' * 32,
                }, now=self.now)
            self.assertEqual(old_write.exception.code, 'ffxiv_browser_link_required')
        self.revision = saved['revision'] + 1
        self.mutate(ffxiv.control, {'action': 'resume', 'generation': 'd' * 32}, now=self.now + 1)

    def test_handover_rejects_wrong_scope_installation_and_character(self):
        self.linked()
        original = self.principal
        for options, evidence, expected in (
            ({'same_installation': False}, self.evidence, 'tracking_recovery_required'),
            ({'scope': SCOPES[2] + ' ' + ENROLLMENT_SCOPE}, self.evidence, 'insufficient_scope'),
            ({}, {**self.evidence, 'character_commitment': 'c' * 64}, 'not_found'),
            ({'owner': 2}, self.evidence, 'not_found'),
        ):
            with self.subTest(expected=expected):
                self.principal = original
                self.principal = self.replacement_grant(**options)
                with self.assertRaises(TrackerError) as denied:
                    self.request('ffxiv', self.journey, evidence)
                self.assertEqual(denied.exception.code, expected)

    def test_handover_survives_observations_before_cancel_and_approve(self):
        self.start()
        original = self.principal
        replacement = self.replacement_grant()
        context = {'job_id': 35, 'level': 92, 'synced_level': 90, 'territory_id': 1,
                   'world_id': 1, 'duty_id': 10}
        for decision, expected in (('deny', 'denied'), ('approve', 'active')):
            with self.subTest(decision=decision):
                self.principal = replacement
                request = self.request('ffxiv', self.journey, self.evidence)
                pending = self.invoke(setup.begin, request)
                self.principal = original
                self.now += 1
                self.observe('context', context=context, life='alive')
                if decision == 'approve':
                    journal = self.call(ffxiv.observe_quest_journal, self.journey, self.quest_sample())
                    self.revision = journal['revision']
                self.principal = replacement
                self.assertEqual(self.invoke(setup.status, request['operation_id'])['state'],
                                 'pending_review')
                self.assertEqual(self.review_setup(pending, decision)['state'], expected)
        binding = self.invoke(setup.ffxiv_binding, request['operation_id'])
        self.assertEqual(binding['journey_id'], self.journey)
        self.assertEqual(binding['device_grant_id'], replacement.grant)

    def test_handover_accepts_an_existing_legacy_proof_at_the_same_revision(self):
        self.linked()
        self.principal = self.replacement_grant()
        request = self.request('ffxiv', self.journey, self.evidence)
        with self.db() as db:
            row = ffxiv.owned(db, self.principal.owner, self.journey)
            old_key = setup.purpose_hash('tracker-ffxiv-handover', ffxiv.encode([
                row['id'], row['source_id'], row['character_commitment'], row['grant_id'],
                row['revision'], self.principal.grant,
            ]))
            db.execute(update(setup.proofs).where(
                setup.proofs.c.id == request['proof_reference']).values(
                    claim=ffxiv.encode({**self.evidence, 'previous_binding': old_key})))
        pending = self.invoke(setup.begin, request)
        self.assertEqual(self.review_setup(pending)['state'], 'active')

    def test_handover_rejects_expired_review_and_changed_binding(self):
        self.linked()
        intermediate = self.replacement_grant()
        self.principal = self.replacement_grant()
        request = self.request('ffxiv', self.journey, self.evidence)
        pending = self.invoke(setup.begin, request)
        review_id = pending['review_path'].split('/')[-2]
        with self.db() as db, self.assertRaises(TrackerError) as expired:
            setup.review(db, self.principal.owner, review_id, 'approve', now=self.now + setup.TTL)
        self.assertEqual(expired.exception.code, 'tracking_proof_expired')
        with self.db() as db:
            db.execute(update(ffxiv_schema.journeys).where(ffxiv_schema.journeys.c.id == self.journey)
                       .values(grant_id=intermediate.grant, revision=ffxiv_schema.journeys.c.revision + 1))
        with self.assertRaises(TrackerError) as stale:
            self.review_setup(pending)
        self.assertEqual(stale.exception.code, 'tracking_binding_changed')

    def test_new_setup_commits_once_and_scoped_journal_and_duty_work_without_ai(self):
        self.narrow()
        data = self.request('ffxiv', None, self.evidence)
        pending = self.invoke(setup.begin, data)
        self.assertEqual(pending['state'], 'pending_review')
        self.assertEqual(self.invoke(setup.begin, data), pending)
        with self.assertRaises(TrackerError) as foreign:
            self.review_setup(pending, owner=2)
        self.assertEqual(foreign.exception.status, 404)
        self.review_setup(pending)
        active = self.invoke(setup.status, data['operation_id'])
        self.assertEqual(active, self.invoke(setup.begin, data))
        with self.assertRaises(TrackerError):
            self.review_setup(pending)
        self.journey, self.revision, self.sequence = active['journey_id'], 1, 0
        self.mutate(ffxiv.control, {'action': 'resume', 'generation': self.generation})
        self.observe('context', context={'job_id': 35, 'level': 92, 'synced_level': 90,
            'territory_id': 1, 'world_id': 1, 'duty_id': 10}, life='alive')
        self.observe('duty_started', duty_id=10)
        journal = self.call(ffxiv.observe_quest_journal, self.journey, self.quest_sample())
        self.assertEqual(journal['status'], 'partial')
        with self.db() as db:
            self.assertEqual(db.execute(select(func.count()).select_from(ffxiv_schema.journeys)).scalar_one(), 1)
            self.assertNotIn('tracker:progress', db.execute(select(schema.grants.c.scopes).where(
                schema.grants.c.id == self.principal.grant)).scalar_one().split())

    def test_existing_pause_and_session_are_preserved_through_approval_and_reconnect(self):
        self.start()
        self.mutate(ffxiv.control, {'action': 'pause', 'generation': None}, now=self.now + 1)
        with self.db() as db:
            previous = dict(ffxiv.owned(db, self.principal.owner, self.journey))
        first = self.request('ffxiv', self.journey, self.evidence)
        self.assertEqual(self.invoke(setup.begin, first)['state'], 'active')
        # Enabling the distinct reviewed collection capability is a new disclosure.
        collections_pilot.metadata.create_all(self.engine)
        with self.db() as db:
            db.execute(collections_pilot.pilot.insert().values(
                owner_id=self.principal.owner, journey_id=self.journey, game_build='a'*64, producer='b'*64))
        self.assertEqual(self.invoke(setup.status, first['operation_id'])['categories']['collections'], 'unavailable')
        first = self.request('ffxiv', self.journey, self.evidence)
        pending = self.invoke(setup.begin, first)
        with self.assertRaises(TrackerError) as duplicate:
            self.invoke(setup.begin, self.request('ffxiv', self.journey, self.evidence))
        self.assertEqual(duplicate.exception.code, 'tracking_review_already_pending')
        self.review_setup(pending)
        second = self.request('ffxiv', self.journey, self.evidence)
        self.assertEqual(self.invoke(setup.begin, second)['state'], 'active')
        with self.db() as db:
            self.assertEqual(dict(ffxiv.owned(db, self.principal.owner, self.journey)), previous)
            db.execute(update(schema.grants).where(schema.grants.c.id == self.principal.grant)
                       .values(revoked_at=self.now))
        with self.assertRaises(TrackerError) as revoked:
            self.invoke(setup.status, second['operation_id'])
        self.assertEqual(revoked.exception.status, 401)

    def test_mismatched_and_expired_proof_fail_without_linking(self):
        self.linked()
        with self.assertRaises(TrackerError) as wrong:
            self.request('ffxiv', self.journey, {**self.evidence, 'character_commitment': 'e'*64})
        self.assertEqual(wrong.exception.status, 404)
        pending = self.request('ffxiv', self.journey, self.evidence)
        with self.assertRaises(TrackerError) as expired:
            self.invoke(setup.begin, pending, now=self.now + setup.TTL)
        self.assertEqual(expired.exception.code, 'tracking_proof_expired')

    def test_approved_ffxiv_binding_replays_with_the_original_proof_and_grant(self):
        self.narrow()
        data = self.request('ffxiv', None, self.evidence)
        pending = self.invoke(setup.begin, data)
        with self.assertRaises(TrackerError) as unapproved:
            self.invoke(setup.ffxiv_binding, data['operation_id'])
        self.assertEqual(unapproved.exception.code, 'tracking_binding_not_ready')
        self.review_setup(pending)
        status = self.invoke(setup.status, data['operation_id'])
        receipt = self.invoke(setup.ffxiv_binding, data['operation_id'], now=self.now + setup.TTL + 1)
        self.assertEqual(receipt['journey_id'], status['journey_id'])
        self.assertEqual(receipt['device_grant_id'], self.principal.grant)
        self.assertEqual(receipt['character_commitment'], self.evidence['character_commitment'])
        self.assertEqual(self.invoke(setup.ffxiv_binding, data['operation_id']), receipt)
        request = self.factory.get(setup.ROOT + data['operation_id'] + '/ffxiv-binding/',
            HTTP_X_APP_VERSION='1.0.15', HTTP_X_QUESTLOG_PROTOCOL='1',
            HTTP_AUTHORIZATION='Bearer '+self.issued['access_token'])
        with patch('app.alfador_tracker.views.session', self.db):
            response = views.ffxiv_binding(request, data['operation_id'])
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content), receipt)
        self.assertEqual(response['Cache-Control'], 'no-store')
        with self.db() as db:
            self.assertEqual(db.execute(select(ffxiv_schema.links.c.id)).scalar_one(), receipt['link_id'])
            self.assertEqual(db.execute(select(setup.operations.c.enrollment_id)).scalar_one(), receipt['link_id'])
            previous = dict(ffxiv.owned(db, self.principal.owner, status['journey_id']))
            self.assertEqual(previous['revision'], 1)
            fresh, _ = self.issue(db, scope=SCOPES[2]+' '+ENROLLMENT_SCOPE)
            foreign = setup.service.authenticate(db, fresh['access_token'], ENROLLMENT_SCOPE,
                '1.0.15', '1', now=self.now)
        with self.db() as db, self.assertRaises(TrackerError) as wrong_grant:
            setup.ffxiv_binding(db, foreign, data['operation_id'], now=self.now)
        self.assertEqual(wrong_grant.exception.status, 404)
        self.journey, self.revision, self.sequence = status['journey_id'], 1, 0
        self.mutate(ffxiv.control, {'action':'resume','generation':self.generation})
        self.observe('context', context={'job_id':35,'level':92,'synced_level':90,
            'territory_id':1,'world_id':1,'duty_id':10}, life='alive')
        self.observe('duty_started', duty_id=10)
        self.assertEqual(self.call(ffxiv.observe_quest_journal, self.journey, self.quest_sample())['status'], 'partial')
        with self.db() as db:
            db.execute(update(schema.grants).where(schema.grants.c.id==self.principal.grant).values(revoked_at=self.now))
        with self.assertRaises(TrackerError) as revoked:
            self.invoke(setup.ffxiv_binding, data['operation_id'])
        self.assertEqual(revoked.exception.status, 401)

    def test_existing_link_readback_requires_unambiguous_approval(self):
        self.linked()
        data=self.request('ffxiv', self.journey, self.evidence)
        self.assertEqual(self.invoke(setup.begin, data)['state'], 'active')
        original=self.invoke(setup.ffxiv_binding, data['operation_id'])
        with self.db() as db:
            row=dict(db.execute(select(ffxiv_schema.links)).mappings().one())
            db.execute(ffxiv_schema.links.insert().values(**{**row,'id':ffxiv.opaque(),
                'created_at':self.now+1}))
        with self.assertRaises(TrackerError) as ambiguous:
            self.invoke(setup.ffxiv_binding, data['operation_id'])
        self.assertEqual(ambiguous.exception.code, 'tracking_binding_unavailable')
        with self.db() as db:
            db.execute(ffxiv_schema.links.delete().where(ffxiv_schema.links.c.id!=original['link_id']))
            row=ffxiv.owned(db,self.principal.owner,self.journey)
            ffxiv.unlink(db,self.principal.owner,self.journey,row['revision'],now=self.now+1)
        with self.assertRaises(TrackerError):
            self.invoke(setup.ffxiv_binding, data['operation_id'])

    def test_fresh_proof_reconnects_after_feed_loss_but_cannot_resume_pause(self):
        self.start()
        data = self.request('ffxiv', self.journey, self.evidence)
        self.assertEqual(self.invoke(setup.begin, data)['state'], 'active')
        self.observe('unavailable', now=self.now + 2)
        proof = self.request('ffxiv', self.journey, self.evidence)
        reconnect = {'schema': setup.tag('reconnect-request'), 'operation_id': str(uuid4()),
                     'proof_reference': proof['proof_reference'], 'generation': 'c'*32}
        resumed = self.invoke(setup.reconnect, data['operation_id'], reconnect, now=self.now+4)
        self.assertEqual(resumed['state']['generation'], 'c'*32)
        self.assertNotIn('tracking_auto_wait', resumed['state'])
        self.assertEqual(resumed['state']['session_seconds'], 2)
        self.revision = resumed['revision']
        self.mutate(ffxiv.control, {'action': 'pause', 'generation': None}, now=self.now+5)
        with self.assertRaises(TrackerError) as paused:
            self.invoke(setup.reconnect, data['operation_id'], reconnect, now=self.now+6)
        self.assertEqual(paused.exception.code, 'explicit_resume_required')

    def test_private_collection_remains_exact_and_needs_disclosure_for_scoped_grant(self):
        self.start()
        self.narrow()
        initial = self.request('ffxiv', self.journey, self.evidence)
        self.review_setup(self.invoke(setup.begin, initial))
        collections_pilot.metadata.create_all(self.engine)
        with self.db() as db:
            db.execute(collections_pilot.pilot.insert().values(
                owner_id=self.principal.owner, journey_id=self.journey, game_build='a'*64, producer='b'*64))
        frame = dict(schema='questlog.ffxiv-collection-observation.v1', operation_id=str(uuid4()),
            category='relic_possession', expected_collection_revision=0,
            character_commitment=self.claim['character_commitment'], generation=self.generation,
            sequence=1, observed_at=self.now, game_build='a'*64, producer='b'*64,
            status='positive', record_id=24759, possession='equipped')
        with self.assertRaises(TrackerError):
            self.invoke(collections_pilot.tracker_write, self.journey, 'relic_possession', frame)
        self.review_setup(self.invoke(setup.begin, self.request('ffxiv', self.journey, self.evidence)))
        with self.assertRaises(TrackerError):
            self.invoke(collections_pilot.tracker_write, self.journey, 'relic_possession', {**frame, 'producer':'d'*64})
        self.invoke(collections_pilot.tracker_write, self.journey, 'relic_possession', frame)
        observed = self.invoke(collections_pilot.tracker_read, self.journey, 'relic_possession', 24759)
        self.assertEqual(observed['state'], 'equipped')

    @override_settings(CSRF_FAILURE_VIEW='questlog_ffxiv_journeys.tests.csrf_failure')
    def test_browser_review_requires_csrf_and_approves_only_exact_owner(self):
        self.assert_browser_review(self.request('ffxiv', None, self.evidence), handover=False)

    @override_settings(CSRF_FAILURE_VIEW='questlog_ffxiv_journeys.tests.csrf_failure')
    def test_handover_browser_review_requires_csrf(self):
        self.linked()
        self.principal = self.replacement_grant()
        self.assert_browser_review(self.request('ffxiv', self.journey, self.evidence), handover=True)

    def assert_browser_review(self, data, *, handover):
        from types import SimpleNamespace
        from urllib.parse import urlencode
        from django.http import HttpResponse
        from django.middleware.csrf import get_token

        pending = self.invoke(setup.begin, data)
        path = pending['review_path']
        review = path.split('/')[-2]
        request = self.factory.get(path)
        token = get_token(request)
        with patch.object(views, 'session', self.db), \
                patch.object(views, 'get_web_user', return_value=SimpleNamespace(id=self.principal.owner)), \
                patch.object(views, 'render', return_value=HttpResponse()) as render:
            denied = self.factory.post(path, {'decision':'approve'})
            self.assertEqual(views.review(denied, review).status_code, 403)
            page = views.review(request, review)
            self.assertEqual(page['Referrer-Policy'], 'same-origin')
            self.assertEqual(render.call_args.args[2]['handover'], handover)
            approved = self.factory.post(path, urlencode({'decision':'approve','csrfmiddlewaretoken':token}),
                                         content_type='application/x-www-form-urlencoded')
            approved.COOKIES['csrftoken'] = request.META['CSRF_COOKIE']
            self.assertEqual(views.review(approved, review).status_code, 200)
        self.assertEqual(self.invoke(setup.status, data['operation_id'])['state'], 'active')

    def test_native_route_requires_tracker_token(self):
        request = self.factory.post(setup.ROOT, data='{}', content_type='application/json',
                                    HTTP_X_APP_VERSION='1.0.15', HTTP_X_QUESTLOG_PROTOCOL='1')
        with patch('app.alfador_tracker.views.session', self.db):
            self.assertEqual(views.begin(request).status_code, 401)


class SoulsSetupTests(SetupFixture, SimpleTestCase):
    for name in ('db', 'authorization', 'issue', 'principal_for', 'begin', 'approve', 'approved_data',
                 'consume', 'read', 'context', 'action', 'pulse', 'event', 'ingest'):
        locals()[name] = getattr(souls_fixtures.GameplayTests, name)

    def setUp(self):
        souls_fixtures.GameplayTests.setUp(self)
        setup.metadata.create_all(self.engine)
        self.evidence = {key: value for key, value in self.data.items() if key not in ('game','journey_id')}

    def test_existing_err_keeps_binding_and_counters(self):
        self.action('start')
        self.pulse()
        self.action('pause', now=self.ms + 1000)
        before = self.read(self.ms + 1000)
        data = self.request('err', self.public, self.evidence)
        active = self.invoke(setup.begin, data)
        self.assertEqual(active['state'], 'active')
        self.assertEqual(self.invoke(setup.status, data['operation_id']), active)
        self.assertEqual(self.read(self.ms + 1000), before)
        with self.db() as db:
            self.assertEqual(db.execute(select(enrollment_schema.bindings.c.id)).scalar_one(), self.binding['id'])

    def test_one_game_review_grants_only_its_bound_gameplay(self):
        self.narrow()
        data = self.request('err', self.public, self.evidence)
        pending = self.invoke(setup.begin, data)
        with self.assertRaises(TrackerError) as denied:
            self.action('start')
        self.assertEqual(denied.exception.status, 403)
        self.review_setup(pending)
        self.assertEqual(self.invoke(setup.status, data['operation_id'])['state'], 'active')
        self.action('start')
        self.pulse()
        with self.assertRaises(TrackerError):
            self.request('elden_ring', self.public, {**self.evidence, 'release': {**self.release, 'game': 'elden_ring'}})
        with self.db() as db:
            self.assertNotIn('tracker:deaths', db.execute(select(schema.grants.c.scopes).where(
                schema.grants.c.id == self.principal.grant)).scalar_one().split())

    def test_new_owned_saved_build_creates_one_private_reforged_journey(self):
        with self.db() as db:
            for field in ('spoiler_mode', 'session_type', 'is_public'):
                db.execute(text('ALTER TABLE sl_collection_sessions ADD COLUMN '+field+' TEXT'))
            saved = setup.reads.resource_id(db, self.principal.owner, 'build', 'err', 1)
        data = self.request('err', None, {**self.evidence, 'build_id':saved, 'save_identity':'e'*64})
        pending = self.invoke(setup.begin, data)
        self.review_setup(pending)
        confirmation = {'schema':setup.tag('complete-request'),
                        'existing_lock_commitment':self.evidence['existing_lock_commitment'],
                        'preserved_existing_locks':True}
        with patch('app.questlog_web.views_soulslike._merge_linked_err_fortunes', return_value=[]), \
                patch('app.questlog_web.views_soulslike._session_boss_rows', return_value=[]), \
                patch('app.questlog_web.views_soulslike.capture_run_build_snapshot') as snapshot:
            result = self.invoke(setup.complete, data['operation_id'], confirmation)
        self.assertEqual(snapshot.call_args.kwargs['build_id'], 1)
        self.assertEqual(result['state'], 'active')
        self.assertNotEqual(result['journey_id'], self.public)
        self.assertEqual(self.invoke(setup.complete, data['operation_id'], confirmation), result)
        with self.db() as db:
            row = db.execute(text('SELECT game_mode, build_id, is_public FROM sl_collection_sessions '
                                  'WHERE user_id=1 AND id>2')).one()
            self.assertEqual((row[0], str(row[1]), str(row[2])), ('err', '1', '0'))

    def test_existing_base_elden_ring_link_keeps_its_own_save(self):
        with self.db() as db:
            db.execute(text("UPDATE sl_collection_sessions SET game_mode='vanilla' WHERE id=1"))
            base = setup.reads.resource_id(db, self.principal.owner, 'journey', 'elden_ring', 1)
            db.execute(enrollment_schema.bindings.delete())
        self.data = {**self.data, 'game':'elden_ring', 'journey_id':base,
                     'release':{**self.release, 'game':'elden_ring'}}
        enrollment = self.begin()
        self.approve(enrollment)
        binding = self.consume(enrollment)
        proof = {key: value for key, value in self.data.items() if key not in ('game','journey_id')}
        setup_request = self.request('elden_ring', base, proof)
        self.assertEqual(self.invoke(setup.begin, setup_request)['state'], 'active')
        with self.db() as db:
            self.assertEqual(db.execute(select(enrollment_schema.bindings.c.id)).scalar_one(), binding['id'])

    def test_new_err_binding_requires_the_same_native_lock_after_one_review(self):
        with self.db() as db:
            db.execute(enrollment_schema.bindings.delete())
        data = self.request('err', self.public, self.evidence)
        pending = self.invoke(setup.begin, data)
        self.review_setup(pending)
        with self.db() as db:
            self.assertEqual(db.execute(select(func.count()).select_from(enrollment_schema.bindings)).scalar_one(), 0)
        confirmation = {'schema': setup.tag('complete-request'),
                        'existing_lock_commitment': self.evidence['existing_lock_commitment'],
                        'preserved_existing_locks': True}
        with self.assertRaises(TrackerError):
            self.invoke(setup.complete, data['operation_id'], {**confirmation, 'existing_lock_commitment':'f'*64})
        active = self.invoke(setup.complete, data['operation_id'], confirmation)
        self.assertEqual(active['state'], 'active')
        self.assertEqual(active, self.invoke(setup.complete, data['operation_id'], confirmation))
        with self.db() as db:
            bound = db.execute(select(enrollment_schema.bindings)).mappings().one()
            self.assertEqual(json.loads(bound['claim_json'])['existing_lock_commitment'],
                             self.evidence['existing_lock_commitment'])
            self.assertEqual(db.execute(select(func.count()).select_from(gameplay_schema.state)).scalar_one(), 0)
