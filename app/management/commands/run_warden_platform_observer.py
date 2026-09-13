"""Run one isolated deterministic Warden platform observer."""

from __future__ import annotations

import time

from django.core.management.base import BaseCommand, CommandError

from app.db import get_engine
from app.warden import WardenContractError
from app.warden.platform_observers import run_platform_observer


class Command(BaseCommand):
    help = (
        "Evaluate one approved Warden event lane and create review cases only. "
        "No model or automated response is available."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--lane", required=True, choices=("traffic", "security", "reliability")
        )
        parser.add_argument("--dry-run", action="store_true")

    def handle(self, *args, **options):
        try:
            with get_engine().begin() as connection:
                result = run_platform_observer(
                    connection,
                    lane=options["lane"],
                    now_ms=int(time.time() * 1_000),
                    dry_run=bool(options["dry_run"]),
                )
        except WardenContractError as error:
            raise CommandError(str(error)) from error
        mode = "dry run" if result.dry_run else "review-only capture"
        self.stdout.write(self.style.SUCCESS(
            f"{result.observer_id}: {mode}; "
            f"evaluated {result.evaluated_event_count} events; "
            f"found {result.candidate_count} candidates; "
            f"created {len(result.created_case_ids)} cases"
        ))
