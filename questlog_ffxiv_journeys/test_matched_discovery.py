from unittest.mock import patch
from uuid import uuid4

from django.test import Client, SimpleTestCase
from app.alfador_tracker.protocol import TrackerError
from . import service, wire
from . import tests


class MatchedDiscoveryTests(SimpleTestCase):
    for name in ('db', 'issue', 'setUp', 'authorization', 'start', 'linked', 'call', 'mutate', 'observe'):
        locals()[name] = getattr(tests.JourneyTests, name)

    def test_plan_discovery_preserves_legacy_contract_and_producer_verdict(self):
        client = Client()
        with patch('app.alfador_tracker.views.session', self.db):
            legacy = client.get(service.ROOT + 'openapi/', secure=True)
            matched = client.get(service.ROOT + 'planning/v1/openapi/', secure=True)
            manifest = client.get(service.ROOT + 'manifest/', secure=True)
        self.assertEqual([legacy.status_code, matched.status_code, manifest.status_code], [200, 200, 200])
        self.assertEqual(legacy.json(), wire.document(include_planning=False))
        self.assertEqual(matched.json(), wire.document(include_planning=True))
        self.assertFalse(manifest.json()['watchlist_producer_compatibility_verified'])
        for suffix in ('plan/', 'moments/'):
            path = service.ROOT + 'journeys/{journey_id}/' + suffix
            self.assertNotIn(path, legacy.json()['paths'])
            self.assertIn(path, matched.json()['paths'])

    def test_watchlist_exact_retry_and_wrong_generation_or_grant(self):
        self.start()
        shape = dict(action='begin', snapshot_id=service.opaque(), expected_revision=self.revision,
                     operation_id=str(uuid4()), generation=self.generation, observed_at=self.now, complete=True)
        with self.assertRaises(TrackerError):
            self.call(service.watchlist, self.journey, {**shape, 'generation':'c'*32})
        with self.db() as db:
            alternate, _ = self.issue(db, scope=self.scopes)
            other = service.auth.authenticate(db, alternate['access_token'], service.ENROLLMENT_SCOPE,
                                              '1.0.15', '1', now=self.now)
        with self.db() as db, self.assertRaises(TrackerError) as wrong_grant:
            service.watchlist(db, other, self.journey, shape, now=self.now)
        self.assertEqual(wrong_grant.exception.code, 'ffxiv_browser_link_required')
        first = self.call(service.watchlist, self.journey, shape)
        self.assertEqual(self.call(service.watchlist, self.journey, shape), first)
        self.assertIsNone(self.call(service.watch_page, self.journey)['count'])
