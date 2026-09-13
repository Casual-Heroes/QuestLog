"""Trusted billing adapter for paid Warden agent entitlements."""

from __future__ import annotations

import json
import secrets
import time

from sqlalchemy import text

from .contracts import WardenContractError


def grant_stripe_entitlement(
    connection, *, human_actor_id: str, stripe_subscription_id: str,
    stripe_price_id: str, period_start: int, period_end: int,
) -> str:
    if not human_actor_id.startswith("human:"):
        raise WardenContractError("billing grant requires a human account")
    if not stripe_subscription_id or not stripe_price_id:
        raise WardenContractError("verified Stripe subscription and price are required")
    if period_end <= period_start:
        raise WardenContractError("billing period is invalid")
    plan = connection.execute(text("""
        SELECT plan_key,agent_ids_json,request_limit,input_token_limit,
               output_token_limit,spend_limit_micros
        FROM warden_agent_plans
        WHERE stripe_price_id=:price AND state='active'
        ORDER BY id DESC LIMIT 1
    """), {"price": stripe_price_id}).mappings().first()
    if not plan:
        raise WardenContractError("Stripe price is not mapped to an approved agent plan")
    entitlement_id = "entitlement-" + secrets.token_urlsafe(18)
    now = int(time.time())
    existing = connection.execute(text("""
        SELECT entitlement_id FROM warden_agent_entitlements
        WHERE billing_source='stripe' AND billing_reference=:subscription LIMIT 1
        FOR UPDATE
    """), {"subscription": stripe_subscription_id}).scalar()
    if existing:
        entitlement_id = str(existing)
        connection.execute(text("""
            UPDATE warden_agent_entitlements
            SET human_actor_id=:human,plan_key=:plan,agent_ids_json=:agents,
                status='active',period_start=:start,period_end=:end,
                request_limit=:requests,input_token_limit=:input,
                output_token_limit=:output,spend_limit_micros=:spend,
                updated_at=:now
            WHERE entitlement_id=:entitlement
        """), {
            "human": human_actor_id, "plan": plan["plan_key"],
            "agents": plan["agent_ids_json"], "start": period_start,
            "end": period_end, "requests": int(plan["request_limit"]),
            "input": int(plan["input_token_limit"]),
            "output": int(plan["output_token_limit"]),
            "spend": int(plan["spend_limit_micros"]), "now": now,
            "entitlement": entitlement_id,
        })
    else:
        connection.execute(text("""
            INSERT INTO warden_agent_entitlements
              (entitlement_id,human_actor_id,billing_source,billing_reference,
               plan_key,agent_ids_json,status,period_start,period_end,
               request_limit,input_token_limit,output_token_limit,
               spend_limit_micros,created_at,updated_at)
            VALUES (:entitlement,:human,'stripe',:subscription,:plan,:agents,
                    'active',:start,:end,:requests,:input,:output,:spend,:now,:now)
        """), {
            "entitlement": entitlement_id, "human": human_actor_id,
            "subscription": stripe_subscription_id, "plan": plan["plan_key"],
            "agents": plan["agent_ids_json"], "start": period_start,
            "end": period_end, "requests": int(plan["request_limit"]),
            "input": int(plan["input_token_limit"]),
            "output": int(plan["output_token_limit"]),
            "spend": int(plan["spend_limit_micros"]), "now": now,
        })
    return entitlement_id


def revoke_stripe_entitlement(
    connection, *, stripe_subscription_id: str, now: int
) -> None:
    entitlement = connection.execute(text("""
        SELECT entitlement_id,human_actor_id FROM warden_agent_entitlements
        WHERE billing_source='stripe' AND billing_reference=:subscription
        LIMIT 1 FOR UPDATE
    """), {"subscription": stripe_subscription_id}).mappings().first()
    if not entitlement:
        return
    connection.execute(text("""
        UPDATE warden_agent_entitlements SET status='revoked',updated_at=:now
        WHERE entitlement_id=:entitlement
    """), {"now": now, "entitlement": entitlement["entitlement_id"]})
    connection.execute(text("""
        UPDATE warden_agent_token_families SET revoked_at=:now
        WHERE entitlement_id=:entitlement AND revoked_at IS NULL
    """), {"now": now, "entitlement": entitlement["entitlement_id"]})
    connection.execute(text("""
        UPDATE warden_agent_access_tokens SET revoked_at=:now
        WHERE entitlement_id=:entitlement AND revoked_at IS NULL
    """), {"now": now, "entitlement": entitlement["entitlement_id"]})
