"""Independent FFXIV producer admission regressions."""
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import patch

from django.test import RequestFactory
from sqlalchemy import create_engine

from app.alfador_tracker import database, schema, views
from . import expanded_collections as collections
from . import service, watchlist_producer as watch


class ProducerLimits(TestCase):
    def setUp(self):
        engine = create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        schema.metadata.create_all(engine)
        self.enterContext(patch.object(database, 'engine', return_value=engine))
        self.ip = self.enterContext(patch.object(views, 'get_client_ip', return_value='192.0.2.1'))
        self.clock = self.enterContext(patch('time.time', return_value=60000))
        self.enterContext(patch.object(watch, '_binding', return_value=SimpleNamespace(
            owner=1, journey='fixture', key_id='fixture')))
        self.signature = self.enterContext(patch.object(watch, '_signed_request',
            side_effect=service.TrackerError('invalid_signature', status=401)))

    def send(self, handler, status):
        request = RequestFactory().post('/', b'{}', content_type='application/json', secure=True,
                                        HTTP_X_PRODUCER_LANE='untrusted')
        self.assertEqual(handler(request).status_code, status)

    def test_shared_within_family_independent_between_families(self):
        @views.endpoint(['POST'])
        def discovery(request, db, principal):
            return {}

        @views.endpoint(['POST'], scope='fixture')
        def authenticated(request, db, principal):
            self.fail('Missing bearer must be rejected')

        for index in range(30):
            self.send((watch.binding_state, watch.snapshots)[index % 2], 401)
            self.send((collections.observations, collections.binding_state)[index % 2], 401)
            self.send(discovery, 200)
        for route in (watch.snapshots, watch.binding_state, collections.binding_state,
                      collections.observations, discovery):
            self.send(route, 429)
        self.assertEqual(self.signature.call_count, 60)
        self.send(authenticated, 401)
        self.clock.return_value += 60
        for route in (watch.snapshots, collections.observations):
            self.send(route, 401)
        self.send(discovery, 200)

    def test_signer_limit_survives_ip_change(self):
        self.signature.side_effect = None
        self.signature.return_value = {'body': {}}
        with patch.object(service, 'owned', side_effect=service.TrackerError('not_found', status=404)):
            for _ in range(30):
                self.send(watch.binding_state, 404)
                self.send(collections.binding_state, 404)
            self.ip.return_value = '192.0.2.2'
            self.send(watch.binding_state, 429)
            self.send(collections.binding_state, 429)
        self.assertEqual(self.signature.call_count, 62)

    def test_invalid_registration(self):
        for kwargs in ({'producer_lane': 'extra'}, {'producer_lane': 'ffxiv-watchlist', 'scope': 'read'}):
            with self.assertRaises(ValueError):
                views.endpoint(['POST'], **kwargs)
