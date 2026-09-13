"""Atomic quota and spend reservations for paid agent requests."""

from __future__ import annotations

import math
import secrets
from dataclasses import dataclass

from sqlalchemy import text

from .access import MAXIMUM_CONCURRENT_JOBS, load_active_entitlement
from .contracts import WardenContractError


@dataclass(frozen=True)
class UsageReservation:
    reservation_id: str
    reserved_input_tokens: int
    reserved_output_tokens: int
    reserved_cost_micros: int


def estimate_input_tokens(payload_bytes: int) -> int:
    if payload_bytes < 0:
        raise WardenContractError("payload size cannot be negative")
    return max(1, payload_bytes)


def reserve_agent_usage(
    connection, *, human_actor_id: str, agent_id: str, model: str,
    idempotency_key: str, payload_bytes: int, maximum_output_tokens: int,
    now: int,
) -> UsageReservation:
    entitlement = load_active_entitlement(
        connection, human_actor_id=human_actor_id, now=now
    )
    if agent_id not in entitlement.agent_ids:
        raise WardenContractError("paid plan does not include this agent")
    existing = connection.execute(text("""
        SELECT reservation_id,reserved_input_tokens,reserved_output_tokens,
               reserved_cost_micros
        FROM warden_agent_usage_reservations
        WHERE idempotency_key=:key AND human_actor_id=:human LIMIT 1
    """), {"key": idempotency_key, "human": human_actor_id}).mappings().first()
    if existing:
        return UsageReservation(
            existing["reservation_id"], int(existing["reserved_input_tokens"]),
            int(existing["reserved_output_tokens"]),
            int(existing["reserved_cost_micros"]),
        )
    concurrent = connection.execute(text("""
        SELECT COUNT(*) FROM warden_agent_jobs job
        JOIN warden_agent_job_state_events state ON state.id=(
          SELECT MAX(latest.id) FROM warden_agent_job_state_events latest
          WHERE latest.job_id=job.job_id
        )
        WHERE job.human_actor_id=:human AND state.state IN ('queued','running')
    """), {"human": human_actor_id}).scalar()
    if int(concurrent or 0) >= MAXIMUM_CONCURRENT_JOBS:
        raise WardenContractError("Too many agent requests are already running")
    rate = connection.execute(text("""
        SELECT input_micros_per_million,output_micros_per_million
        FROM warden_model_rates
        WHERE model=:model AND state='approved'
        ORDER BY effective_at DESC,id DESC LIMIT 1
        FOR UPDATE
    """), {"model": model}).mappings().first()
    if not rate:
        raise WardenContractError("model pricing is not approved")
    input_tokens = estimate_input_tokens(payload_bytes)
    output_tokens = int(maximum_output_tokens)
    reserved_cost = math.ceil(
        (
            input_tokens * int(rate["input_micros_per_million"])
            + output_tokens * int(rate["output_micros_per_million"])
        ) / 1_000_000
    )
    used = connection.execute(text("""
        SELECT COUNT(*) AS requests,
               COALESCE(SUM(CASE WHEN state='completed' THEN actual_input_tokens ELSE reserved_input_tokens END),0) AS input_tokens,
               COALESCE(SUM(CASE WHEN state='completed' THEN actual_output_tokens ELSE reserved_output_tokens END),0) AS output_tokens,
               COALESCE(SUM(CASE WHEN state='completed' THEN actual_cost_micros ELSE reserved_cost_micros END),0) AS cost_micros
        FROM warden_agent_usage_reservations
        WHERE entitlement_id=:entitlement AND state IN ('reserved','completed','failed')
    """), {"entitlement": entitlement.entitlement_id}).mappings().one()
    if int(used["requests"]) + 1 > entitlement.request_limit:
        raise WardenContractError("agent request allowance is exhausted")
    if int(used["input_tokens"]) + input_tokens > entitlement.input_token_limit:
        raise WardenContractError("agent input-token allowance is exhausted")
    if int(used["output_tokens"]) + output_tokens > entitlement.output_token_limit:
        raise WardenContractError("agent output-token allowance is exhausted")
    if int(used["cost_micros"]) + reserved_cost > entitlement.spend_limit_micros:
        raise WardenContractError("agent spend ceiling would be exceeded")
    global_limit = connection.execute(text("""
        SELECT period_start,spend_limit_micros FROM warden_global_spend_limits
        WHERE state='active' AND period_start<=:now AND period_end>:now
        ORDER BY period_end DESC,id DESC LIMIT 1 FOR UPDATE
    """), {"now": now}).mappings().first()
    if not global_limit:
        raise WardenContractError("global agent spend ceiling is not configured")
    global_used = connection.execute(text("""
        SELECT COALESCE(SUM(
          CASE WHEN state='completed' THEN actual_cost_micros ELSE reserved_cost_micros END
        ),0)
        FROM warden_agent_usage_reservations
        WHERE state IN ('reserved','completed','failed') AND created_at>=:start
    """), {"start": int(global_limit["period_start"])}).scalar()
    if int(global_used or 0) + reserved_cost > int(global_limit["spend_limit_micros"]):
        raise WardenContractError("global agent spend ceiling would be exceeded")
    reservation_id = "usage-" + secrets.token_urlsafe(18)
    connection.execute(text("""
        INSERT INTO warden_agent_usage_reservations
          (reservation_id,idempotency_key,entitlement_id,human_actor_id,agent_id,
           model,reserved_input_tokens,reserved_output_tokens,reserved_cost_micros,
           state,created_at,updated_at)
        VALUES (:reservation,:key,:entitlement,:human,:agent,:model,
                :input,:output,:cost,'reserved',:now,:now)
    """), {
        "reservation": reservation_id, "key": idempotency_key,
        "entitlement": entitlement.entitlement_id, "human": human_actor_id,
        "agent": agent_id, "model": model, "input": input_tokens,
        "output": output_tokens, "cost": reserved_cost, "now": now,
    })
    return UsageReservation(reservation_id, input_tokens, output_tokens, reserved_cost)


