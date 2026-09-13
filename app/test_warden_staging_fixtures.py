import unittest

from app.warden.observability import ObservabilityLane
from app.warden.platform_observers import evaluate_lane_rows
from app.warden.staging_fixtures import (
    SYNTHETIC_SOURCE,
    build_staging_fixture_scenario,
)


class WardenStagingFixtureTests(unittest.TestCase):
    def test_each_fixture_reaches_only_its_approved_lane_threshold(self):
        expected_counts = {
            ObservabilityLane.TRAFFIC: 10,
            ObservabilityLane.SECURITY: 5,
            ObservabilityLane.RELIABILITY: 3,
        }
        for lane, expected_count in expected_counts.items():
            with self.subTest(lane=lane.value):
                scenario = build_staging_fixture_scenario(
                    lane,
                    now_ms=1_000_000,
                    privacy_key=b"k" * 32,
                    run_id=f"fixture:{lane.value}",
                )
                self.assertEqual(len(scenario.observations), expected_count)
                rows = []
                for observation in scenario.observations:
                    event = observation.event
                    self.assertEqual(event.environment, "staging")
                    self.assertEqual(event.source, SYNTHETIC_SOURCE)
                    self.assertIs(observation.lane, lane)
                    rows.append({
                        "event_id": event.event_id,
                        "event_type": event.event_type,
                        "observed_at_ms": event.observed_at_ms,
                        "actor_id": event.actor_id,
                        "subject_id": event.subject_id,
                        "request_id": event.request_id,
                    })
                candidates = evaluate_lane_rows(rows, lane=lane, now_ms=1_000_000)
                self.assertEqual(len(candidates), 1)
                self.assertTrue(candidates[0].requires_human_decision)

    def test_unapproved_lane_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "not approved"):
            build_staging_fixture_scenario(
                ObservabilityLane.INTEGRATION,
                now_ms=1_000_000,
                privacy_key=b"k" * 32,
            )


if __name__ == "__main__":
    unittest.main()
