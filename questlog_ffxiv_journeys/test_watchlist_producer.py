from base64 import urlsafe_b64encode
from hashlib import sha256
import json
import os
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from django.test import Client, RequestFactory
from sqlalchemy import update

from app.alfador_tracker import schema as auth_schema
from app.questlog_web import hub_access as hub
from . import service, workspace, watchlist_producer as producer
from .test_workspace import WorkspaceTests


def b64(raw):
    return urlsafe_b64encode(raw).rstrip(b'=')


class DirectWatchlistTests(WorkspaceTests):
    def test_signed_http_progress_round_trip(self):
        self.create(current_goal='Synthetic plan')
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
        config = {'owner': owner, 'journey': journey, 'grant': self.principal.grant,
                  'character_commitment': self.claim['character_commitment'],
                  'producer': 'd' * 64, 'game_build': 'e' * 64, 'public_key_spki': b64(der).decode()}
        self.enterContext(patch.dict(os.environ, {producer.SETTING: json.dumps(config)}))
        self.enterContext(patch('app.alfador_tracker.views.session', self.db))
        self.enterContext(patch.object(hub, 'load_hub_access_policy', return_value=hub._default_policy()))
        self.enterContext(patch('app.questlog_web.site_icon.active_icon', return_value=None))
        clock = self.enterContext(patch.object(service.time, 'time', return_value=self.now))

        def track(route, **fields):
            with self.db() as db:
                revision = service.owned(db, owner, journey)['revision']
            response = client.post(root+route, json.dumps({
                'operation_id': str(uuid4()), 'expected_revision': revision, **fields,
            }), content_type='application/json', secure=True, **native)
            self.assertEqual(response.status_code, 200, response.content)
            return response.json()['revision']

        def signed(path, body, *, signing_key=key, **overrides):
            def encode(value):
                return b64(json.dumps(value).encode())
            payload = {'schema':producer.REQUEST_SCHEMA, 'aud':producer.AUDIENCE, 'scope':producer.SCOPE,
                       'method':'POST', 'path':path, 'iat':int(clock.return_value), 'exp':int(clock.return_value)+30,
                       **{name: config[name] for name in ('character_commitment', 'producer', 'game_build')},
                       'body':body, **overrides}
            data = encode({'alg':'ES256', 'kid':kid}) + b'.' + encode(payload)
            left, right = utils.decode_dss_signature(signing_key.sign(data, ec.ECDSA(hashes.SHA256())))
            return data + b'.' + b64(left.to_bytes(32, 'big') + right.to_bytes(32, 'big'))

        def write(path, body, expected=200, *, sent=None, code=None, **overrides):
            packet = signed(path, body, **overrides) if sent is None else sent
            response = client.post(path, packet, content_type='application/jose', secure=True)
            self.assertEqual(response.status_code, expected, response.content)
            if code is not None:
                self.assertEqual(response.json()['error'], code)
            return response.json()

        track('control/', action='start', generation=self.generation)
        track('events/', event={'kind':'context', 'generation':self.generation,
              'sequence':1, 'observed_at':self.now, 'life':'alive',
              'context':{'job_id':35, 'level':92, 'synced_level':90, 'territory_id':1,
                         'world_id':1, 'duty_id':None}})
        route = producer.SNAPSHOT_PATH
        revision = write(producer.STATE_PATH, {})['revision']
        snapshot = service.opaque()

        def request(action, expected_revision, **fields):
            return {'operation_id': str(uuid4()), 'snapshot_id': snapshot, 'action': action,
                    'expected_revision': expected_revision, **fields}

        begin = request('begin', revision, generation=self.generation, observed_at=self.now, complete=True)
        with patch.dict(os.environ, {producer.SETTING:''}):
            write(route, begin, 403, code='watchlist_upload_unavailable')
        for binding in ('', json.dumps(config)):
            with patch.dict(os.environ, {producer.SETTING: binding}):
                relay = client.post(root+'watchlist-snapshots/', json.dumps(begin),
                                    content_type='application/json', secure=True, **native)
            self.assertEqual(relay.status_code, 403, relay.content)
            self.assertEqual(relay.json()['error'], 'watchlist_upload_unavailable')
        write(route, begin, 401, signing_key=ec.generate_private_key(ec.SECP256R1()), code='invalid_signature')
        write(route, begin, 401, aud='wrong-audience', code='invalid_signature')
        write(route, begin, 401, sent=signed(producer.STATE_PATH, begin), code='invalid_signature')
        write(route, begin, 401, iat=self.now-31, exp=self.now-1, code='signature_expired')
        write(route, begin, 403, character_commitment='f'*64, code='watchlist_upload_unavailable')
        write(route, begin, 403, producer='9'*64, code='watchlist_upload_unavailable')
        write(route, begin, 403, scope='tracker:progress', code='watchlist_upload_unavailable')
        self.assertEqual(write(route, begin)['applied_revision'], revision+1)
        item = {'achievement_id': 701, 'current':7, 'target':10, 'completed':False}
        chunk = request('chunk', revision, chunk_index=0, rows=[item])
        write(route, chunk, 409, code='revision_conflict')
        rows = [item, *({'achievement_id': 31000 + index, 'current': 123456, 'target': 987654,
                         'completed': False} for index in range(63))]
        chunk = request('chunk', revision+1, chunk_index=0, rows=rows)
        packet = signed(route, chunk)
        self.assertGreater(len(packet), 8192)
        self.assertLessEqual(len(packet), 24 * 1024)
        for method, other in (('POST', producer.STATE_PATH), ('POST', route + 'extra/'), ('PUT', route)):
            limited = client.generic(method, other, packet, content_type='application/jose', secure=True)
            self.assertEqual(limited.status_code, 413, limited.content)
        write(route, chunk, 413, sent=b'x' * (24 * 1024 + 1), code='request_too_large')
        write(route, {'padding': 'x' * (16 * 1024)}, 413, code='request_too_large')
        self.assertEqual(write(route, chunk, sent=packet)['applied_revision'], revision+2)
        commit = request('commit', revision+2, expected_chunks=1, expected_rows=len(rows))
        first = write(route, commit)
        clock.return_value += 1
        retry = write(route, commit)
        self.assertEqual(retry, first)
        self.assertEqual(retry['active_snapshot_id'], snapshot)
        write(route, {**commit, 'expected_rows':2}, 409, code='idempotency_conflict')

        saved = client.get(root+'watchlist/?limit=64', secure=True, **native)
        self.assertEqual(saved.status_code, 200, saved.content)
        self.assertEqual(saved.json()['snapshot_id'], snapshot)
        fields = (*item, 'remaining')
        expected = {**item, 'remaining':3}
        self.assertEqual(saved.json()['count'], len(rows))
        self.assertEqual([{name: row[name] for name in fields}
                          for row in saved.json()['results']], [expected, *(
                              {**row, 'remaining': row['target'] - row['current']} for row in rows[1:])])
        with patch.object(workspace, 'render', wraps=workspace.render) as render:
            page = workspace.page(RequestFactory().get(workspace.ROOT+self.token+'/', secure=True), self.token)
        self.assertEqual(page.status_code, 200)
        watch = render.call_args.args[2]['watch_rows']
        self.assertEqual([{name: row[name] for name in item} for row in watch], rows[:50])
        self.assertIn(b'7 / 10', page.content)

        # A context can advance revision between the signed chunk and commit.
        previous = snapshot
        snapshot = service.opaque()
        observed = clock.return_value
        started = write(route, request('begin', first['current_revision'], generation=self.generation,
                                       observed_at=observed, complete=True))
        added = write(route, request('chunk', started['current_revision'], chunk_index=0, rows=[item]))
        clock.return_value += 4
        track('events/', event={'kind': 'context', 'generation': self.generation,
              'sequence': 2, 'observed_at': clock.return_value, 'life': 'alive',
              'context': {'job_id': 35, 'level': 92, 'synced_level': 90, 'territory_id': 1,
                          'world_id': 1, 'duty_id': None}})
        stale = request('commit', added['current_revision'], expected_chunks=1, expected_rows=1)
        write(route, stale, 409, code='revision_conflict')
        clock.return_value += 4
        revision = track('events/', event={'kind': 'heartbeat', 'generation': self.generation,
                                           'sequence': 3, 'observed_at': clock.return_value})
        snapshot = service.opaque()
        clock.return_value = observed + 9
        write(route, request('begin', revision, generation=self.generation, observed_at=clock.return_value,
                             complete=True), 409, code='snapshot_already_in_progress')
        clock.return_value += 1
        replacement = write(route, request('begin', revision, generation=self.generation,
                                           observed_at=clock.return_value, complete=True))
        self.assertEqual(replacement['active_snapshot_id'], previous)
        added = write(route, request('chunk', replacement['current_revision'], chunk_index=0, rows=[item]))
        accepted = write(route, request('commit', added['current_revision'], expected_chunks=1, expected_rows=1))
        self.assertEqual(accepted['active_snapshot_id'], snapshot)

        track('control/', action='pause', generation=None)
        write(route, commit, 403, code='tracking_paused')
        with self.db() as db:
            db.execute(update(auth_schema.grants).where(auth_schema.grants.c.id == self.principal.grant)
                       .values(revoked_at=self.now))
        write(route, commit, 403, code='watchlist_upload_unavailable')
