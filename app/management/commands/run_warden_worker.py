"""Run the bounded Warden product-agent queue worker."""

from __future__ import annotations

import os
import socket
import time

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine
from app.warden import (
    claim_next_job,
    complete_job,
    current_agent_state,
    fail_job,
    fail_usage_reservation,
    load_master_key,
    process_claimed_job,
    require_agent_enabled,
    validate_current_game_preflight,
    complete_usage_reservation,
)


class Command(BaseCommand):
    help = "Process human-requested Warden jobs. No event scanning is performed."

    def add_arguments(self, parser):
        parser.add_argument("--once", action="store_true")
        parser.add_argument("--poll-seconds", type=float, default=1.0)

    def handle(self, *args, **options):
        poll_seconds = max(0.25, min(float(options["poll_seconds"]), 10.0))
        worker_id = "worker:" + socket.gethostname()[:80] + ":" + str(os.getpid())
        master_key = load_master_key()
        while True:
            claimed = None
            with get_engine().begin() as connection:
                claimed = claim_next_job(
                    connection, worker_id=worker_id, master_key=master_key,
                    now=int(time.time()),
                )
            if claimed:
                try:
                    with get_engine().connect() as connection:
                        definition = require_agent_enabled(
                            connection, str(claimed.payload.get("agent_id") or "")
                        )
                        agent_state = current_agent_state(connection, definition)
                        validate_current_game_preflight(connection, claimed.payload)
                    result = process_claimed_job(
                        claimed, agent_state=agent_state, now=int(time.time())
                    )
                    with get_engine().begin() as connection:
                        require_agent_enabled(
                            connection, str(claimed.payload.get("agent_id") or "")
                        )
                        complete_job(
                            connection, claimed=claimed, result=result,
                            master_key=master_key,
                            provider_response_id=result["provider_response_id"],
                            model_version=result["model_version"],
                            completed_at=int(time.time()),
                        )
                        reservation_id = connection.execute(text("""
                            SELECT reservation_id FROM warden_agent_usage_reservations
                            WHERE job_id=:job LIMIT 1
                        """), {"job": claimed.job_id}).scalar()
                        if not reservation_id:
                            raise RuntimeError("Paid usage reservation is missing")
                        complete_usage_reservation(
                            connection, reservation_id=str(reservation_id),
                            actual_input_tokens=int(result.get("input_tokens") or 0),
                            actual_output_tokens=int(result.get("output_tokens") or 0),
                            now=int(time.time()),
                        )
                    self.stdout.write("Completed " + claimed.job_id)
                except Exception as error:
                    with get_engine().begin() as connection:
                        fail_job(
                            connection, claimed=claimed,
                            reason=type(error).__name__, failed_at=int(time.time()),
                        )
                        fail_usage_reservation(
                            connection, job_id=claimed.job_id, now=int(time.time())
                        )
                    self.stderr.write("Failed " + claimed.job_id + ": " + type(error).__name__)
            if options["once"]:
                return
            if not claimed:
                time.sleep(poll_seconds)
