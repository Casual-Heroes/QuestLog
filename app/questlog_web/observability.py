"""Privacy-minimized request adapter for QuestLog monitoring events."""

from __future__ import annotations

import re
import time
import uuid

from app.warden.capture import CaptureResult, try_capture_catalog_event


_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9_.:-]{8,100}$")


def _request_id(request) -> str:
    supplied = str(request.headers.get("X-Request-ID") or "").strip()
    if _SAFE_REQUEST_ID.fullmatch(supplied):
        return supplied
    return "request:" + uuid.uuid4().hex


def _network_identifier(request) -> str:
    return (
        str(request.META.get("HTTP_CF_CONNECTING_IP") or "").strip()
        or str(request.META.get("HTTP_X_FORWARDED_FOR") or "").split(",")[0].strip()
        or str(request.META.get("REMOTE_ADDR") or "").strip()
        or "unknown"
    )


def capture_request_event(
    request,
    *,
    event_type: str,
    outcome: str,
    attributes,
    actor_type: str | None = None,
    actor_id: str | None = None,
    subject_type: str | None = None,
    subject_id: str | None = None,
    reason_code: str | None = None,
    include_identifiers: bool = True,
) -> CaptureResult:
    now_ms = int(time.time() * 1_000)
    session_identifier = getattr(getattr(request, "session", None), "session_key", None)
    return try_capture_catalog_event(
        event_type=event_type,
        source="questlog.web",
        occurred_at_ms=now_ms,
        observed_at_ms=now_ms,
        outcome=outcome,
        attributes=attributes,
        actor_type=actor_type,
        actor_id=actor_id,
        subject_type=subject_type,
        subject_id=subject_id,
        request_id=_request_id(request),
        session_identifier=session_identifier if include_identifiers else None,
        network_identifier=_network_identifier(request) if include_identifiers else None,
        reason_code=reason_code,
    )
