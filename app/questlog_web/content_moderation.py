"""Server-side moderation for executable-markup probes in social content."""

from __future__ import annotations

import hashlib
import html
import logging
import re
import time
from dataclasses import dataclass
from urllib.parse import unquote

from django.http import JsonResponse

from app.db import get_db_session
from app.questlog_web.models import WebNotification


logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ContentSecurityMatch:
    rule: str
    normalized: str


_EXECUTABLE_MARKUP_RULES = (
    (
        "executable_html_tag",
        re.compile(
            r"<\s*/?\s*(?:script|iframe|object|embed|svg|math|base|meta|link)\b",
            re.IGNORECASE,
        ),
    ),
    (
        "html_event_handler",
        re.compile(r"<[^>]{0,200}\bon[a-z0-9_-]+\s*=", re.IGNORECASE),
    ),
    (
        "script_url_scheme",
        re.compile(r"\b(?:java|vb)script\s*:", re.IGNORECASE),
    ),
    (
        "executable_data_url",
        re.compile(r"\bdata\s*:\s*text/(?:html|javascript)\b", re.IGNORECASE),
    ),
    (
        "css_script_expression",
        re.compile(r"\bexpression\s*\(|url\s*\(\s*['\"]?\s*javascript\s*:", re.IGNORECASE),
    ),
)


def _normalize_for_security_scan(value) -> str:
    """Decode common transport encodings without changing stored user content."""
    normalized = str(value or "").replace("\x00", "")[:20000]
    for _ in range(3):
        decoded = html.unescape(unquote(normalized))
        if decoded == normalized:
            break
        normalized = decoded
    return normalized


def detect_executable_markup(value) -> ContentSecurityMatch | None:
    """Return the first high-confidence executable-markup signal, if present."""
    normalized = _normalize_for_security_scan(value)
    for rule, pattern in _EXECUTABLE_MARKUP_RULES:
        if pattern.search(normalized):
            return ContentSecurityMatch(rule=rule, normalized=normalized)
    return None


def _request_ip_fingerprint(request) -> str:
    remote_ip = str(request.META.get("REMOTE_ADDR") or "unknown")
    return hashlib.sha256(remote_ip.encode("utf-8")).hexdigest()[:16]


def reject_executable_markup(request, raw_content, *, surface: str, actor=None):
    """Reject a suspicious submission, warn its author, and alert moderators.

    Returns ``None`` when the content is clear, otherwise a JsonResponse that
    callers should return immediately. The attempted payload is never stored as
    a post or comment.
    """
    match = detect_executable_markup(raw_content)
    if not match:
        return None

    user = actor or request.web_user
    warning = (
        "Your content was removed because it contained executable web markup. "
        "Do not test scripts or security payloads on QuestLog. Repeated attempts "
        "may result in a posting timeout or account ban."
    )
    try:
        with get_db_session() as db:
            db.add(WebNotification(
                user_id=user.id,
                actor_id=user.id,
                notification_type="account_security",
                target_type="content_review",
                target_id=None,
                message=warning,
                is_read=False,
                created_at=int(time.time()),
            ))
            db.commit()
    except Exception:
        logger.exception(
            "Could not persist content-security warning for user_id=%s",
            user.id,
        )

    try:
        from app.questlog_web.fluxer_webhooks import notify_content_security_alert

        notify_content_security_alert(
            user_id=user.id,
            username=user.username,
            surface=surface,
            rule=match.rule,
            attempted_content=match.normalized,
            ip_fingerprint=_request_ip_fingerprint(request),
        )
    except Exception:
        logger.exception(
            "Could not queue content-security alert for user_id=%s",
            user.id,
        )

    logger.warning(
        "Rejected executable-markup probe user_id=%s surface=%s rule=%s ip_hash=%s",
        user.id,
        surface,
        match.rule,
        _request_ip_fingerprint(request),
    )
    return JsonResponse({
        "error": warning,
        "moderation_action": "removed",
    }, status=422)
