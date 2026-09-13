import base64
import os
import unittest
from unittest.mock import patch

from app.warden.capture import capture_catalog_event, try_capture_catalog_event


class ShadowCaptureTests(unittest.TestCase):
    def test_disabled_capture_never_loads_key_or_database(self):
        with patch.dict(os.environ, {}, clear=True):
            with patch("app.warden.capture.get_engine") as engine:
                result = capture_catalog_event(
                    event_type="identity.authentication.failed",
                    source="questlog.web",
                    occurred_at_ms=1_000,
                    observed_at_ms=1_000,
                    outcome="failure",
                    attributes={"method": "password", "failure_reason": "invalid"},
                )
                self.assertEqual(result.status, "disabled")
                engine.assert_not_called()

    def test_enabled_capture_requires_explicit_environment_and_key(self):
        with patch.dict(os.environ, {"WARDEN_OBSERVABILITY_CAPTURE_ENABLED": "true"}, clear=True):
            result = try_capture_catalog_event(
                event_type="identity.authentication.failed",
                source="questlog.web",
                occurred_at_ms=1_000,
                observed_at_ms=1_000,
                outcome="failure",
                attributes={"method": "password", "failure_reason": "invalid"},
            )
            self.assertEqual(result.status, "failed")
            self.assertEqual(result.reason_code, "capture-failed")

    def test_capture_adapter_does_not_accept_password_argument(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(TypeError):
                capture_catalog_event(
                    event_type="identity.authentication.failed",
                    source="questlog.web",
                    occurred_at_ms=1_000,
                    observed_at_ms=1_000,
                    outcome="failure",
                    attributes={"method": "password", "failure_reason": "invalid"},
                    password="must-not-be-accepted",
                )

    @patch("app.warden.capture.run_platform_observer")
    @patch("app.warden.capture.persist_observation")
    @patch("app.warden.capture.get_engine")
    def test_enabled_security_capture_triggers_only_security_observer(
        self, engine, persist, run_observer
    ):
        run_observer.return_value.created_case_ids = ("case:1",)
        environment = {
            "WARDEN_OBSERVABILITY_CAPTURE_ENABLED": "true",
            "WARDEN_PLATFORM_OBSERVERS_AVAILABLE": "true",
            "WARDEN_OBSERVABILITY_ENVIRONMENT": "test",
            "WARDEN_OBSERVABILITY_HMAC_KEY_B64": base64.b64encode(b"k" * 32).decode(),
        }
        with patch.dict(os.environ, environment, clear=True):
            result = capture_catalog_event(
                event_type="identity.authentication.failed",
                source="questlog.web",
                occurred_at_ms=1_000,
                observed_at_ms=1_001,
                outcome="failure",
                subject_type="account",
                subject_id="account@example.com",
                attributes={"method": "password", "failure_reason": "invalid"},
            )
        self.assertEqual(result.status, "captured")
        self.assertEqual(result.review_case_count, 1)
        persist.assert_called_once()
        self.assertEqual(run_observer.call_args.kwargs["lane"].value, "security")

    @patch("app.warden.capture.run_platform_observer", side_effect=RuntimeError)
    @patch("app.warden.capture.persist_observation")
    @patch("app.warden.capture.get_engine")
    def test_observer_failure_never_changes_capture_outcome(
        self, engine, persist, run_observer
    ):
        environment = {
            "WARDEN_OBSERVABILITY_CAPTURE_ENABLED": "true",
            "WARDEN_PLATFORM_OBSERVERS_AVAILABLE": "true",
            "WARDEN_OBSERVABILITY_ENVIRONMENT": "test",
            "WARDEN_OBSERVABILITY_HMAC_KEY_B64": base64.b64encode(b"k" * 32).decode(),
        }
        with patch.dict(os.environ, environment, clear=True):
            result = capture_catalog_event(
                event_type="identity.authentication.failed",
                source="questlog.web",
                occurred_at_ms=1_000,
                observed_at_ms=1_001,
                outcome="failure",
                attributes={"method": "password", "failure_reason": "invalid"},
            )
        self.assertEqual(result.status, "captured")
        self.assertEqual(result.reason_code, "observer-evaluation-failed")
        persist.assert_called_once()

    @patch("app.warden.capture.run_platform_observer")
    @patch("app.warden.capture.persist_observation")
    @patch("app.warden.capture.get_engine")
    def test_non_rule_traffic_event_does_not_awaken_observer(
        self, engine, persist, run_observer
    ):
        environment = {
            "WARDEN_OBSERVABILITY_CAPTURE_ENABLED": "true",
            "WARDEN_PLATFORM_OBSERVERS_AVAILABLE": "true",
            "WARDEN_OBSERVABILITY_ENVIRONMENT": "test",
            "WARDEN_OBSERVABILITY_HMAC_KEY_B64": base64.b64encode(b"k" * 32).decode(),
        }
        with patch.dict(os.environ, environment, clear=True):
            result = capture_catalog_event(
                event_type="traffic.request.completed",
                source="questlog.web",
                occurred_at_ms=1_000,
                observed_at_ms=1_001,
                outcome="success",
                attributes={
                    "route_name": "home",
                    "status_class": "2xx",
                    "duration_bucket": "under-250ms",
                    "sample_percent": 10,
                },
            )
        self.assertEqual(result.status, "captured")
        persist.assert_called_once()
        run_observer.assert_not_called()
