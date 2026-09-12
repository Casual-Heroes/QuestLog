"""MariaDB-backed isolated Warden job queue."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Mapping

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .contracts import WardenContractError
from .encryption import EncryptedEnvelope, decrypt_payload, encrypt_payload


@dataclass(frozen=True)
class ClaimedJob:
    job_id: str
    request_id: str
    invocation_id: str
    human_actor_id: str
    isolation_partition: str
    payload: Mapping[str, Any]
    worker_id: str
    lease_expires_at: int
    expires_at: int


def job_idempotency_key(
    *, human_actor_id: str, invocation_id: str, client_request_id: str
) -> str:
    value = "|".join((human_actor_id, invocation_id, client_request_id))
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def enqueue_job(
    connection,
    *,
    job_id: str,
    request_id: str,
    invocation_id: str,
    human_actor_id: str,
    isolation_partition: str,
    idempotency_key: str,
    payload: Mapping[str, Any],
    master_key: bytes,
    queued_at: int,
    expires_at: int,
) -> str:
    if not human_actor_id.startswith("human:"):
        raise WardenContractError("only a human-requested job may enter this queue")
    if expires_at <= queued_at:
        raise WardenContractError("job expiration must follow queue time")
    encrypted = encrypt_payload(
        payload, isolation_partition=isolation_partition, master_key=master_key
    )
    try:
        connection.execute(text("""
            INSERT INTO warden_agent_jobs
              (job_id,request_id,invocation_id,human_actor_id,isolation_partition,
               idempotency_key,encrypted_payload,encryption_key_id,payload_digest,
               queued_at,expires_at)
            VALUES
              (:job,:request,:invocation,:human,:partition,:idempotency,:payload,
               :key_id,:digest,:queued,:expires)
        """), {
            "job": job_id,
            "request": request_id,
            "invocation": invocation_id,
            "human": human_actor_id,
            "partition": isolation_partition,
            "idempotency": idempotency_key,
            "payload": encrypted.ciphertext,
            "key_id": encrypted.key_id,
            "digest": encrypted.plaintext_digest,
            "queued": queued_at,
            "expires": expires_at,
        })
        connection.execute(text("""
            INSERT INTO warden_agent_job_state_events
              (job_id,state,worker_id,lease_expires_at,reason,created_at)
            VALUES (:job,'queued',NULL,NULL,'human request accepted',:created)
        """), {"job": job_id, "created": queued_at})
        return job_id
    except IntegrityError:
        existing = connection.execute(text("""
            SELECT job_id FROM warden_agent_jobs
            WHERE idempotency_key=:idempotency LIMIT 1
        """), {"idempotency": idempotency_key}).scalar()
        if existing:
            return str(existing)
        raise


def claim_next_job(
    connection,
    *,
    worker_id: str,
    master_key: bytes,
    now: int,
    lease_seconds: int = 120,
) -> ClaimedJob | None:
    if not worker_id.startswith("worker:"):
        raise WardenContractError("worker_id is invalid")
    if not 30 <= lease_seconds <= 600:
        raise WardenContractError("job lease must be between 30 and 600 seconds")
    row = connection.execute(text("""
        SELECT j.*, state.state, state.lease_expires_at
        FROM warden_agent_jobs j
        JOIN warden_agent_job_state_events state ON state.id=(
            SELECT MAX(latest.id) FROM warden_agent_job_state_events latest
            WHERE latest.job_id=j.job_id
        )
        WHERE j.expires_at >= :now
          AND (
            state.state='queued'
            OR (state.state='running' AND state.lease_expires_at < :now)
          )
        ORDER BY j.queued_at,j.id
        LIMIT 1
        FOR UPDATE SKIP LOCKED
    """), {"now": now}).mappings().first()
    if not row:
        return None
    lease_expires_at = now + lease_seconds
    reason = "claimed by worker" if row["state"] == "queued" else "expired lease reclaimed"
    connection.execute(text("""
        INSERT INTO warden_agent_job_state_events
          (job_id,state,worker_id,lease_expires_at,reason,created_at)
        VALUES (:job,'running',:worker,:lease,:reason,:created)
    """), {
        "job": row["job_id"], "worker": worker_id,
        "lease": lease_expires_at, "reason": reason, "created": now,
    })
    payload = decrypt_payload(
        EncryptedEnvelope(
            ciphertext=bytes(row["encrypted_payload"]),
            key_id=row["encryption_key_id"],
            plaintext_digest=row["payload_digest"],
        ),
        isolation_partition=row["isolation_partition"],
        master_key=master_key,
    )
    return ClaimedJob(
        job_id=row["job_id"], request_id=row["request_id"],
        invocation_id=row["invocation_id"], human_actor_id=row["human_actor_id"],
        isolation_partition=row["isolation_partition"], payload=payload,
        worker_id=worker_id, lease_expires_at=lease_expires_at,
        expires_at=int(row["expires_at"]),
    )


def complete_job(
    connection,
    *,
    claimed: ClaimedJob,
    result: Mapping[str, Any],
    master_key: bytes,
    provider_response_id: str,
    model_version: str,
    completed_at: int,
) -> None:
    if completed_at > claimed.lease_expires_at:
        raise WardenContractError("job lease expired before completion")
    encrypted = encrypt_payload(
        result,
        isolation_partition=claimed.isolation_partition,
        master_key=master_key,
    )
    connection.execute(text("""
        INSERT INTO warden_agent_job_results
          (job_id,isolation_partition,encrypted_result,encryption_key_id,
           result_digest,provider_response_id,model_version,created_at)
        VALUES (:job,:partition,:result,:key_id,:digest,:provider,:model,:created)
    """), {
        "job": claimed.job_id, "partition": claimed.isolation_partition,
        "result": encrypted.ciphertext, "key_id": encrypted.key_id,
        "digest": encrypted.plaintext_digest, "provider": provider_response_id,
        "model": model_version, "created": completed_at,
    })
    connection.execute(text("""
        INSERT INTO warden_agent_job_state_events
          (job_id,state,worker_id,lease_expires_at,reason,created_at)
        VALUES (:job,'completed',:worker,NULL,'grounded answer stored',:created)
    """), {
        "job": claimed.job_id, "worker": claimed.worker_id, "created": completed_at,
    })


def fail_job(connection, *, claimed: ClaimedJob, reason: str, failed_at: int) -> None:
    connection.execute(text("""
        INSERT INTO warden_agent_job_state_events
          (job_id,state,worker_id,lease_expires_at,reason,created_at)
        VALUES (:job,'failed',:worker,NULL,:reason,:created)
    """), {
        "job": claimed.job_id, "worker": claimed.worker_id,
        "reason": str(reason)[:500], "created": failed_at,
    })


def load_job_result(
    connection,
    *,
    job_id: str,
    human_actor_id: str,
    isolation_partition: str,
    master_key: bytes,
) -> dict[str, Any] | None:
    row = connection.execute(text("""
        SELECT result.encrypted_result,result.encryption_key_id,result.result_digest
        FROM warden_agent_jobs job
        JOIN warden_agent_job_results result ON result.job_id=job.job_id
        WHERE job.job_id=:job AND job.human_actor_id=:human
          AND job.isolation_partition=:partition
          AND result.isolation_partition=:partition
        LIMIT 1
    """), {
        "job": job_id, "human": human_actor_id, "partition": isolation_partition,
    }).mappings().first()
    if not row:
        return None
    return decrypt_payload(
        EncryptedEnvelope(
            ciphertext=bytes(row["encrypted_result"]),
            key_id=row["encryption_key_id"],
            plaintext_digest=row["result_digest"],
        ),
        isolation_partition=isolation_partition,
        master_key=master_key,
    )


def job_status(
    connection, *, job_id: str, human_actor_id: str, isolation_partition: str
) -> str | None:
    return connection.execute(text("""
        SELECT state.state FROM warden_agent_jobs job
        JOIN warden_agent_job_state_events state ON state.id=(
            SELECT MAX(latest.id) FROM warden_agent_job_state_events latest
            WHERE latest.job_id=job.job_id
        )
        WHERE job.job_id=:job AND job.human_actor_id=:human
          AND job.isolation_partition=:partition
        LIMIT 1
    """), {
        "job": job_id, "human": human_actor_id, "partition": isolation_partition,
    }).scalar()
