import json
import os
import unittest
from unittest.mock import patch

from app.warden import (
    ApprovalAttestation,
    DataClassification,
    HumanDecision,
    ObservabilityLane,
    WardenContractError,
    build_approval_audit_receipt,
    build_observation,
    observability_capture_enabled,
    persist_observation,
    sanitize_attributes,
    verify_observation_chain,
)
from app.warden.schema import DDL


PRIVACY_KEY = b"p" * 32


class ObservabilityGateTests(unittest.TestCase):
    def test_capture_defaults_off(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(observability_capture_enabled())

    def test_only_explicit_true_enables_capture(self):
        with patch.dict(os.environ, {"WARDEN_OBSERVABILITY_CAPTURE_ENABLED": "true"}):
            self.assertTrue(observability_capture_enabled())

    def test_persistence_fails_before_touching_database_when_disabled(self):
        observation = build_observation(
            lane=ObservabilityLane.SECURITY,
            privacy_key=PRIVACY_KEY,
            event_id="event-disabled",
            event_type="security.authentication.failed",
            source="questlog.web",
            environment="test",
            occurred_at_ms=1_000,
            observed_at_ms=1_001,
            severity=4,
            outcome="failure",
            classification=DataClassification.CONFIDENTIAL,
            attributes={"failure_count": 5},
        )

        class DatabaseMustNotBeUsed:
            def execute(self, *args, **kwargs):
                raise AssertionError("database was touched while capture was disabled")

        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(WardenContractError, "disabled"):
                persist_observation(DatabaseMustNotBeUsed(), observation)


class ObservabilityRedactionTests(unittest.TestCase):
    def test_secrets_are_removed_and_identifiers_are_pseudonymized(self):
        sanitized, fields = sanitize_attributes({
            "email": "member@example.com",
            "ip_address": "192.0.2.4",
            "Authorization": "Bearer should-never-persist",
            "nested": {"refresh-token": "also-secret", "route": "/login"},
        }, privacy_key=PRIVACY_KEY)
        encoded = json.dumps(sanitized)
        self.assertNotIn("member@example.com", encoded)
        self.assertNotIn("192.0.2.4", encoded)
        self.assertNotIn("should-never-persist", encoded)
        self.assertNotIn("also-secret", encoded)
        self.assertIn("email_hmac", sanitized)
        self.assertIn("authorization", fields)
        self.assertIn("nested.refresh_token", fields)

    def test_secrets_embedded_in_text_are_redacted(self):
        sanitized, _ = sanitize_attributes(
            {"message": "request failed Authorization: Bearer abcdef"},
            privacy_key=PRIVACY_KEY,
        )
        self.assertNotIn("abcdef", sanitized["message"])
        self.assertIn("[REDACTED]", sanitized["message"])

    def test_pseudonyms_are_stable_but_keyed(self):
        first, _ = sanitize_attributes({"email": "same@example.com"}, privacy_key=PRIVACY_KEY)
        second, _ = sanitize_attributes({"email": "same@example.com"}, privacy_key=PRIVACY_KEY)
        third, _ = sanitize_attributes({"email": "same@example.com"}, privacy_key=b"q" * 32)
        self.assertEqual(first["email_hmac"], second["email_hmac"])
        self.assertNotEqual(first["email_hmac"], third["email_hmac"])


class ObservationContractTests(unittest.TestCase):
    def _observation(self, event_id="event-1", lane=ObservabilityLane.SECURITY, **values):
        defaults = {
            "lane": lane,
            "privacy_key": PRIVACY_KEY,
            "event_id": event_id,
            "event_type": "security.authentication.failed",
            "source": "questlog.web",
            "environment": "test",
            "occurred_at_ms": 1_000,
            "observed_at_ms": 1_001,
            "severity": 4,
            "outcome": "failure",
            "classification": DataClassification.CONFIDENTIAL,
            "attributes": {"failure_count": 5, "method": "password"},
        }
        defaults.update(values)
        return build_observation(**defaults)

    def test_lane_sets_retention_instead_of_accepting_caller_value(self):
        observation = self._observation()
        self.assertEqual(observation.event.retention_class, "security-standard")
        self.assertEqual(observation.retained_until_ms, 1_001 + 400 * 86_400_000)

    def test_cross_lane_event_is_rejected(self):
        with self.assertRaisesRegex(WardenContractError, "selected lane"):
            self._observation(lane=ObservabilityLane.TRAFFIC)

    def test_traffic_cannot_store_confidential_events(self):
        with self.assertRaisesRegex(WardenContractError, "classification"):
            self._observation(
                lane=ObservabilityLane.TRAFFIC,
                event_type="traffic.page-view",
                classification=DataClassification.CONFIDENTIAL,
            )

    def test_chain_detects_reordering_or_tampering(self):
        first = self._observation("event-1")
        second = self._observation("event-2")
        first_digest = first.chain_digest(None)
        second_digest = second.chain_digest(first_digest)
        self.assertTrue(verify_observation_chain((
            (first, None, first_digest),
            (second, first_digest, second_digest),
        )))
        self.assertFalse(verify_observation_chain((
            (second, None, second_digest),
            (first, second_digest, first_digest),
        )))


class ApprovalReceiptTests(unittest.TestCase):
    def test_receipt_binds_verified_approval_without_raw_credential(self):
        approval = ApprovalAttestation(
            approval_id="approval-1",
            proposal_id="proposal-1",
            proposal_digest="a" * 64,
            decision=HumanDecision.APPROVE,
            human_actor_id="human:1",
            authentication_method="webauthn-passkey",
            credential_id="raw-device-credential",
            verifier_receipt_id="verification-1",
            approved_at=1_000,
            expires_at=1_300,
        )
        receipt = build_approval_audit_receipt(
            approval,
            receipt_id="receipt:approval:1",
            privacy_key=PRIVACY_KEY,
            previous_digest=None,
        )
        self.assertNotIn("raw-device-credential", receipt.receipt_json)
        self.assertIn("credential_hmac", receipt.receipt_json)
        self.assertEqual(len(receipt.receipt_digest), 64)


class ObservabilitySchemaTests(unittest.TestCase):
    def test_schema_has_lane_head_and_append_only_ledger(self):
        schema = "\n".join(DDL).lower()
        self.assertIn("create table if not exists warden_observability_lane_heads", schema)
        self.assertIn("create table if not exists warden_event_ledger", schema)
        self.assertIn("create table if not exists warden_receipt_chain_heads", schema)
        self.assertIn("previous_digest char(64)", schema)
        self.assertIn("retained_until_ms bigint", schema)
