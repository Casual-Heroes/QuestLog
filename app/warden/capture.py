"""Fail-closed adapter for approved Warden monitoring events."""

from __future__ import annotations

import base64
import os
import uuid
from dataclasses import dataclass
from typing import Any, Mapping

from app.db import get_engine

from .contracts import WardenContractError
from .monitoring_catalog import build_catalog_observation
from .observability import observability_capture_enabled, persist_observation


@dataclass(frozen=True)
class CaptureResult:
    status: str
    event_id: str | None = None
    reason_code: str | None = None


def _privacy_key() -> bytes:
    encoded = os.environ.get("WARDEN_OBSERVABILITY_HMAC_KEY_B64", "").strip()
    if not encoded:
        raise WardenContractError("observability privacy key is not configured")
    try:
        key = base64.b64decode(encoded, validate=True)
    except (ValueError, TypeError) as error:
        raise WardenContractError("observability privacy key is invalid") from error
    if len(key) < 32:
        raise WardenContractError("observability privacy key must contain at least 32 bytes")
    return key


def _environment() -> str:
    value = os.environ.get("WARDEN_OBSERVABILITY_ENVIRONMENT", "").strip().lower()
    if value not in {"development", "staging", "production", "test"}:
        raise WardenContractError("observability environment is not explicitly configured")
    return value


def capture_catalog_event(
    *,
    event_type: str,
    source: str,
    occurred_at_ms: int,
    observed_at_ms: int,
    outcome: str,
    attributes: Mapping[str, Any],
    actor_type: str | None = None,
    actor_id: str | None = None,
    subject_type: str | None = None,
    subject_id: str | None = None,
    request_id: str | None = None,
    session_identifier: str | None = None,
    network_identifier: str | None = None,
    reason_code: str | None = None,
) -> CaptureResult:
    """Capture one event or fail without silently weakening its controls."""
    if not observability_capture_enabled():
        return CaptureResult(status="disabled", reason_code="capture-disabled")
    event_id = "event:" + uuid.uuid4().hex
    observation = build_catalog_observation(
        event_type=event_type,
        privacy_key=_privacy_key(),
        event_id=event_id,
        source=source,
        environment=_environment(),
        occurred_at_ms=occurred_at_ms,
        observed_at_ms=observed_at_ms,
        outcome=outcome,
        attributes=attributes,
        actor_type=actor_type,
        actor_id=actor_id,
        subject_type=subject_type,
        subject_id=subject_id,
        request_id=request_id,
        session_identifier=session_identifier,
        network_identifier=network_identifier,
        reason_code=reason_code,
    )
    with get_engine().begin() as connection:
        persist_observation(connection, observation)
    return CaptureResult(status="captured", event_id=event_id)


def try_capture_catalog_event(**values: Any) -> CaptureResult:
    """Best-effort telemetry that never changes the protected business outcome."""
    try:
        return capture_catalog_event(**values)
    except Exception:
        return CaptureResult(status="failed", reason_code="capture-failed")
