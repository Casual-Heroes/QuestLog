"""Twitch EventSub subscription helpers for the stream arena."""

from __future__ import annotations

import requests


EVENTSUB_URL = "https://api.twitch.tv/helix/eventsub/subscriptions"


class StreamArenaSubscriptionError(RuntimeError):
    pass


def create_chat_message_subscription(
    *, client_id, access_token, broadcaster_id, callback_url, secret
):
    """Create a webhook subscription using a Twitch app access token."""
    if not client_id or not access_token or not broadcaster_id:
        raise StreamArenaSubscriptionError("Twitch OAuth credentials are incomplete")
    if not callback_url.startswith("https://"):
        raise StreamArenaSubscriptionError("EventSub callback must use HTTPS")
    if len(str(secret or "")) < 10:
        raise StreamArenaSubscriptionError("TWITCH_EVENTSUB_SECRET is not configured")

    response = requests.post(
        EVENTSUB_URL,
        headers={
            "Authorization": f"Bearer {access_token}",
            "Client-Id": client_id,
            "Content-Type": "application/json",
        },
        json={
            "type": "channel.chat.message",
            "version": "1",
            "condition": {
                "broadcaster_user_id": str(broadcaster_id),
                "user_id": str(broadcaster_id),
            },
            "transport": {
                "method": "webhook",
                "callback": callback_url,
                "secret": secret,
            },
        },
        timeout=15,
    )
    try:
        body = response.json()
    except ValueError:
        body = {}
    if response.status_code == 409:
        return {"status": "already_exists", "subscription": None}
    if response.status_code not in {202}:
        message = str(body.get("message") or "Twitch rejected the subscription")[:300]
        raise StreamArenaSubscriptionError(
            f"EventSub subscription failed ({response.status_code}): {message}"
        )
    subscriptions = body.get("data") or []
    subscription = subscriptions[0] if subscriptions else {}
    return {
        "status": str(subscription.get("status") or "webhook_callback_verification_pending"),
        "subscription": {
            "id": subscription.get("id"),
            "type": subscription.get("type"),
            "status": subscription.get("status"),
        },
    }
