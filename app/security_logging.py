"""Log redaction for credentials, signed URLs, and authorization headers.

The formatter is deliberately installed at the logging boundary.  Individual
call sites should still avoid logging secrets, but this prevents a library
exception (notably ``requests`` including its prepared URL) from bypassing a
local safeguard.
"""

from __future__ import annotations

import logging
import re
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit


REDACTED = "[REDACTED]"

_SENSITIVE_NAMES = {
    "access_token",
    "api-key",
    "api_key",
    "apikey",
    "authorization",
    "client_secret",
    "code",
    "id_token",
    "key",
    "password",
    "refresh_token",
    "secret",
    "signature",
    "sig",
    "token",
}

_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_AUTH_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+")
_NAMED_SECRET_RE = re.compile(
    r"(?i)([\"']?(?:access[_-]?token|api[_-]?key|apikey|authorization|"
    r"client[_-]?secret|id[_-]?token|password|refresh[_-]?token|secret|signature|token)"
    r"[\"']?\s*[:=]\s*[\"']?)([^\s,;&}\]\"']+)"
)
_WEBHOOK_PATH_RE = re.compile(
    r"(?i)(/(?:api/)?webhooks?/[^/?#\s]+/)([^/?#\s]+)"
)


def _is_sensitive_name(name: str) -> bool:
    normalized = str(name or "").strip().lower()
    return normalized in _SENSITIVE_NAMES or any(
        marker in normalized
        for marker in ("api_key", "apikey", "access_token", "refresh_token", "client_secret")
    )


def redact_url(url: str) -> str:
    """Return a URL safe to place in logs.

    Query credentials, URL user-info, and webhook path tokens are removed.
    The request can still be diagnosed from its scheme, host, path, and
    non-sensitive parameters.
    """
    try:
        parsed = urlsplit(str(url))
    except (TypeError, ValueError):
        return REDACTED

    hostname = parsed.hostname or ""
    port = f":{parsed.port}" if parsed.port else ""
    netloc = f"{hostname}{port}"
    if parsed.username or parsed.password:
        netloc = f"{REDACTED}@{netloc}"

    safe_query = urlencode(
        [
            (name, REDACTED if _is_sensitive_name(name) else value)
            for name, value in parse_qsl(parsed.query, keep_blank_values=True)
        ],
        doseq=True,
    )
    safe_query = safe_query.replace('%5BREDACTED%5D', REDACTED)
    safe_path = _WEBHOOK_PATH_RE.sub(rf"\1{REDACTED}", parsed.path)
    return urlunsplit((parsed.scheme, netloc, safe_path, safe_query, parsed.fragment))


def redact_text(value) -> str:
    """Sanitize arbitrary text before it crosses the logging boundary."""
    text = str(value)
    text = _URL_RE.sub(lambda match: redact_url(match.group(0)), text)
    text = _AUTH_RE.sub(lambda match: f"{match.group(1)} {REDACTED}", text)
    text = _NAMED_SECRET_RE.sub(lambda match: f"{match.group(1)}{REDACTED}", text)
    return text


def safe_exception_summary(error: BaseException) -> str:
    """Keep the exception class and a redacted message, never request secrets."""
    return f"{type(error).__name__}: {redact_text(error)}"


class RedactingFormatter(logging.Formatter):
    """Last-line protection for normal messages and formatted tracebacks."""

    def format(self, record):
        return redact_text(super().format(record))
