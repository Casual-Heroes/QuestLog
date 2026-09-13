"""Exercise the encrypted Warden queue against the configured database."""

import secrets
import time

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_engine
from app.warden import (
    claim_next_job,
    complete_job,
    enqueue_job,
    job_status,
    load_job_result,
)


class Command(BaseCommand):
    help = "Run a self-cleaning encrypted queue integration test."

    def handle(self, *args, **options):
        suffix = secrets.token_hex(8)
        job_id = "job-integration-" + suffix
        request_id = "request-integration-" + suffix
        invocation_id = "inv-integration-" + suffix
        partition = secrets.token_hex(32)
        master_key = secrets.token_bytes(32)
        human = "human:integration-test"
        worker = "worker:integration-test"
        now = int(time.time())
        engine = get_engine()
        try:
            with engine.begin() as connection:
                pending = connection.execute(text("""
                    SELECT COUNT(*) FROM warden_agent_jobs j
                    JOIN warden_agent_job_state_events s ON s.id=(
                      SELECT MAX(latest.id) FROM warden_agent_job_state_events latest
                      WHERE latest.job_id=j.job_id
                    ) WHERE s.state IN ('queued','running')
                """)).scalar()
                if pending:
                    raise CommandError("Refusing queue test while real jobs are pending")
                enqueue_job(
                    connection, job_id=job_id, request_id=request_id,
                    invocation_id=invocation_id, human_actor_id=human,
                    isolation_partition=partition,
                    idempotency_key=secrets.token_hex(32),
                    payload={"test": True, "secret": "partition-only"},
                    master_key=master_key, queued_at=now, expires_at=now + 600,
                )
            with engine.begin() as connection:
                claimed = claim_next_job(
                    connection, worker_id=worker, master_key=master_key,
                    now=now + 1,
                )
                if not claimed or claimed.job_id != job_id:
                    raise CommandError("Queue did not claim the expected job")
                if claimed.payload.get("secret") != "partition-only":
                    raise CommandError("Encrypted queue payload was not restored")
            with engine.begin() as connection:
                complete_job(
                    connection, claimed=claimed,
                    result={"answer": "isolated test result"},
                    master_key=master_key, provider_response_id="test-response",
                    model_version="test-model", completed_at=now + 2,
                )
            with engine.connect() as connection:
                if job_status(
                    connection, job_id=job_id, human_actor_id=human,
                    isolation_partition=partition,
                ) != "completed":
                    raise CommandError("Queue did not record completion")
                result = load_job_result(
                    connection, job_id=job_id, human_actor_id=human,
                    isolation_partition=partition, master_key=master_key,
                )
                if result != {"answer": "isolated test result"}:
                    raise CommandError("Queue result did not decrypt correctly")
                if load_job_result(
                    connection, job_id=job_id, human_actor_id="human:other",
                    isolation_partition=partition, master_key=master_key,
                ) is not None:
                    raise CommandError("Cross-user result access was not denied")
            self.stdout.write(self.style.SUCCESS(
                "Encrypted MariaDB queue, lease, completion, and owner isolation passed"
            ))
        finally:
            with engine.begin() as connection:
                connection.execute(text(
                    "DELETE FROM warden_agent_job_results WHERE job_id=:job"
                ), {"job": job_id})
                connection.execute(text(
                    "DELETE FROM warden_agent_job_state_events WHERE job_id=:job"
                ), {"job": job_id})
                connection.execute(text(
                    "DELETE FROM warden_agent_jobs WHERE job_id=:job"
                ), {"job": job_id})
