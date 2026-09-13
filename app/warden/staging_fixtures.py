"""Synthetic, staging-only observability scenarios for acceptance testing."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from .monitoring_catalog import build_catalog_observation
from .observability import ObservationEnvelope, ObservabilityLane


SYNTHETIC_SOURCE = "system.staging-fixture"


@dataclass(frozen=True)
class StagingFixtureScenario:
    run_id: str
    lane: ObservabilityLane
    observations: tuple[ObservationEnvelope, ...]


def build_staging_fixture_scenario(
    lane: str | ObservabilityLane,
    *,
    now_ms: int,
    privacy_key: bytes,
    run_id: str | None = None,
) -> StagingFixtureScenario:
    """Build the minimum fake event set that reaches one reviewed threshold."""
    approved_lane = lane if isinstance(lane, ObservabilityLane) else ObservabilityLane(lane)
    if approved_lane not in {
        ObservabilityLane.TRAFFIC,
        ObservabilityLane.SECURITY,
        ObservabilityLane.RELIABILITY,
    }:
        raise ValueError("staging fixture lane is not approved")
    fixture_run = run_id or f"fixture:{uuid.uuid4().hex}"
    common = {
        "source": SYNTHETIC_SOURCE,
        "environment": "staging",
        "actor_type": "system",
        "actor_id": "system:staging-fixture",
        "outcome": "failure",
        "reason_code": "synthetic-acceptance-test",
    }
    definitions = {
        ObservabilityLane.TRAFFIC: (
            "traffic.route.server-error",
            10,
            {"route_name": "synthetic.health", "status_code": 500},
            "system:staging-web",
        ),
        ObservabilityLane.SECURITY: (
            "identity.authentication.failed",
            5,
            {"method": "synthetic", "failure_reason": "fixture"},
            fixture_run,
        ),
        ObservabilityLane.RELIABILITY: (
            "operations.worker.failed",
            3,
            {
                "worker_name": "synthetic-worker",
                "error_fingerprint": "0" * 64,
            },
            "system:staging-worker",
        ),
    }
    event_type, count, attributes, subject_id = definitions[approved_lane]
    observations = []
    for index in range(count):
        observed_at_ms = now_ms - ((count - index - 1) * 1_000)
        observations.append(build_catalog_observation(
            event_type=event_type,
            privacy_key=privacy_key,
            attributes=attributes,
            event_id=f"event:synthetic:{uuid.uuid4().hex}",
            occurred_at_ms=observed_at_ms,
            observed_at_ms=observed_at_ms,
            subject_type="synthetic-fixture",
            subject_id=subject_id,
            request_id=fixture_run,
            **common,
        ))
    return StagingFixtureScenario(
        run_id=fixture_run,
        lane=approved_lane,
        observations=tuple(observations),
    )
