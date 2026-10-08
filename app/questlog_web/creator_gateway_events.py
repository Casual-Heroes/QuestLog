"""Verified platform payload adapters for the creator gateway.

Verification and normalization are separate on purpose.  Callers must verify
the raw request before parsing it, persist the provider delivery ID under a
unique constraint, and only then invoke a normalizer.
"""

from __future__ import annotations

import base64
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
import hashlib
import hmac
import json
import time
from typing import Any, Mapping

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

from .creator_gateway import (
    EventType,
    GatewayValidationError,
    NormalizedPayload,
    NormalizedSender,
    NormalizedStreamEvent,
    Platform,
    SenderRole,
    stable_event_id,
)
from .stream_arena_twitch import verify_eventsub_request


MAX_WEBHOOK_AGE_SECONDS = 10 * 60

KICK_PUBLIC_KEY_PEM = b"""-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAq/+l1WnlRrGSolDMA+A8
6rAhMbQGmQ2SapVcGM3zq8ANXjnhDWocMqfWcTd95btDydITa10kDvHzw9WQOqp2
MZI7ZyrfzJuz5nhTPCiJwTwnEtWft7nV14BYRDHvlfqPUaZ+1KR4OCaO/wWIk/rQ
L/TjY0M70gse8rlBkbo2a8rKhu69RQTRsoaf4DVhDPEeSeI5jVrRDGAMGL3cGuyY
6CLKGdjVEM78g3JfYOvDU/RvfqD7L89TZ3iN94jrmWdGz34JNlEI5hqK8dd7C5EF
BEbZ5jgB8s8ReQV8H+MkuffjdAj3ajDDX3DOJMIut1lBrUVD1AaSrGCKHooWoL2e
twIDAQAB
-----END PUBLIC KEY-----
"""


def _header(headers: Mapping[str, Any], name: str) -> str:
    return str(headers.get(name) or headers.get(name.lower()) or "").strip()


def _parse_time_ms(value: Any, *, fallback_ms: int | None = None) -> int:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp() * 1000)
    except (TypeError, ValueError):
        return fallback_ms if fallback_ms is not None else int(time.time() * 1000)


def _command(message: str) -> tuple[str | None, tuple[str, ...]]:
    value = str(message or "").strip()
    if not value.startswith("!"):
        return None, ()
    parts = value[1:].split()
    if not parts:
        return None, ()
    return parts[0].casefold()[:64], tuple(part[:200] for part in parts[1:21])


def _role(*, broadcaster=False, moderator=False, vip=False, subscriber=False) -> SenderRole:
    if broadcaster:
        return SenderRole.BROADCASTER
    if moderator:
        return SenderRole.MODERATOR
    if vip:
        return SenderRole.VIP
    if subscriber:
        return SenderRole.SUBSCRIBER
    return SenderRole.VIEWER


