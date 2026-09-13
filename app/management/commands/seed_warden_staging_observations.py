"""Seed validated synthetic events and prove observer dry-run behavior."""

from __future__ import annotations

import base64
import os
import time

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from app.db import get_engine
from app.staging_validation import validate_staging_environment
from app.warden.observability import ObservabilityLane, persist_observation
from app.warden.platform_observers import run_platform_observer
from app.warden.staging_fixtures import build_staging_fixture_scenario


CONFIRMATION = "SYNTHETIC-STAGING-ONLY"
LANES = (
    ObservabilityLane.TRAFFIC,
    ObservabilityLane.SECURITY,
    ObservabilityLane.RELIABILITY,
)


class Command(BaseCommand):
    help = (
        "Write catalog-approved synthetic staging observations and verify the "
        "three platform observers in dry-run mode."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--lane",
            choices=("all", "traffic", "security", "reliability"),
            default="all",
        )
        parser.add_argument("--confirm", required=True)

    def handle(self, *args, **options):
        if options["confirm"] != CONFIRMATION:
            raise CommandError(f"confirmation must exactly equal {CONFIRMATION}")
        validation = validate_staging_environment(settings)
        if validation["environment"] != "staging":
            raise CommandError("synthetic observations require isolated staging")
        privacy_key = self._privacy_key()
        selected_lanes = (
            LANES if options["lane"] == "all"
            else (ObservabilityLane(options["lane"]),)
        )
        now_ms = int(time.time() * 1_000)
        previous_capture = os.environ.get("WARDEN_OBSERVABILITY_CAPTURE_ENABLED")
        results = []
        try:
            os.environ["WARDEN_OBSERVABILITY_CAPTURE_ENABLED"] = "true"
            with get_engine().begin() as connection:
                for lane in selected_lanes:
                    scenario = build_staging_fixture_scenario(
                        lane, now_ms=now_ms, privacy_key=privacy_key
                    )
                    for observation in scenario.observations:
                        persist_observation(connection, observation)
                    result = run_platform_observer(
                        connection, lane=lane, now_ms=now_ms, dry_run=True
                    )
                    if result.candidate_count < 1:
                        raise CommandError(
                            f"{lane.value} fixture did not produce a review candidate"
                        )
                    results.append((scenario, result))
        finally:
            if previous_capture is None:
                os.environ.pop("WARDEN_OBSERVABILITY_CAPTURE_ENABLED", None)
            else:
                os.environ["WARDEN_OBSERVABILITY_CAPTURE_ENABLED"] = previous_capture
        for scenario, result in results:
            self.stdout.write(self.style.SUCCESS(
                f"{scenario.lane.value}: wrote {len(scenario.observations)} "
                f"synthetic events; dry run evaluated "
                f"{result.evaluated_event_count}; found "
                f"{result.candidate_count}; created 0 cases"
            ))
        self.stdout.write(
            "Live capture, platform observers, AI, and automated actions remain disabled."
        )

    @staticmethod
    def _privacy_key() -> bytes:
        encoded = os.environ.get("WARDEN_OBSERVABILITY_HMAC_KEY_B64", "").strip()
        try:
            key = base64.b64decode(encoded.encode("ascii"), validate=True)
        except (ValueError, UnicodeEncodeError) as error:
            raise CommandError("staging observability HMAC key is invalid") from error
        if len(key) < 32:
            raise CommandError("staging observability HMAC key is invalid")
        return key