def attach_reservation_to_job(connection, *, reservation_id: str, job_id: str) -> None:
    connection.execute(text("""
        UPDATE warden_agent_usage_reservations SET job_id=:job,updated_at=:now
        WHERE reservation_id=:reservation AND state='reserved' AND job_id IS NULL
    """), {"job": job_id, "reservation": reservation_id, "now": __import__("time").time_ns() // 1_000_000_000})


def release_usage_reservation(connection, *, reservation_id: str, now: int) -> None:
    connection.execute(text("""
        UPDATE warden_agent_usage_reservations SET state='released',updated_at=:now
        WHERE reservation_id=:reservation AND state='reserved'
    """), {"reservation": reservation_id, "now": now})


def fail_usage_reservation(connection, *, job_id: str, now: int) -> None:
    connection.execute(text("""
        UPDATE warden_agent_usage_reservations
        SET state='failed',actual_input_tokens=reserved_input_tokens,
            actual_output_tokens=reserved_output_tokens,
            actual_cost_micros=reserved_cost_micros,updated_at=:now
        WHERE job_id=:job AND state='reserved'
    """), {"job": job_id, "now": now})


def complete_usage_reservation(
    connection, *, reservation_id: str, actual_input_tokens: int,
    actual_output_tokens: int, now: int,
) -> None:
    row = connection.execute(text("""
        SELECT reservation.*,rate.input_micros_per_million,
               rate.output_micros_per_million
        FROM warden_agent_usage_reservations reservation
        JOIN warden_model_rates rate ON rate.model=reservation.model
          AND rate.state='approved'
        WHERE reservation.reservation_id=:reservation
        ORDER BY rate.effective_at DESC,rate.id DESC LIMIT 1 FOR UPDATE
    """), {"reservation": reservation_id}).mappings().first()
    if not row or row["state"] != "reserved":
        raise WardenContractError("usage reservation is not active")
    actual_input_tokens = max(0, int(actual_input_tokens))
    actual_output_tokens = max(0, int(actual_output_tokens))
    actual_cost = math.ceil((
        actual_input_tokens * int(row["input_micros_per_million"])
        + actual_output_tokens * int(row["output_micros_per_million"])
    ) / 1_000_000)
    if (
        actual_input_tokens > int(row["reserved_input_tokens"])
        or actual_output_tokens > int(row["reserved_output_tokens"])
        or actual_cost > int(row["reserved_cost_micros"])
    ):
        raise WardenContractError("provider usage exceeded its prepaid reservation")
    connection.execute(text("""
        UPDATE warden_agent_usage_reservations
        SET actual_input_tokens=:input,actual_output_tokens=:output,
            actual_cost_micros=:cost,state='completed',updated_at=:now
        WHERE reservation_id=:reservation AND state='reserved'
    """), {
        "input": actual_input_tokens, "output": actual_output_tokens,
        "cost": actual_cost, "now": now, "reservation": reservation_id,
    })
