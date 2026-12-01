"""Disposable SQLite activation fixtures. No operator/root/runtime mutations."""
from unittest.mock import patch
from django.test import SimpleTestCase
from sqlalchemy import select, update

from . import research_activation as activation, research_schema as policy, schema
from . import test_research_broker as fixture
from .protocol import Denied


class ResearchActivationTests(SimpleTestCase):
    db = fixture.ResearchBrokerTests.db
    request_data = fixture.ResearchBrokerTests.request_data
    v3_pending = fixture.ResearchBrokerTests.v3_pending
    v3_exchange = fixture.ResearchBrokerTests.v3_exchange
    v3_issued = fixture.ResearchBrokerTests.v3_issued
    setUp = fixture.ResearchBrokerTests.setUp
    owned = fixture.ResearchBrokerTests.owned
    begin_session = fixture.ResearchBrokerTests.begin_session
    approve_session = fixture.ResearchBrokerTests.approve_session
    row = fixture.ResearchBrokerTests.row
    def proof(self):
        return {'schema': 'questlog.research-pilot.root-verification.v1', 'status': 'verified',
            'owner_ids': [1], 'core_release': activation.CORE, 'desktop_version': activation.DESKTOP,
            'desktop_sha256': activation.DESKTOP_SHA, 'games': ['elden_ring', 'err'],
            'source_fingerprint': 'f'*64, 'verified_at': self.now,
            'transport_verified': True, 'logging_verified': True, 'innodb_verified': True,
            'cancellation_verified': True, 'retention_verified': True, 'compatibility_verified': True,
            'ffxiv_enabled': False, 'release_bindings': {'elden_ring': 'c'*64, 'err': 'c'*64}}

    def test_registration_preserves_every_existing_credential_and_grant(self):
        with patch.object(activation, 'source_fingerprint', return_value='f'*64), self.db() as db:
            before = activation.authority_fingerprint(db)
            result = activation.configure(db, self.proof(), self.now)
            self.assertTrue(result['enabled'])
            self.assertFalse(result['existing_grants_elevated'])
            self.assertEqual(activation.authority_fingerprint(db), before)
            self.assertEqual(db.execute(select(policy.policy.c.owner_ids)).scalar_one(), '[1]')

    def test_incomplete_stale_changed_or_escalated_proof_rejected(self):
        for key, value in (('owner_ids', [1, 2]), ('ffxiv_enabled', True),
                ('verified_at', self.now-601), ('verified_at', self.now+1), ('verified_at', True),
                ('source_fingerprint', '0'*64), ('desktop_sha256', '0'*64),
                ('core_release', 'other'), ('games', ['ffxiv']), ('logging_verified', False),
                ('innodb_verified', False), ('cancellation_verified', False),
                ('retention_verified', False), ('compatibility_verified', False)):
            proof = {**self.proof(), key: value}
            with self.subTest(key=key), patch.object(activation, 'source_fingerprint', return_value='f'*64):
                with self.assertRaises(Denied):
                    activation.validate(proof, self.now)

    def test_pin_change_and_existing_other_owner_cannot_be_overwritten(self):
        with self.db() as db:
            db.execute(update(policy.policy).values(owner_ids='[1,2]'))
        with patch.object(activation, 'source_fingerprint', return_value='f'*64), self.db() as db:
            with self.assertRaises(Denied) as error:
                activation.configure(db, self.proof(), self.now)
            self.assertEqual(error.exception.code, 'existing_research_owners_require_review')
        with self.db() as db:
            db.execute(update(policy.policy).values(owner_ids='[1]'))
        proof = {**self.proof(), 'release_bindings': {'err': '0'*64}}
        with patch.object(activation, 'source_fingerprint', return_value='f'*64), self.db() as db:
            with self.assertRaises(Denied) as error:
                activation.configure(db, proof, self.now)
            self.assertEqual(error.exception.code, 'verified_release_changed')

    def test_disable_ends_contexts_without_revoking_grants_or_credentials(self):
        request = self.begin_session(); self.approve_session(request)
        with self.db() as db:
            before = activation.authority_fingerprint(db)
            result = activation.disable(db, self.now)
            self.assertFalse(result['enabled'])
            self.assertEqual(activation.authority_fingerprint(db), before)
        self.assertEqual(self.row(request['session_id'])['status'], 'ended')
