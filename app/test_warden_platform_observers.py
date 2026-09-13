"""Regression tests for isolated deterministic platform observers."""

import os
import unittest
from unittest.mock import patch

from app.warden import WardenContractError
from app.warden.observability import ObservabilityLane
from app.warden.platform_observers import (
    INITIAL_PLATFORM_OBSERVERS,
    evaluate_lane_rows,
    initial_platform_lane,
    run_platform_observer,
)


class _Rows:
    def __init__(self, rows):
        self.rows = rows

    def mappings(self):
        return self

    def all(self):
        return self.rows


class _WriteResult:
    rowcount = 1


class _ReadOnlyConnection:
    def __init__(self, rows=()):
        self.rows = rows
        self.calls = []

    def execute(self, statement, parameters=None):
        self.calls.append((str(statement), dict(parameters or {})))
        if str(statement).lstrip().lower().startswith("select"):
            return _Rows(self.rows)
        return _WriteResult()


def _failed_login(index, subject="entity-hmac:account-a"):
    return {
        "event_id": f"event:{index}",
        "event_type": "identity.authentication.failed",
        "observed_at_ms": 10_000 + index,
        "actor_id": None,
        "subject_id": subject,
        "request_id": None,
    }


class PlatformObserverTests(unittest.TestCase):
    def test_first_phase_has_three_separate_observers(self):
        self.assertEqual(set(INITIAL_PLATFORM_OBSERVERS), {
            ObservabilityLane.TRAFFIC,
            ObservabilityLane.SECURITY,
            ObservabilityLane.RELIABILITY,
        })
        self.assertEqual(len(set(INITIAL_PLATFORM_OBSERVERS.values())), 3)

    def test_unapproved_lane_is_rejected(self):
        with self.assertRaisesRegex(WardenContractError, "not approved"):
            initial_platform_lane(ObservabilityLane.INTEGRATION)

    def test_five_logins_for_one_subject_create_review_only_candidate(self):
        candidates = evaluate_lane_rows(
            [_failed_login(index) for index in range(5)],
            lane=ObservabilityLane.SECURITY,
            now_ms=20_000,
        )
        matching = [
            item for item in candidates
            if item.rule_id == "security.failed-login-five"
        ]
        self.assertEqual(len(matching), 1)
        self.assertEqual(matching[0].observed_count, 5)
        self.assertTrue(matching[0].requires_human_decision)

    def test_accounts_and_missing_subjects_never_combine(self):
        rows = [
            _failed_login(index, "entity-hmac:account-a" if index < 3 else "")
            for index in range(6)
        ]
        candidates = evaluate_lane_rows(
            rows, lane=ObservabilityLane.SECURITY, now_ms=20_000
        )
        self.assertFalse(any(
            item.rule_id == "security.failed-login-five" for item in candidates
        ))

    def test_dry_run_reads_only_the_lane_specific_view(self):
        connection = _ReadOnlyConnection([_failed_login(index) for index in range(5)])
        result = run_platform_observer(
            connection,
            lane="security",
            now_ms=20_000,
            dry_run=True,
        )
        self.assertEqual(result.candidate_count, 1)
        self.assertEqual(result.created_case_ids, ())
        sql = "\n".join(call[0].lower() for call in connection.calls)
        self.assertIn("from warden_observer_security_events", sql)
        self.assertNotIn("warden_observer_traffic_events", sql)
        self.assertNotIn("warden_observer_reliability_events", sql)
        self.assertNotIn("attributes_json", sql)

    def test_case_creation_defaults_to_disabled_before_database_access(self):
        connection = _ReadOnlyConnection()
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(WardenContractError, "disabled"):
                run_platform_observer(
                    connection,
                    lane="security",
                    now_ms=20_000,
                )
        self.assertEqual(connection.calls, [])

    def test_enabled_observer_can_only_open_review_case_records(self):
        connection = _ReadOnlyConnection([_failed_login(index) for index in range(5)])
        with patch.dict(
            os.environ, {"WARDEN_PLATFORM_OBSERVERS_AVAILABLE": "true"}, clear=True
        ):
            result = run_platform_observer(
                connection,
                lane="security",
                now_ms=20_000,
            )
        self.assertEqual(len(result.created_case_ids), 1)
        sql = "\n".join(call[0].lower() for call in connection.calls)
        self.assertIn("insert ignore into warden_review_case_open_keys", sql)
        self.assertIn("insert into warden_review_cases", sql)
        self.assertIn("'open'", sql)
        self.assertIn("null,null", sql.replace("\n", "").replace(" ", ""))
        self.assertNotIn("update ", sql)
        self.assertNotIn("delete ", sql)
