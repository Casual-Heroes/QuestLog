"""Twitch EventSub verification and normalized stream-command evidence."""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import hmac
import json
import re
import time

from sqlalchemy import text

from .stream_arena import parse_stream_command


MAX_EVENTSUB_AGE_SECONDS = 10 * 60
_TWITCH_ID_RE = re.compile(r"^[0-9]{1,30}$")
_MESSAGE_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{3,180}$")


class TwitchEventSubError(ValueError):
    def __init__(self, code, message, status=403):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _header(headers, name):
    if hasattr(headers, "get"):
        return str(headers.get(name) or headers.get(name.lower()) or "").strip()
    return ""


def verify_eventsub_request(headers, body, secret, now=None):
    """Verify Twitch's HMAC before parsing or trusting the request body."""
    if not secret or len(str(secret)) < 10:
        raise TwitchEventSubError(
            "eventsub_not_configured", "Twitch EventSub is not configured", 503
        )
    message_id = _header(headers, "Twitch-Eventsub-Message-Id")
    timestamp_raw = _header(headers, "Twitch-Eventsub-Message-Timestamp")
    signature = _header(headers, "Twitch-Eventsub-Message-Signature")
    message_type = _header(headers, "Twitch-Eventsub-Message-Type").lower()
    if not message_id or not timestamp_raw or not signature or not message_type:
        raise TwitchEventSubError(
            "eventsub_headers_missing", "Required Twitch EventSub headers are missing"
        )
    try:
        timestamp = datetime.fromisoformat(timestamp_raw.replace("Z", "+00:00"))
    except ValueError as exc:
        raise TwitchEventSubError(
            "eventsub_timestamp_invalid", "Twitch EventSub timestamp is invalid"
        ) from exc
    if timestamp.tzinfo is None:
        raise TwitchEventSubError(
            "eventsub_timestamp_invalid", "Twitch EventSub timestamp requires a timezone"
        )
    received_at = int(timestamp.timestamp())
    current = int(now if now is not None else time.time())
    if abs(current - received_at) > MAX_EVENTSUB_AGE_SECONDS:
        raise TwitchEventSubError(
            "eventsub_timestamp_expired", "Twitch EventSub request is outside the replay window"
        )
    expected = "sha256=" + hmac.new(
        str(secret).encode("utf-8"),
        message_id.encode("utf-8") + timestamp_raw.encode("utf-8") + body,
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(signature, expected):
        raise TwitchEventSubError(
            "eventsub_signature_invalid", "Twitch EventSub signature is invalid"
        )
    try:
        payload = json.loads(body)
    except (TypeError, ValueError, UnicodeDecodeError) as exc:
        raise TwitchEventSubError(
            "eventsub_json_invalid", "Twitch EventSub body is not valid JSON", 400
        ) from exc
    if not isinstance(payload, dict):
        raise TwitchEventSubError(
            "eventsub_json_invalid", "Twitch EventSub body must be an object", 400
        )
    return {
        "message_id": message_id[:180],
        "message_type": message_type,
        "message_timestamp": received_at,
        "payload": payload,
    }


def normalize_twitch_chat_notification(payload):
    subscription = payload.get("subscription") or {}
    if subscription.get("type") != "channel.chat.message":
        return None
    event = payload.get("event") or {}
    broadcaster_id = str(event.get("broadcaster_user_id") or "").strip()
    chatter_id = str(event.get("chatter_user_id") or "").strip()
    provider_message_id = str(event.get("message_id") or "").strip()
    if not _TWITCH_ID_RE.fullmatch(broadcaster_id):
        raise TwitchEventSubError(
            "eventsub_broadcaster_invalid", "Twitch broadcaster ID is invalid", 400
        )
    if not _TWITCH_ID_RE.fullmatch(chatter_id):
        raise TwitchEventSubError(
            "eventsub_chatter_invalid", "Twitch chatter ID is invalid", 400
        )
    if not _MESSAGE_ID_RE.fullmatch(provider_message_id):
        raise TwitchEventSubError(
            "eventsub_message_invalid", "Twitch chat message ID is invalid", 400
        )
    raw_command = (event.get("message") or {}).get("text") or ""
    command, command_arg = parse_stream_command(raw_command)
    if not command:
        return {
            "supported": False,
            "broadcaster_id": broadcaster_id,
            "provider_message_id": provider_message_id,
        }
    display_name = str(
        event.get("chatter_user_name") or event.get("chatter_user_login") or "Tarnished"
    ).strip()[:100]
    return {
        "supported": True,
        "event_id": f"twitch:{provider_message_id}",
        "provider_message_id": provider_message_id,
        "platform": "twitch",
        "platform_user_id": chatter_id,
        "sender_upid": f"{chatter_id};TWITCH",
        "display_name": display_name,
        "command": command,
        "command_arg": command_arg,
        "broadcaster_id": broadcaster_id,
        "is_broadcaster": chatter_id == broadcaster_id,
    }


def resolve_twitch_web_user_id(db, twitch_user_id):
    """Resolve either the legacy WebUser link or the creator OAuth link."""
    rows = db.execute(text(
        "SELECT id AS user_id FROM web_users WHERE twitch_id=:twitch_id "
        "UNION SELECT user_id FROM web_creator_profiles "
        "WHERE twitch_user_id=:twitch_id"
    ), {"twitch_id": str(twitch_user_id)}).fetchall()
    user_ids = sorted({int(row[0]) for row in rows})
    return user_ids[0] if len(user_ids) == 1 else None
