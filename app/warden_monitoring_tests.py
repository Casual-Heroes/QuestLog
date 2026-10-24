import os
import unittest
from pathlib import Path
from unittest.mock import patch

from django.template.loader import get_template
from django.urls import reverse

from app.warden import (
    DataClassification,
    ObservabilityLane,
    WardenContractError,
    build_observation,
)
from app.warden.monitoring_catalog import (
    ACCESS_REVIEW_ENTITLEMENTS,
    DETERMINISTIC_RULES,
    MONITORING_EVENTS,
    evaluate_deterministic_rules,
    build_catalog_observation,
    validate_monitoring_catalog,
)
from app.questlog_web.views_operations import (
    _access_request_snapshot,
    _is_operations_owner,
    _owner_ids,
)


PRIVACY_KEY = b"m" * 32


class MonitoringCatalogTests(unittest.TestCase):
    def test_catalog_is_valid_and_rules_never_execute(self):
        validate_monitoring_catalog()
        self.assertGreaterEqual(len(MONITORING_EVENTS), 35)
        self.assertGreaterEqual(len(DETERMINISTIC_RULES), 10)
        self.assertTrue(all(rule.creates_review_only for rule in DETERMINISTIC_RULES.values()))
        self.assertTrue(all(not rule.executes_action for rule in DETERMINISTIC_RULES.values()))

    def test_access_request_is_a_human_review_case(self):
        rule = DETERMINISTIC_RULES["identity.access-request"]
        self.assertEqual(rule.threshold, 1)
        self.assertEqual(rule.case_type, "access-review")
        self.assertTrue(rule.creates_review_only)

    def test_contributor_and_guide_writer_are_reviewed_entitlements(self):
        self.assertIn("contributor", ACCESS_REVIEW_ENTITLEMENTS)
        self.assertIn("guide-writer", ACCESS_REVIEW_ENTITLEMENTS)
        observation = build_catalog_observation(
            event_type="identity.entitlement.requested",
            privacy_key=PRIVACY_KEY,
            event_id="access-1",
            source="questlog.web",
            environment="test",
            occurred_at_ms=10_000,
            observed_at_ms=10_001,
            outcome="unknown",
            subject_type="account",
            subject_id="writer@example.com",
            attributes={
                "entitlement": "guide-writer",
                "request_reason_digest": "a" * 64,
            },
        )
        self.assertTrue(observation.event.subject_id.startswith("entity-hmac:"))
        self.assertNotIn("writer@example.com", observation.event.subject_id)

    def test_unknown_entitlement_and_event_type_are_rejected(self):
        common = {
            "privacy_key": PRIVACY_KEY,
            "event_id": "access-rejected",
            "source": "questlog.web",
            "environment": "test",
            "occurred_at_ms": 10_000,
            "observed_at_ms": 10_001,
            "outcome": "unknown",
        }
        with self.assertRaisesRegex(WardenContractError, "entitlement"):
            build_catalog_observation(
                event_type="identity.entitlement.requested",
                attributes={"entitlement": "super-admin", "request_reason_digest": "a" * 64},
                **common,
            )
        with self.assertRaisesRegex(WardenContractError, "approved monitoring catalog"):
            build_catalog_observation(
                event_type="security.unreviewed-event",
                attributes={},
                **common,
            )

    def test_claimed_digest_fields_require_real_digest_values(self):
        with self.assertRaisesRegex(WardenContractError, "SHA-256"):
            build_catalog_observation(
                event_type="identity.entitlement.requested",
                privacy_key=PRIVACY_KEY,
                event_id="bad-digest",
                source="questlog.web",
                environment="test",
                occurred_at_ms=10_000,
                observed_at_ms=10_001,
                outcome="unknown",
                attributes={
                    "entitlement": "contributor",
                    "request_reason_digest": "this-is-not-a-digest",
                },
            )

    def test_failed_login_threshold_is_five_per_subject(self):
        observations = []
        for index in range(5):
            observations.append(build_observation(
                lane=ObservabilityLane.SECURITY,
                privacy_key=PRIVACY_KEY,
                event_id=f"login-{index}",
                event_type="identity.authentication.failed",
                source="questlog.web",
                environment="test",
                occurred_at_ms=10_000 + index,
                observed_at_ms=10_000 + index,
                severity=3,
                outcome="failure",
                classification=DataClassification.CONFIDENTIAL,
                subject_type="account",
                subject_id="account-hmac-a",
                attributes={"method": "password", "failure_reason": "invalid"},
            ))
        candidates = evaluate_deterministic_rules(observations, now_ms=20_000)
        matching = [item for item in candidates if item.rule_id == "security.failed-login-five"]
        self.assertEqual(len(matching), 1)
        self.assertEqual(matching[0].observed_count, 5)
        self.assertTrue(matching[0].requires_human_decision)

    def test_failed_logins_do_not_combine_different_accounts(self):
        observations = []
        for index in range(6):
            observations.append(build_observation(
                lane=ObservabilityLane.SECURITY,
                privacy_key=PRIVACY_KEY,
                event_id=f"split-{index}",
                event_type="identity.authentication.failed",
                source="questlog.web",
                environment="test",
                occurred_at_ms=10_000 + index,
                observed_at_ms=10_000 + index,
                severity=3,
                outcome="failure",
                classification=DataClassification.CONFIDENTIAL,
                subject_type="account",
                subject_id="account-a" if index < 3 else "account-b",
                attributes={"method": "password", "failure_reason": "invalid"},
            ))
        candidates = evaluate_deterministic_rules(observations, now_ms=20_000)
        self.assertFalse(any(item.rule_id == "security.failed-login-five" for item in candidates))


