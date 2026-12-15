"""Regression checks for signed collection consent, audit and browser compatibility."""
from hashlib import sha256
import json
import os
from unittest.mock import patch
from uuid import uuid4

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from django.test import Client
from sqlalchemy import Column, MetaData, String, Table, select

from app.alfador_tracker import schema as auth_schema, tracking_setup
from app.alfador_tracker.protocol import purpose_hash
from app.alfador_tracker.test_tracking_setup import SetupFixture
from app.questlog_web import hub_access as hub

from . import collections_pilot, companion_tracking as tracking, expanded_collections as producer
from . import progress, schema, service, test_workspace, workspace
from .test_duty_producer import _b64


class ExpandedCollectionTests(SetupFixture, test_workspace.WorkspaceTests):
    def test_signed_writes_require_disclosure_and_audit_new_receipts(self):
        self.journey = self._linked_plan_journey()
        tracking.META.create_all(self.engine)
        tracking_setup.metadata.create_all(self.engine)
        self.evidence = {key: value for key, value in self.claim.items() if key != 'journey_id'}
        owner, grant = self.principal.owner, self.principal.grant
        domain = 'mounts'
        catalog_sha, catalog = producer._definition(domain)
        identity = {'producer': 'd' * 64, 'game_build': 'e' * 64}
        with self.db() as db:
            row = service.owned(db, owner, self.journey)
            started = service.control(db, self.principal, self.journey, {
                'operation_id': str(uuid4()), 'expected_revision': row['revision'],
                'action': 'start', 'generation': self.generation,
            }, self.now)
            service.event(db, self.principal, self.journey, {
                'operation_id': str(uuid4()), 'expected_revision': started['revision'],
                'event': {'kind': 'context', 'generation': self.generation, 'sequence': 1,
                          'observed_at': self.now, 'life': 'alive',
                          'context': dict(job_id=35, territory_id=2, level=92, synced_level=92,
                                          duty_id=None, world_id=1)},
            }, self.now)
            db.execute(tracking.prefs.insert().values(journey_id=self.journey, automatic=True, **tracking.binding(row)))
            db.execute(tracking.pins.insert().values(journey_id=self.journey, domain=domain,
                       catalog_sha256=catalog_sha, **identity))
        self.narrow()
        self.review_setup(self.invoke(tracking_setup.begin, self.request('ffxiv', self.journey, self.evidence)))

        key = ec.generate_private_key(ec.SECP256R1())
        der = key.public_key().public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
        config = dict(owner=owner, journey=self.journey, grant=grant, public_key_spki=_b64(der).decode(),
                      character_commitment=self.claim['character_commitment'], **identity)
        self.enterContext(patch.dict(os.environ, {producer.SETTING: json.dumps(config)}))
        self.enterContext(patch('app.alfador_tracker.views.session', self.db))
        self.enterContext(patch.object(hub, 'load_hub_access_policy', return_value=hub._default_policy()))
        self.enterContext(patch.object(service.time, 'time', return_value=self.now))
        client = Client(enforce_csrf_checks=True)

        def post(path, body):
            claim = {'schema': producer.REQUEST, 'aud': producer.AUDIENCE, 'scope': producer.SCOPE,
                     'method': 'POST', 'path': path, 'iat': self.now, 'exp': self.now + 20,
                     'character_commitment': config['character_commitment'], 'body': body, **identity}
            packet = _b64(json.dumps({'alg': 'ES256', 'kid': sha256(der).hexdigest()}).encode())
            packet += b'.' + _b64(json.dumps(claim).encode())
            left, right = utils.decode_dss_signature(key.sign(packet, ec.ECDSA(hashes.SHA256())))
            packet += b'.' + _b64(left.to_bytes(32, 'big') + right.to_bytes(32, 'big'))
            return client.post(path, packet, content_type='application/jose', secure=True)

        body = dict(category=domain, catalog_sha256=catalog_sha, generation=self.generation,
                    operation_id=str(uuid4()), sequence=1, observed_at=self.now, positive_ids=[next(iter(catalog))])
        with self.subTest('undisclosed signed observation'):
            self.assertEqual(post(producer.OBSERVATIONS, body).status_code, 403)
        with self.subTest('undisclosed state read'):
            self.assertEqual(post(producer.STATE, {'category': domain}).status_code, 403)
        with self.db() as db, self.subTest('no denied mutations'):
            self.assertIsNone(db.execute(select(tracking.operations.c.operation_id)).first())
            self.assertIsNone(db.execute(select(tracking.positives.c.record_id)).first())

        collections_pilot.metadata.create_all(self.engine)
        with self.db() as db:
            db.execute(collections_pilot.pilot.insert().values(
                owner_id=owner, journey_id=self.journey, **identity))
        self.review_setup(self.invoke(tracking_setup.begin, self.request('ffxiv', self.journey, self.evidence)))
        self.assertEqual(post(producer.STATE, {'category': domain}).status_code, 200)
        body = {**body, 'operation_id': str(uuid4()), 'sequence': 2}
        written = post(producer.OBSERVATIONS, body)
        self.assertEqual(written.status_code, 200, written.content)
        self.assertEqual(post(producer.OBSERVATIONS, body).json(), written.json())
        self.assertEqual(post(producer.OBSERVATIONS, {**body, 'positive_ids': []}).status_code, 409)
        with self.db() as db:
            audit = auth_schema.audits
            records = db.execute(select(audit).where(audit.c.event == 'ffxiv_collection_producer_write')).mappings().all()
            self.assertEqual(len(records), 1)
            self.assertEqual((records[0]['owner_id'], records[0]['grant_id'], records[0]['created_at'],
                              records[0]['decision'], records[0]['reason']),
                             (owner, grant, self.now, 'allow',
                              purpose_hash('ffxiv-collection-audit-journey', self.journey)))

    def test_browser_collections_with_absent_or_old_native_schema(self):
        self.create()
        progress.metadata.create_all(self.engine)
        with self.db() as db:
            canonical = workspace.owned(db, self.principal.owner, self.token)
            schema.journeys.drop(db.connection())
            with self.subTest('missing table'):
                context = progress.context(db, canonical, owner=True, collection_only=True)
                self.assertNotIn('native_collection', context)
            Table(schema.journeys.name, MetaData(), Column("id", String(64), primary_key=True)).create(db.connection())
            with self.subTest('old table without canonical source'):
                context = progress.context(db, canonical, owner=True, collection_only=True)
                self.assertNotIn('native_collection', context)
