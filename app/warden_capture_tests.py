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
