"""Exercise signed duty events through the real Tracker URL boundary."""
from base64 import urlsafe_b64encode
from hashlib import sha256
import json
import os
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from django.test import Client
from sqlalchemy import select, update

from app.alfador_tracker import schema as auth_schema
from app.alfador_tracker.protocol import PLAY_DEATH_SCOPE
from app.questlog_web import hub_access as hub
from . import death_producer as deaths, duty_producer as producer, service, sharing, test_workspace, workspace


def _b64(raw):
    return urlsafe_b64encode(raw).rstrip(b'=')


class DirectDutyTests(test_workspace.WorkspaceTests):
    def test_signed_duty_events_keep_existing_tracker_streams_independent(self):
        self._exercise(direct_deaths=False)

    def test_signed_personal_deaths_share_the_duty_without_relay(self):
        self._exercise(direct_deaths=True)

    def test_browser_death_consent_preserves_exact_link_and_revokes_retries(self):
        self._exercise(direct_deaths=True, scoped_consent=True)

    def _exercise(self, *, direct_deaths, scoped_consent=False):
        self.create()
        owner = self.principal.owner
        with self.db() as db:
            source = workspace.extension(db, workspace.owned(db, owner, self.token))
            journey = source['id']
            link = service.begin_link(db, self.principal, {**self.claim, 'journey_id': journey}, now=self.now)
            service.review(db, owner, link['id'], 'approve', now=self.now)

        client = Client(enforce_csrf_checks=True)
        native = {'HTTP_AUTHORIZATION': 'Bearer ' + self.issued['access_token'],
                  'HTTP_X_APP_VERSION': '1.0.120', 'HTTP_X_QUESTLOG_PROTOCOL': '1'}
        root = service.ROOT + f'journeys/{journey}/'
        key = ec.generate_private_key(ec.SECP256R1())
        der = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        kid = sha256(der).hexdigest()
        binding = {'owner': owner, 'journey': journey, 'grant': self.principal.grant,
                   'character_commitment': self.claim['character_commitment'],
                   'producer': 'd' * 64, 'game_build': 'e' * 64, 'public_key_spki': _b64(der).decode()}
        self.enterContext(patch.dict(os.environ, {producer.SETTING: json.dumps(binding),
                                                  deaths.SETTING: '1' if direct_deaths else ''}))
        self.enterContext(patch('app.alfador_tracker.views.session', self.db))
        self.enterContext(patch.object(hub, 'load_hub_access_policy', return_value=hub._default_policy()))
        self.enterContext(patch('app.questlog_web.site_icon.active_icon', return_value=None))
        clock = self.enterContext(patch.object(service.time, 'time', return_value=self.now))

        def track(route, expected=200, **fields):
            with self.db() as db:
                revision = service.owned(db, owner, journey)['revision']
            response = client.post(root + route, json.dumps({
                'operation_id': str(uuid4()), 'expected_revision': revision, **fields,
            }), content_type='application/json', secure=True, **native)
            self.assertEqual(response.status_code, expected, response.content)
            return response.json()

        def post(path, body, expected=200, error=None, *, signing_key=key, **overrides):
            profile = deaths if path in (deaths.STATE_PATH, deaths.EVENTS_PATH) else producer
            payload = {'schema': profile.REQUEST_SCHEMA, 'aud': profile.AUDIENCE, 'scope': profile.SCOPE,
                       'method': 'POST', 'path': path, 'iat': clock.return_value, 'exp': clock.return_value + 30,
                       **{k: binding[k] for k in ('character_commitment', 'producer', 'game_build')},
                       'body': body, **overrides}
            data = _b64(json.dumps({'alg': 'ES256', 'kid': kid}).encode()) + b'.' + _b64(json.dumps(payload).encode())
            left, right = utils.decode_dss_signature(signing_key.sign(data, ec.ECDSA(hashes.SHA256())))
            packet = data + b'.' + _b64(left.to_bytes(32, 'big') + right.to_bytes(32, 'big'))
            response = client.post(path, packet, content_type='application/jose', secure=True)
            self.assertEqual(response.status_code, expected, response.content)
            if error:
                self.assertEqual(response.json()['error'], error)
            return response.json()

        def context(sequence, duty_id=10, synced_level=90, life='alive'):
            return track('events/', event={'kind': 'context', 'generation': self.generation,
                         'sequence': sequence, 'observed_at': clock.return_value, 'life': life,
                         'context': {'duty_id': duty_id, 'territory_id': 2, 'level': 92,
                                     'synced_level': synced_level, 'job_id': 35, 'world_id': 1}})

        track('control/', action='start', generation=self.generation)
        context(1, life='dead' if direct_deaths else 'alive')
        anchor = post(producer.STATE_PATH, {})['context_epoch']
        path = producer.EVENTS_PATH
        instance = str(uuid4())

        def event(sequence, kind, **overrides):
            return {'operation_id': str(uuid4()), 'generation': self.generation, 'context_epoch': anchor,
                    'duty_id': 10, 'territory_id': 2, 'instance_id': instance,
                    'sequence': sequence, 'observed_at': clock.return_value, 'kind': kind, **overrides}

        if scoped_consent:
            self._exercise_scoped_consent(post, track, event, client, root, native, journey, binding)
            return
        if direct_deaths:
            self._exercise_direct(post, track, context, event, client, root, native, journey)
            return
        start = event(1, 'duty_started')
        with patch.dict(os.environ, {producer.SETTING: ''}):
            post(path, start, 403, producer.UNAVAILABLE)
        post(path, start, 401, 'invalid_signature', signing_key=ec.generate_private_key(ec.SECP256R1()))
        post(path, start, 403, producer.UNAVAILABLE, scope='ffxiv:watchlist:write')
        post(path, start, 403, producer.UNAVAILABLE, character_commitment='f' * 64)
        post(path, {**start, 'duty_id': 11}, 409, 'duty_context_mismatch')
        post(path, {**start, 'generation': 'f' * 32}, 409, 'duty_context_mismatch')
        post(path, {**start, 'observed_at': self.now - 10}, 409, 'stale_duty_observation')
        legacy = {'kind': 'duty_started', 'duty_id': 10, 'generation': self.generation,
                  'sequence': 2, 'observed_at': self.now}
        self.assertEqual(track('events/', 409, event=legacy)['error'], 'direct_duty_producer_required')

        post(path, start)
        track('events/', event={'kind': 'player_died', 'generation': self.generation,
                                'sequence': 2, 'observed_at': self.now})
        wipe = event(2, 'duty_wiped')
        first = post(path, wipe)
        context(3, synced_level=80)
        self.assertEqual(post(producer.STATE_PATH, {})['context_epoch'], anchor)
        self.assertEqual(post(path, wipe), first)
        post(path, {**wipe, 'sequence': 3}, 409, 'idempotency_conflict')
        post(path, event(3, 'duty_wiped'), 409, 'duty_attempt_already_wiped')

        track('quest-journal/', schema='questlog.ffxiv-journey-quest-observation.v1',
              character_commitment=binding['character_commitment'], generation=self.generation,
              sequence=1, observed_at=self.now, status='partial', normal=[{'work_id': 2, 'step': 1}])
        post(path, event(3, 'duty_recommenced'))
        clear = event(4, 'duty_completed')
        clear_ack = post(path, clear)
        self.assertEqual(post(path, clear), clear_ack)
        with self.db() as db:
            moments = workspace.recent_moments(db, journey)
            from .labels import label
            duty_name = label('ContentFinderCondition', 10)
            self.assertIsNotNone(duty_name)
            titles = [item['title'] for item in moments]
            self.assertEqual(titles.count(f'Duty started · {duty_name}'), 1)
            self.assertEqual(titles.count(f'Duty completed · {duty_name}'), 1)
            self.assertEqual(titles.count(f'Duty wipe reported · {duty_name}'), 1)
            self.assertEqual(titles.count('Personal death'), 1)
            self.assertEqual(len(sharing._public_moments(db, journey, duties_only=True)), 1)
            source = service.owned(db, owner, journey)
            groups = sharing.duty_groups(db, source, self.now)
            self.assertEqual(sum(item['count'] for group in groups.values() for item in group), 1)
        reply = client.get(root, secure=True, **native)
        self.assertEqual(reply.status_code, 200, reply.content)
        value = reply.json()['state']
        self.assertEqual(value['sequence'], 3)
        self.assertEqual((value['duty']['personal_deaths'], value['duty']['reported_wipes'],
                          value['duty']['completed']), (1, 1, True))
        self.assertNotIn('duty_producer', value)
        self.assertNotIn('duty_context', value)
        journal = client.get(root + 'quest-journal/', secure=True, **native)
        self.assertEqual(journal.status_code, 200, journal.content)
        self.assertEqual(journal.json()['normal'][0]['step'], 1)

        context(4, duty_id=None)
        context(5)
        post(path, event(5, 'duty_completed'), 409, 'duty_context_mismatch')
        self.assertEqual(post(path, wipe), first)
        new_anchor = post(producer.STATE_PATH, {})['context_epoch']
        post(path, event(1, 'duty_started', context_epoch=new_anchor, instance_id=str(uuid4())))
        ended = context(6, duty_id=None)['state']['duty']
        self.assertFalse(ended['live'])
        self.assertFalse(ended['completed'])
        track('control/', action='pause', generation=None)
        post(path, event(2, 'duty_wiped', context_epoch=new_anchor), 403, 'tracking_paused')
        with self.db() as db:
            db.execute(update(auth_schema.grants).where(auth_schema.grants.c.id == self.principal.grant)
                       .values(revoked_at=self.now))
        post(path, wipe, 403, producer.UNAVAILABLE)

    def _exercise_direct(self, post, track, context, event, client, root, native, journey):
        path = deaths.EVENTS_PATH

        def death(sequence, kind='player_died', **fields):
            before, after = deaths.EDGES[kind]
            return event(sequence, kind, **{'life_before': before, 'life_after': after, **fields})

        first_death = death(1)
        post(path, first_death, 409, 'active_duty_instance_required')
        post(producer.EVENTS_PATH, event(1, 'duty_started'))
        signed_state = post(deaths.STATE_PATH, {})
        self.assertEqual(signed_state['instance_id'], first_death['instance_id'])
        self.assertIsNone(signed_state['cursor'])
        immediate = client.get(root, secure=True, **native).json()['state']
        self.assertEqual(immediate['duty']['personal_deaths'], 0)
        self.assertEqual(immediate['total_deaths'], 0)

        with patch.dict(os.environ, {deaths.SETTING: ''}):
            post(path, first_death, 403, deaths.UNAVAILABLE)
        post(path, first_death, 403, deaths.UNAVAILABLE, scope=producer.SCOPE)
        post(path, first_death, 403, deaths.UNAVAILABLE, character_commitment='f' * 64)
        post(path, {**first_death, 'territory_id': 3}, 409, 'death_duty_mismatch')
        post(path, {**first_death, 'observed_at': self.now - 10}, 409, 'stale_death_observation')
        legacy = {'kind': 'player_died', 'generation': self.generation,
                  'sequence': 2, 'observed_at': self.now}
        self.assertEqual(track('events/', 409, event=legacy)['error'], 'direct_death_producer_required')

        grant = auth_schema.grants
        without_deaths = ' '.join(scope for scope in self.scopes.split() if scope != PLAY_DEATH_SCOPE)
        with self.db() as db:
            db.execute(update(grant).where(grant.c.id == self.principal.grant).values(scopes=without_deaths))
        self.assertIsNotNone(post(producer.STATE_PATH, {})['cursor'])
        post(deaths.STATE_PATH, {}, 403, deaths.UNAVAILABLE)
        post(path, first_death, 403, deaths.UNAVAILABLE)
        self.assertEqual(client.get(root, secure=True, **native).json()['state']['total_deaths'], 0)
        with self.db() as db:
            db.execute(update(grant).where(grant.c.id == self.principal.grant).values(scopes=self.scopes))

        ack = post(path, first_death)
        self.assertEqual(post(path, first_death), ack)
        post(producer.EVENTS_PATH, event(2, 'duty_wiped'))
        context(2, synced_level=80, life='unknown')
        post(path, death(2), 409, 'death_life_conflict')
        post(path, death(2, 'alive_again'))
        track('quest-journal/', schema='questlog.ffxiv-journey-quest-observation.v1',
              character_commitment=self.claim['character_commitment'], generation=self.generation,
              sequence=1, observed_at=self.now, status='partial', normal=[{'work_id': 2, 'step': 1}])
        track('events/', event={'kind': 'heartbeat', 'generation': self.generation,
                                'sequence': 3, 'observed_at': self.now})
        post(producer.EVENTS_PATH, event(3, 'duty_recommenced'))
        post(path, death(3))
        post(producer.EVENTS_PATH, event(4, 'duty_completed'))
        post(path, death(4, 'alive_again'), 409, 'active_duty_instance_required')
        self.assertEqual(post(path, first_death), ack)

        reply = client.get(root, secure=True, **native)
        self.assertEqual(reply.status_code, 200, reply.content)
        value = reply.json()['state']
        self.assertEqual(value['sequence'], 3)
        self.assertEqual(value['total_deaths'], 2)
        self.assertEqual(value['session_deaths'], 2)
        self.assertEqual((value['duty']['personal_deaths'], value['duty']['reported_wipes'],
                          value['duty']['completed']), (2, 1, True))
        self.assertNotIn('duty_deaths', value)
        self.assertNotIn('duty_started_at', value)
        self.assertEqual(self.current()['duty']['personal_deaths'], 2)
        self.assertEqual(self.current()['deaths'], 2)
        with self.db() as db:
            moments = workspace.recent_moments(db, journey)
            from .labels import label
            duty_name = label('ContentFinderCondition', 10)
            self.assertIsNotNone(duty_name)
            self.assertEqual(sum(item['title'] == f'Personal death · {duty_name}' for item in moments), 2)
        journal = client.get(root + 'quest-journal/', secure=True, **native)
        self.assertEqual(journal.status_code, 200, journal.content)
        self.assertEqual(journal.json()['normal'][0]['step'], 1)

        context(4, duty_id=None, life='unknown')
        context(5, life='dead')
        fresh = post(producer.STATE_PATH, {})['context_epoch']
        replacement = str(uuid4())
        post(producer.EVENTS_PATH, event(1, 'duty_started', context_epoch=fresh, instance_id=replacement))
        post(path, death(4, 'alive_again'), 409, 'death_duty_mismatch')
        track('control/', action='pause', generation=None)
        post(path, death(1, context_epoch=fresh, instance_id=replacement), 403, 'tracking_paused')
        with self.db() as db:
            db.execute(update(auth_schema.grants).where(auth_schema.grants.c.id == self.principal.grant)
                       .values(revoked_at=self.now))
        post(path, first_death, 403, deaths.UNAVAILABLE)

    def _exercise_scoped_consent(self, post, track, event, client, root, native, journey, binding):
        grant = auth_schema.grants
        owner = self.principal.owner
        without_deaths = ' '.join(scope for scope in self.scopes.split() if scope != PLAY_DEATH_SCOPE)
        death = event(1, 'player_died', life_before='alive', life_after='dead')
        with self.db() as db:
            db.execute(update(grant).where(grant.c.id == self.principal.grant).values(scopes=without_deaths))
        post(producer.EVENTS_PATH, event(1, 'duty_started'))
        post(deaths.EVENTS_PATH, death, 403, deaths.UNAVAILABLE)

        browser = Client(enforce_csrf_checks=True)
        url = workspace.ROOT + self.token + '/?tab=settings'

        def setting():
            with patch.object(workspace, 'render', wraps=workspace.render) as render:
                page = browser.get(url, secure=True)
            self.assertContains(page, 'Record personal deaths during verified duties')
            return render.call_args.args[2]['duty_death_consent']

        def change(decision, version, *, csrf=True):
            headers = {'HTTP_X_CSRFTOKEN': browser.cookies['csrftoken'].value,
                       'HTTP_REFERER': 'https://testserver' + url} if csrf else {}
            return browser.post(url, {'action': 'set_duty_death_consent',
                                        'decision': decision, 'consent_revision': version},
                                secure=True, **headers)

        before = setting()
        self.assertFalse(before['enabled'])
        self.assertEqual(change('enable', before['version'], csrf=False).status_code, 403)
        with patch('app.questlog_web.helpers.get_web_user',
                   return_value=SimpleNamespace(id=2, username='Other fixture', is_admin=True)):
            self.assertEqual(change('enable', before['version']).status_code, 404)
        self.assertEqual(change('enable', before['version']).status_code, 302)
        self.assertEqual(change('enable', before['version']).status_code, 400)
        enabled = setting()
        self.assertTrue(enabled['enabled'])
        with self.db() as db:
            db.execute(update(auth_schema.clients).values(scopes=without_deaths))
        post(deaths.EVENTS_PATH, death, 403, deaths.UNAVAILABLE)
        with self.db() as db:
            db.execute(update(auth_schema.clients).values(scopes=self.scopes))

        with patch.dict(os.environ, {producer.SETTING: json.dumps({**binding, 'producer': 'f' * 64})}):
            post(deaths.EVENTS_PATH, death, 403, deaths.UNAVAILABLE, producer='f' * 64)
        ack = post(deaths.EVENTS_PATH, death)
        self.assertEqual(post(deaths.EVENTS_PATH, death), ack)
        journal = {'schema': 'questlog.ffxiv-journey-quest-observation.v1',
                   'character_commitment': binding['character_commitment'], 'generation': self.generation,
                   'sequence': 1, 'observed_at': self.now, 'status': 'partial',
                   'normal': [{'work_id': 2, 'step': 1}]}
        track('quest-journal/', **journal)
        self.assertTrue(setting()['enabled'])
        self.assertEqual(change('disable', enabled['version']).status_code, 302)
        self.assertFalse(setting()['enabled'])
        post(deaths.STATE_PATH, {}, 403, deaths.UNAVAILABLE)
        post(deaths.EVENTS_PATH, death, 403, deaths.UNAVAILABLE)
        post(producer.EVENTS_PATH, event(2, 'duty_wiped'))
        native_state = client.get(root, secure=True, **native).json()['state']
        self.assertEqual(native_state['total_deaths'], 1)
        self.assertEqual(native_state['duty']['reported_wipes'], 1)
        self.assertNotIn('duty_death_consent', native_state)
        self.assertEqual(client.get(root + 'quest-journal/', secure=True, **native).json()['normal'][0]['step'], 1)

        # A recovery while consent is off is deliberately absent. Re-enable on
        # the same active duty; the next observed death begins a new sequence.
        self.assertEqual(change('enable', setting()['version']).status_code, 302)
        signed_state = post(deaths.STATE_PATH, {})
        self.assertEqual(signed_state['instance_id'], death['instance_id'])
        self.assertIsNone(signed_state['cursor'])
        next_death = {**death, 'operation_id': str(uuid4())}
        next_ack = post(deaths.EVENTS_PATH, next_death)
        self.assertEqual(change('enable', setting()['version']).status_code, 302)
        self.assertEqual(post(deaths.STATE_PATH, {})['cursor']['sequence'], 1)
        self.assertEqual(post(deaths.EVENTS_PATH, next_death), next_ack)
        resumed = client.get(root, secure=True, **native).json()['state']
        self.assertEqual((resumed['duty']['personal_deaths'], resumed['duty']['reported_wipes']), (2, 1))
        self.assertEqual(resumed['total_deaths'], 2)
        self.assertEqual(client.get(root + 'quest-journal/', secure=True, **native).json()['normal'][0]['step'], 1)
        with self.db() as db:
            row = service.owned(db, owner, journey)
            scopes = db.execute(select(grant.c.scopes).where(grant.c.id == self.principal.grant)).scalar_one()
            self.assertEqual(scopes, without_deaths)
            self.assertEqual(row['grant_id'], binding['grant'])
            self.assertEqual(row['character_commitment'], binding['character_commitment'])
