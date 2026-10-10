"""Scoped signing helpers for the local Meld scene observer bridge."""

from __future__ import annotations

from django.core import signing

from .stream_arena import StreamArenaValidationError, normalize_arena_mode


SCENE_BRIDGE_TOKEN_SALT = "questlog.stream-arena.scene-bridge.v1"
COMMAND_INGEST_TOKEN_SALT = "questlog.stream-arena.command-ingest.v1"


def build_scene_bridge_token(public_id, mode, version):
    """Create a revocable token that can switch one session to one mode only."""
    return signing.dumps({
        "session": str(public_id),
        "mode": normalize_arena_mode(mode),
        "version": max(1, int(version or 1)),
        "scope": "scene-mode",
    }, salt=SCENE_BRIDGE_TOKEN_SALT, compress=True)


def verify_scene_bridge_token(token, public_id, mode, version):
    """Verify signature, scope, session, mode, and current rotation version."""
    try:
        payload = signing.loads(
            str(token or ""), salt=SCENE_BRIDGE_TOKEN_SALT,
        )
    except signing.BadSignature as exc:
        raise StreamArenaValidationError(
            "invalid_scene_bridge_token", "Scene bridge token is invalid", status=403
        ) from exc
    expected = {
        "session": str(public_id),
        "mode": normalize_arena_mode(mode),
        "version": max(1, int(version or 1)),
        "scope": "scene-mode",
    }
    if not isinstance(payload, dict) or any(
        payload.get(key) != value for key, value in expected.items()
    ):
        raise StreamArenaValidationError(
            "invalid_scene_bridge_token",
            "Scene bridge token does not match this session and mode",
            status=403,
        )
    return expected


def build_command_ingest_token(public_id, version):
    """Create a session-scoped, revocable credential for a Meld adapter."""
    return signing.dumps({
        "session": str(public_id),
        "version": max(1, int(version or 1)),
        "scope": "command-ingest",
    }, salt=COMMAND_INGEST_TOKEN_SALT, compress=True)


def verify_command_ingest_token(token, public_id, version):
    """Verify signature, purpose, session binding, and rotation version."""
    try:
        payload = signing.loads(
            str(token or ""), salt=COMMAND_INGEST_TOKEN_SALT,
        )
    except signing.BadSignature as exc:
        raise StreamArenaValidationError(
            "invalid_command_ingest_token",
            "Command intake credential is missing or invalid",
            status=403,
        ) from exc
    expected = {
        "session": str(public_id),
        "version": max(1, int(version or 1)),
        "scope": "command-ingest",
    }
    if not isinstance(payload, dict) or any(
        payload.get(key) != value for key, value in expected.items()
    ):
        raise StreamArenaValidationError(
            "invalid_command_ingest_token",
            "Command intake credential does not match this session",
            status=403,
        )
    return expected