class OperationsOwnerTests(unittest.TestCase):
    class User:
        id = 42

    def test_owner_access_defaults_to_denied(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(_owner_ids(), frozenset())
            self.assertFalse(_is_operations_owner(self.User()))

    def test_only_explicit_numeric_owner_id_is_allowed(self):
        with patch.dict(os.environ, {"WARDEN_OPERATIONS_OWNER_IDS": "9, 42, invalid"}):
            self.assertEqual(_owner_ids(), frozenset({9, 42}))
            self.assertTrue(_is_operations_owner(self.User()))

    def test_operations_route_and_template_are_registered(self):
        self.assertEqual(reverse("questlog_web_operations_center"), "/admin/operations/")
        template = get_template("questlog_web/operations_center.html")
        self.assertIsNotNone(template)
        source = template.template.source
        self.assertIn("Platform review cases", source)
        self.assertIn("Only you can decide what happens next", source)
        self.assertNotIn("Approve case automatically", source)

    def test_admin_platform_monitoring_is_registered_and_read_only(self):
        self.assertEqual(
            reverse("questlog_web_platform_monitoring"),
            "/admin/platform-monitoring/",
        )
        template = get_template("questlog_web/platform_monitoring.html")
        self.assertIsNotNone(template)
        source = template.template.source
        self.assertIn("Deterministic monitoring · zero AI tokens", source)
        self.assertIn("Human decision required", source)
        self.assertIn("Recent evidence metadata", source)
        self.assertIn("Open owner review queue", source)
        self.assertIn("role execution remains a separate, disabled control", source)
        self.assertNotIn("Enable monitoring", source)
        self.assertNotIn("Disable monitoring", source)
        self.assertNotIn("Execute action", source)

        admin_source = get_template("questlog_web/admin.html").template.source
        self.assertIn('/admin/platform-monitoring/', admin_source)

    def test_owner_enrollment_has_a_guarded_admin_path(self):
        denied = get_template("questlog_web/operations_access_required.html")
        self.assertIn("One-time server enrollment", denied.template.source)
        self.assertIn("ENROLL-OPERATIONS-OWNER-", denied.template.source)
        script = (
            Path(__file__).resolve().parents[1]
            / "deploy" / "bin" / "enroll-questlog-operations-owner"
        ).read_text(encoding="utf-8")
        self.assertIn("validate_warden_operations_owner --candidate-id", script)
        self.assertIn("secrets-before-operations-owner-", script)
        self.assertIn("Operations Center owner enrollment rolled back", script)
        self.assertNotIn("WARDEN_ROLE_EXECUTION_AVAILABLE=true", script)

    @patch("app.questlog_web.views_operations.load_master_key")
    @patch("app.questlog_web.views_operations.get_engine")
    def test_empty_access_queue_does_not_require_an_encryption_key(
        self, get_engine, load_master_key
    ):
        connection = get_engine.return_value.connect.return_value.__enter__.return_value
        connection.execute.return_value.scalar.side_effect = [3]
        connection.execute.return_value.mappings.return_value.all.return_value = []
        snapshot = _access_request_snapshot()
        self.assertTrue(snapshot["installed"])
        self.assertEqual(snapshot["pending"], ())
        self.assertIsNone(snapshot["storage_error"])
        load_master_key.assert_not_called()

    def test_production_approval_preparation_is_explicit_and_fail_closed(self):
        script = (
            Path(__file__).resolve().parents[1]
            / "deploy" / "bin" / "prepare-questlog-production-approvals"
        ).read_text(encoding="utf-8")
        self.assertIn("PREPARE-PRODUCTION-APPROVALS-", script)
        self.assertIn("validate_warden_production_approvals", script)
        self.assertIn("Production approval configuration rolled back", script)
        self.assertIn("WARDEN_WEBAUTHN_APPROVALS_AVAILABLE=true", script)
        self.assertNotIn("WARDEN_ACCESS_REQUESTS_AVAILABLE=true", script)
        self.assertNotIn("WARDEN_ROLE_EXECUTION_AVAILABLE=true", script)

        validator = (
            Path(__file__).resolve().parent
            / "management" / "commands"
            / "validate_warden_production_approvals.py"
        ).read_text(encoding="utf-8")
        schema = (
            Path(__file__).resolve().parent / "warden" / "schema.py"
        ).read_text(encoding="utf-8")
        for table in (
            "warden_webauthn_credentials",
            "warden_webauthn_challenges",
            "warden_receipts",
            "warden_access_requests",
        ):
            self.assertIn(f"CREATE TABLE IF NOT EXISTS {table}", schema)
            self.assertIn(f"'{table}'", validator)
        self.assertNotIn("warden_approval_receipts", validator)