def _minor_units(value: Any, currency: str) -> int:
    # This v1 gateway only admits two-decimal currencies.  Add an ISO exponent
    # table before accepting zero/three-decimal currencies.
    if currency in {"JPY", "KRW", "VND"}:
        exponent = 0
    elif currency in {"BHD", "JOD", "KWD", "OMR", "TND"}:
        exponent = 3
    else:
        exponent = 2
    try:
        amount = Decimal(str(value)) * (Decimal(10) ** exponent)
        return int(amount.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise GatewayValidationError("invalid_monetary_value", "Monetary value is invalid.") from exc


def normalize_twitch_event(
    envelope: Mapping[str, Any], *, streamer_id: str, received_at_ms: int | None = None,
) -> NormalizedStreamEvent | None:
    """Normalize an already HMAC-verified Twitch EventSub notification."""
    subscription = envelope.get("subscription") or {}
    event = envelope.get("event") or {}
    subscription_type = str(subscription.get("type") or "")
    provider_id = str(
        event.get("message_id") or event.get("id")
        or envelope.get("_provider_message_id") or ""
    )
    if not provider_id:
        raise GatewayValidationError("missing_provider_event_id", "Twitch event ID is required.")
    broadcaster_id = str(event.get("broadcaster_user_id") or "")
    user_id = str(event.get("chatter_user_id") or event.get("user_id") or "anonymous")
    display_name = str(
        event.get("chatter_user_name") or event.get("user_name") or "Anonymous"
    )
    occurred_ms = _parse_time_ms(
        event.get("chatted_at") or subscription.get("created_at"),
        fallback_ms=received_at_ms or int(time.time() * 1000),
    )

    if subscription_type == "channel.chat.message":
        message = str((event.get("message") or {}).get("text") or "")[:2000]
        command_name, args = _command(message)
        if not command_name:
            return None
        badges = {str(item.get("set_id") or item.get("id") or "").casefold() for item in event.get("badges") or []}
        event_type = EventType.CHAT_COMMAND
        payload = NormalizedPayload(
            raw_message=message, command_name=command_name, command_args=args,
            provider_event_type=subscription_type,
        )
        sender_role = _role(
            broadcaster=user_id == broadcaster_id,
            moderator="moderator" in badges,
            vip="vip" in badges,
            subscriber="subscriber" in badges,
        )
    elif subscription_type == "channel.cheer":
        bits = int(event.get("bits") or 0)
        event_type = EventType.BITS
        payload = NormalizedPayload(
            raw_message=str(event.get("message") or "")[:2000],
            monetary_value_usd_cents=bits,
            native_amount_minor=bits,
            provider_event_type=subscription_type,
        )
        sender_role = SenderRole.VIEWER
    elif subscription_type in {
        "channel.subscribe", "channel.subscription.message", "channel.subscription.gift",
    }:
        event_type = EventType.SUBSCRIPTION
        payload = NormalizedPayload(provider_event_type=subscription_type)
        sender_role = SenderRole.SUBSCRIBER
    else:
        return None

    return NormalizedStreamEvent(
        event_id=stable_event_id(Platform.TWITCH, provider_id),
        provider_event_id=provider_id,
        streamer_id=streamer_id,
        platform=Platform.TWITCH,
        event_type=event_type,
        sender=NormalizedSender(user_id, display_name, role=sender_role),
        payload=payload,
        timestamp_epoch_ms=occurred_ms,
    )


def verify_twitch_and_parse(headers, body: bytes, secret: str, *, now=None) -> dict[str, Any]:
    verified = verify_eventsub_request(headers, body, secret, now=now)
    payload = verified["payload"]
    payload["_provider_message_id"] = verified["message_id"]
    return payload


def normalize_youtube_live_chat_item(
    item: Mapping[str, Any], *, streamer_id: str, broadcaster_channel_id: str,
) -> NormalizedStreamEvent | None:
    """Normalize an OAuth-authenticated liveChatMessages list/streamList item.

    YouTube live chat is consumed from ``liveChatMessages.streamList`` (or the
    rate-limited list fallback), not from an invented inbound webhook.
    """
    snippet = item.get("snippet") or {}
    author = item.get("authorDetails") or {}
    provider_id = str(item.get("id") or "")
    message_type = str(snippet.get("type") or "")
    sender_id = str(author.get("channelId") or snippet.get("authorChannelId") or "")
    if not provider_id or not sender_id:
        raise GatewayValidationError("youtube_evidence_missing", "YouTube event evidence is incomplete.")
    role = _role(
        broadcaster=bool(author.get("isChatOwner")) or sender_id == broadcaster_channel_id,
        moderator=bool(author.get("isChatModerator")),
        subscriber=bool(author.get("isChatSponsor")),
    )
    raw_message = str(
        (snippet.get("textMessageDetails") or {}).get("messageText")
        or snippet.get("displayMessage") or ""
    )[:2000]
    command_name, args = _command(raw_message)
    native_amount_minor = None
    usd_cents = None
    currency = None
    if message_type == "textMessageEvent":
        if not command_name:
            return None
        event_type = EventType.CHAT_COMMAND
    elif message_type in {"superChatEvent", "superStickerEvent"}:
        details = snippet.get("superChatDetails") or snippet.get("superStickerDetails") or {}
        currency = str(details.get("currency") or "").upper()
        micros = int(details.get("amountMicros") or 0)
        native_amount_minor = _minor_units(Decimal(micros) / Decimal(1_000_000), currency)
        usd_cents = native_amount_minor if currency == "USD" else None
        event_type = EventType.SUPERCHAT
    elif message_type in {
        "newSponsorEvent", "memberMilestoneChatEvent", "membershipGiftingEvent",
    }:
        event_type = EventType.SUBSCRIPTION
    else:
        return None
    return NormalizedStreamEvent(
        event_id=stable_event_id(Platform.YOUTUBE, provider_id),
        provider_event_id=provider_id,
        streamer_id=streamer_id,
        platform=Platform.YOUTUBE,
        event_type=event_type,
        sender=NormalizedSender(
            sender_id, str(author.get("displayName") or "YouTube Viewer"),
            str(author.get("profileImageUrl") or ""), role,
        ),
        payload=NormalizedPayload(
            raw_message=raw_message or None,
            command_name=command_name,
            command_args=args,
            monetary_value_usd_cents=usd_cents,
            native_amount_minor=native_amount_minor,
            native_currency=currency or None,
            provider_event_type=message_type,
        ),
        timestamp_epoch_ms=_parse_time_ms(snippet.get("publishedAt")),
    )


def verify_kick_webhook(
    headers: Mapping[str, Any], body: bytes, *, public_key_pem: bytes = KICK_PUBLIC_KEY_PEM,
    now: int | None = None,
) -> dict[str, Any]:
    message_id = _header(headers, "Kick-Event-Message-Id")
    timestamp = _header(headers, "Kick-Event-Message-Timestamp")
    signature = _header(headers, "Kick-Event-Signature")
    if not message_id or not timestamp or not signature:
        raise GatewayValidationError("kick_headers_missing", "Required Kick headers are missing.")
    occurred = _parse_time_ms(timestamp, fallback_ms=-1)
    if occurred < 0 or abs(int(now or time.time()) - occurred // 1000) > MAX_WEBHOOK_AGE_SECONDS:
        raise GatewayValidationError("kick_timestamp_expired", "Kick webhook is outside the replay window.")
    try:
        decoded_signature = base64.b64decode(signature, validate=True)
        public_key = serialization.load_pem_public_key(public_key_pem)
        public_key.verify(
            decoded_signature,
            message_id.encode() + b"." + timestamp.encode() + b"." + body,
            padding.PKCS1v15(), hashes.SHA256(),
        )
    except (ValueError, TypeError, InvalidSignature) as exc:
        raise GatewayValidationError("kick_signature_invalid", "Kick signature is invalid.") from exc
    try:
        payload = json.loads(body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise GatewayValidationError("kick_json_invalid", "Kick body is invalid JSON.") from exc
    payload["_provider_message_id"] = message_id
    payload["_provider_event_type"] = _header(headers, "Kick-Event-Type")
    payload["_provider_timestamp"] = timestamp
    return payload


def normalize_kick_event(payload: Mapping[str, Any], *, streamer_id: str) -> NormalizedStreamEvent | None:
    event_name = str(payload.get("_provider_event_type") or "")
    provider_id = str(payload.get("_provider_message_id") or payload.get("message_id") or "")
    broadcaster = payload.get("broadcaster") or {}
    if event_name == "chat.message.sent":
        sender = payload.get("sender") or {}
        raw_message = str(payload.get("content") or "")[:2000]
        command_name, args = _command(raw_message)
        if not command_name:
            return None
        badges = {
            str(item.get("type") or "").casefold()
            for item in ((sender.get("identity") or {}).get("badges") or [])
        }
        event_type = EventType.CHAT_COMMAND
        role = _role(
            broadcaster=str(sender.get("user_id")) == str(broadcaster.get("user_id")),
            moderator="moderator" in badges,
            vip="vip" in badges,
            subscriber="subscriber" in badges,
        )
        native_amount = None
    elif event_name in {"channel.subscription.new", "channel.subscription.renewal", "channel.subscription.gifts"}:
        sender = payload.get("subscriber") or payload.get("gifter") or {}
        event_type = EventType.SUBSCRIPTION
        raw_message, command_name, args, native_amount = "", None, (), None
        role = SenderRole.SUBSCRIBER
    elif event_name == "kicks.gifted":
        sender = payload.get("sender") or {}
        event_type = EventType.TIP_PURCHASE
        gift = payload.get("gift") or {}
        raw_message = str(gift.get("message") or "")[:2000]
        command_name, args = _command(raw_message)
        native_amount = int(gift.get("amount") or 0)
        role = SenderRole.VIEWER
    else:
        return None
    sender_id = str(sender.get("user_id") or "anonymous")
    return NormalizedStreamEvent(
        event_id=stable_event_id(Platform.KICK, provider_id),
        provider_event_id=provider_id,
        streamer_id=streamer_id,
        platform=Platform.KICK,
        event_type=event_type,
        sender=NormalizedSender(
            sender_id, str(sender.get("username") or "Anonymous"),
            str(sender.get("profile_picture") or ""), role,
        ),
        payload=NormalizedPayload(
            raw_message=raw_message or None, command_name=command_name, command_args=args,
            native_amount_minor=native_amount,
            provider_event_type=event_name,
        ),
        timestamp_epoch_ms=_parse_time_ms(
            payload.get("created_at") or payload.get("_provider_timestamp")
        ),
    )


def verify_fourthwall_webhook(body: bytes, signature: str, secret: str) -> dict[str, Any]:
    expected = base64.b64encode(
        hmac.new(secret.encode(), body, hashlib.sha256).digest()
    ).decode()
    if not hmac.compare_digest(str(signature or ""), expected):
        raise GatewayValidationError("fourthwall_signature_invalid", "Fourthwall signature is invalid.")
    try:
        return json.loads(body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise GatewayValidationError("fourthwall_json_invalid", "Fourthwall body is invalid JSON.") from exc


def normalize_fourthwall_event(
    payload: Mapping[str, Any], *, streamer_id: str,
) -> NormalizedStreamEvent | None:
    if payload.get("type") != "DONATION" or payload.get("testMode") is True:
        return None
    data = payload.get("data") or {}
    if data.get("status") != "COMPLETED":
        return None
    provider_id = str(payload.get("id") or "")
    money = ((data.get("amounts") or {}).get("total") or {})
    currency = str(money.get("currency") or "").upper()
    native_minor = _minor_units(money.get("value"), currency)
    username = str(data.get("username") or "Fourthwall Supporter")
    # Fourthwall's donation model does not expose a stable public user ID.
    # The donation ID is scoped as the sender ID rather than storing email/PII.
    sender_id = f"donation:{str(data.get('id') or provider_id)}"
    message = str(data.get("message") or "")[:2000]
    return NormalizedStreamEvent(
        event_id=stable_event_id(Platform.FOURTHWALL, provider_id),
        provider_event_id=provider_id,
        streamer_id=streamer_id,
        platform=Platform.FOURTHWALL,
        event_type=EventType.TIP_PURCHASE,
        sender=NormalizedSender(sender_id, username),
        payload=NormalizedPayload(
            raw_message=message or None,
            monetary_value_usd_cents=native_minor if currency == "USD" else None,
            native_amount_minor=native_minor,
            native_currency=currency,
            provider_event_type="DONATION",
        ),
        timestamp_epoch_ms=_parse_time_ms(payload.get("createdAt")),
    )
