"""Authenticated client for Warden's localhost control API."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
from functools import lru_cache
from urllib.parse import urlsplit

import requests
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


AUTH_VERSION = "1"
ALLOWED_SCOPES = frozenset({
    "guilds.read",
    "guilds.sync",
    "moderation.write",
    "creator.write",
    "creator.network.write",
})


def _b64url(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _decode_private_key(value: str) -> bytes:
    try:
        decoded = base64.b64decode(
            value + "=" * (-len(value) % 4),
            altchars=b"-_",
            validate=True,
        )
    except (TypeError, ValueError) as exc:
        raise RuntimeError("WARDEN_API_SIGNING_PRIVATE_KEY is invalid") from exc
    if len(decoded) != 32:
        raise RuntimeError("WARDEN_API_SIGNING_PRIVATE_KEY must contain 32 raw bytes")
    return decoded


@lru_cache(maxsize=4)
def _load_private_key(value: str) -> Ed25519PrivateKey:
    return Ed25519PrivateKey.from_private_bytes(_decode_private_key(value))


def _canonical_request(
    *,
    key_id: str,
    timestamp: str,
    nonce: str,
    scope: str,
    actor_id: str,
    method: str,
    path: str,
    body: bytes,
) -> bytes:
    fields = (
        f"v{AUTH_VERSION}",
        key_id,
        timestamp,
        nonce,
        scope,
        actor_id,
        method.upper(),
        path,
        hashlib.sha256(body).hexdigest(),
    )
    return "\n".join(fields).encode("utf-8")


def warden_api_request(
    method: str,
    url: str,
    *,
    scope: str,
    actor_id=None,
    json_payload=None,
    timeout=10,
    legacy_token=None,
):
    """Send a body-bound, replay-resistant request to Warden.

    Legacy bearer authentication is retained only for a coordinated rollout.
    A partially configured signing identity fails closed instead of silently
    falling back to the bearer token.
    """
    if scope not in ALLOWED_SCOPES:
        raise ValueError("Unsupported Warden API scope")

    parsed = urlsplit(url)
    if parsed.query or parsed.fragment or not parsed.path.startswith("/"):
        raise ValueError("Warden API URLs must use an absolute path without query or fragment")

    body = b""
    headers = {}
    if json_payload is not None:
        body = json.dumps(
            json_payload,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
        headers["Content-Type"] = "application/json"

    key_id = os.getenv("WARDEN_API_SIGNING_KEY_ID", "").strip()
    private_key_text = os.getenv("WARDEN_API_SIGNING_PRIVATE_KEY", "").strip()
    if bool(key_id) != bool(private_key_text):
        raise RuntimeError(
            "WARDEN_API_SIGNING_KEY_ID and WARDEN_API_SIGNING_PRIVATE_KEY must be configured together"
        )

    if key_id:
        actor = "" if actor_id is None else str(actor_id)
        timestamp = str(int(time.time()))
        nonce = _b64url(secrets.token_bytes(16))
        canonical = _canonical_request(
            key_id=key_id,
            timestamp=timestamp,
            nonce=nonce,
            scope=scope,
            actor_id=actor,
            method=method,
            path=parsed.path,
            body=body,
        )
        signature = _load_private_key(private_key_text).sign(canonical)
        headers.update({
            "X-Warden-Auth-Version": AUTH_VERSION,
            "X-Warden-Key-Id": key_id,
            "X-Warden-Timestamp": timestamp,
            "X-Warden-Nonce": nonce,
            "X-Warden-Scope": scope,
            "X-Warden-Actor-Id": actor,
            "X-Warden-Signature": _b64url(signature),
        })
    else:
        token = legacy_token or os.getenv("DISCORD_BOT_API_TOKEN", "")
        if not token:
            raise RuntimeError("Warden API authentication is not configured")
        headers["Authorization"] = f"Bearer {token}"

    return requests.request(
        method.upper(),
        url,
        data=body if json_payload is not None else None,
        headers=headers,
        timeout=timeout,
    )
