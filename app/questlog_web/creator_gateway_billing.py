"""Stripe subscription projection for creator-gateway feature entitlements.

The HTTP view must first call ``stripe.Webhook.construct_event`` with the raw
body and endpoint secret.  Only the verified event is accepted here.  This
projection is deliberately separate from QuestLog's existing Champion
subscription so one product can never grant the other product's privileges.
"""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any, Mapping

from sqlalchemy import text

from .creator_gateway import CreatorTier, GatewayValidationError


ACTIVE_STRIPE_STATUSES = frozenset({"active", "trialing"})
SUPPORTED_EVENTS = frozenset({
    "checkout.session.completed",
    "customer.subscription.updated",
    "customer.subscription.deleted",
})


def _object(event: Mapping[str, Any]) -> Mapping[str, Any]:
    value = ((event.get("data") or {}).get("object") or {})
    if not isinstance(value, Mapping):
        raise GatewayValidationError("stripe_object_invalid", "Stripe event object is invalid.")
    return value


def _metadata(value: Mapping[str, Any]) -> Mapping[str, Any]:
    metadata = value.get("metadata") or {}
    return metadata if isinstance(metadata, Mapping) else {}


def _creator_id(value: Mapping[str, Any]) -> int:
    raw = _metadata(value).get("creator_user_id")
    try:
        creator_id = int(raw)
    except (TypeError, ValueError) as exc:
        raise GatewayValidationError("stripe_creator_missing", "Creator metadata is missing.") from exc
    if creator_id <= 0:
        raise GatewayValidationError("stripe_creator_invalid", "Creator metadata is invalid.")
    return creator_id


def _subscription_price_id(subscription: Mapping[str, Any]) -> str:
    items = ((subscription.get("items") or {}).get("data") or [])
    if not items:
        return str(_metadata(subscription).get("price_id") or "")
    return str(((items[0].get("price") or {}).get("id") or ""))


def _tier_for_price(price_id: str, price_tiers: Mapping[str, CreatorTier | str]) -> CreatorTier:
    try:
        return CreatorTier(str(price_tiers[price_id]).upper())
    except (KeyError, ValueError) as exc:
        raise GatewayValidationError("stripe_price_unknown", "Stripe price is not a creator tier.") from exc


def _upsert_subscription(
    db,
    *,
    creator_user_id: int,
    tier: CreatorTier,
    status: str,
    customer_id: str | None,
    subscription_id: str | None,
    price_id: str | None,
    current_period_end: int | None,
    cancel_at_period_end: bool,
    now: int,
) -> None:
    db.execute(text(
        "INSERT INTO web_creator_gateway_subscriptions "
        "(creator_user_id, tier, status, stripe_customer_id, stripe_subscription_id, "
        "stripe_price_id, current_period_end, cancel_at_period_end, created_at, updated_at) "
        "VALUES (:creator_id, :tier, :status, :customer_id, :subscription_id, :price_id, "
        ":period_end, :cancel_at_period_end, :now, :now) "
        "ON DUPLICATE KEY UPDATE tier=VALUES(tier), status=VALUES(status), "
        "stripe_customer_id=COALESCE(VALUES(stripe_customer_id), stripe_customer_id), "
        "stripe_subscription_id=COALESCE(VALUES(stripe_subscription_id), stripe_subscription_id), "
        "stripe_price_id=VALUES(stripe_price_id), current_period_end=VALUES(current_period_end), "
        "cancel_at_period_end=VALUES(cancel_at_period_end), updated_at=VALUES(updated_at)"
    ), {
        "creator_id": creator_user_id,
        "tier": tier.value,
        "status": status,
        "customer_id": customer_id,
        "subscription_id": subscription_id,
        "price_id": price_id,
        "period_end": current_period_end,
        "cancel_at_period_end": 1 if cancel_at_period_end else 0,
        "now": now,
    })


def process_creator_stripe_event(
    db,
    event: Mapping[str, Any],
    *,
    price_tiers: Mapping[str, CreatorTier | str],
    raw_payload: bytes | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """Project a verified Stripe event into the creator entitlement table.

    The caller owns the surrounding database transaction.  A duplicate event
    returns an idempotent success and performs no entitlement mutation.
    """
    event_id = str(event.get("id") or "")
    event_type = str(event.get("type") or "")
    if not event_id:
        raise GatewayValidationError("stripe_event_id_missing", "Stripe event ID is missing.")
    if event_type not in SUPPORTED_EVENTS:
        return {"accepted": False, "ignored": True, "event_type": event_type}
    payload_bytes = raw_payload or json.dumps(event, sort_keys=True, separators=(",", ":")).encode()
    payload_hash = hashlib.sha256(payload_bytes).hexdigest()
    current = int(now if now is not None else time.time())

    inserted = db.execute(text(
        "INSERT IGNORE INTO web_creator_gateway_subscription_events "
        "(stripe_event_id, creator_user_id, event_type, resulting_tier, resulting_status, "
        "payload_sha256, received_at, processed_at) VALUES "
        "(:event_id, NULL, :event_type, NULL, NULL, :payload_hash, :now, NULL)"
    ), {
        "event_id": event_id,
        "event_type": event_type,
        "payload_hash": payload_hash,
        "now": current,
    })
    if inserted.rowcount == 0:
        return {"accepted": True, "duplicate": True, "event_id": event_id}

    value = _object(event)
    creator_id = _creator_id(value)
    customer_id = str(value.get("customer") or "") or None
    subscription_id = str(value.get("subscription") or value.get("id") or "") or None

    if event_type == "checkout.session.completed":
        # Checkout completion is acknowledged but does not grant a paid tier.
        # The subscription.updated event contains the authoritative status and
        # price; fail closed until it arrives.
        tier = CreatorTier.COMMUNITY
        status = "pending_subscription"
        price_id = str(_metadata(value).get("price_id") or "") or None
        _upsert_subscription(
            db, creator_user_id=creator_id, tier=tier, status=status,
            customer_id=customer_id, subscription_id=subscription_id,
            price_id=price_id, current_period_end=None,
            cancel_at_period_end=False, now=current,
        )
    else:
        if event_type == "customer.subscription.deleted":
            tier = CreatorTier.COMMUNITY
            status = "deleted"
            price_id = _subscription_price_id(value) or None
        else:
            stripe_status = str(value.get("status") or "inactive")
            price_id = _subscription_price_id(value)
            tier = _tier_for_price(price_id, price_tiers) if stripe_status in ACTIVE_STRIPE_STATUSES else CreatorTier.COMMUNITY
            status = stripe_status
        _upsert_subscription(
            db, creator_user_id=creator_id, tier=tier, status=status,
            customer_id=customer_id, subscription_id=subscription_id,
            price_id=price_id, current_period_end=value.get("current_period_end"),
            cancel_at_period_end=bool(value.get("cancel_at_period_end")), now=current,
        )

    db.execute(text(
        "UPDATE web_creator_gateway_subscription_events SET creator_user_id=:creator_id, "
        "resulting_tier=:tier, resulting_status=:status, processed_at=:now "
        "WHERE stripe_event_id=:event_id"
    ), {
        "creator_id": creator_id,
        "tier": tier.value,
        "status": status,
        "now": current,
        "event_id": event_id,
    })
    return {
        "accepted": True,
        "duplicate": False,
        "event_id": event_id,
        "creator_user_id": creator_id,
        "tier": tier.value,
        "status": status,
    }
