"""Disposable native watchlist write rejection and readback checks."""
import json
import os
from unittest.mock import patch
from uuid import uuid4

from django.test import Client

from sqlalchemy import update

from app.alfador_tracker import schema as auth_schema
from app.alfador_tracker.protocol import PLAY_CONTROL_SCOPE, SCOPES
from app.questlog_web import hub_access as hub
from questlog_ffxiv_journeys import service
from questlog_ffxiv_journeys.tests import JourneyTests


class AccessMatrix(JourneyTests):
    def test_rejected_native_writes_preserve_snapshot(self):
        self.start()
        prior = self.snapshot(self.rows(4))
        with self.db() as db:
            other_owner, _ = self.issue(db, owner=2, scope=self.scopes)
            other_grant, _ = self.issue(db, scope=self.scopes)
            timing_only, _ = self.issue(db, scope=f'{SCOPES[2]} {PLAY_CONTROL_SCOPE}')
        exact = f"{self.principal.owner}:{self.journey}:{self.claim['character_commitment']}:{self.principal.grant}"
        self.enterContext(patch.dict(os.environ, {service.WATCHLIST_PILOT: ''}))
        path = service.ROOT + f'journeys/{self.journey}/watchlist-snapshots/'
        sample = {
            'action': 'begin', 'expected_revision': self.revision, 'operation_id': str(uuid4()),
            'snapshot_id': service.opaque(), 'generation': self.generation, 'observed_at': self.now,
            'complete': True,
        }
        client = Client(enforce_csrf_checks=True)

        def post(bearer, fields, *, route=path):
            headers = {'HTTP_X_APP_VERSION': '1.0.120', 'HTTP_X_QUESTLOG_PROTOCOL': '1'}
            if bearer:
                headers['HTTP_AUTHORIZATION'] = 'Bearer ' + bearer
            return client.post(route, json.dumps(fields), content_type='application/json',
                               secure=True, **headers)

        with (patch('app.alfador_tracker.views.session', self.db),
              patch.object(service.time, 'time', return_value=self.now),
              patch.object(hub, 'load_hub_access_policy', return_value=hub._default_policy())):
            own = self.issued['access_token']
            flag = 'watchlist_producer_compatibility_verified'
            routes = ('manifest/', 'openapi/')

            def discovery(suffix):
                response = client.get(service.ROOT + suffix, secure=True)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(response['Cache-Control'], 'no-store')
                return response

            legacy = [discovery(route).content for route in routes]
            self.assertEqual([discovery(route + '?watchlist=1').content for route in routes], legacy)
            self.assertEqual(post(own, sample).status_code, 403)
            for invalid in ('bad config', exact.replace(self.claim['character_commitment'], '9' * 64),
                            exact.replace(self.journey, 'x' * 32),
                            exact.replace(self.principal.grant, 'y' * 32),
                            '2:' + exact.split(':', 1)[1]):
                with patch.dict(os.environ, {service.WATCHLIST_PILOT: invalid}):
                    self.assertEqual(post(own, sample).status_code, 403)
                    self.assertEqual([discovery(route + '?watchlist=1').content for route in routes], legacy)
            os.environ[service.WATCHLIST_PILOT] = exact
            self.assertEqual([discovery(route).content for route in routes], legacy)
            expected_manifest, expected_openapi = (json.loads(value) for value in legacy)
            expected_manifest[flag] = True
            expected_openapi['components']['schemas']['Manifest']['properties'][flag]['const'] = True
            self.assertEqual(discovery('manifest/?watchlist=1').json(), expected_manifest)
            self.assertEqual(discovery('openapi/?watchlist=1').json(), expected_openapi)
            response = client.get(service.ROOT + 'manifest/?watchlist=1&watchlist=1', secure=True)
            self.assertEqual(response.status_code, 400)
            tests = (
                ('anonymous', None, sample, path, 401),
                ('other owner', other_owner['access_token'], sample, path, 404),
                ('other grant', other_grant['access_token'], sample, path, 409),
                ('missing progress', timing_only['access_token'], sample, path, 403),
                ('other Journey', own, sample, path.replace(self.journey, 'x' * 32), 404),
                ('other generation', own, {**sample, 'generation': 'c' * 32}, path, 409),
                ('stale begin', own, {**sample, 'observed_at': self.now - 10}, path, 400),
                ('oversized request', own, {**sample, 'padding': 'x' * 16384}, path, 413),
            )
            for name, bearer, body, route, status in tests:
                with self.subTest(name=name):
                    response = post(bearer, body, route=route)
                    self.assertEqual(response.status_code, status, response.content)
                    self.assertNotIn(own, response.content.decode())
                    current = self.call(service.get, self.journey)
                    self.assertEqual((current['revision'], current['active_watchlist']),
                                     (self.revision, prior))
            with self.db() as db:
                db.execute(update(auth_schema.grants).where(auth_schema.grants.c.id == self.principal.grant)
                           .values(revoked_at=self.now))
            self.assertEqual(post(own, sample).status_code, 401)
            self.assertEqual([discovery(route + '?watchlist=1').content for route in routes], legacy)
