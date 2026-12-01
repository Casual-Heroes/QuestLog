"""Log redaction for credentials, signed URLs, and authorization headers.

The formatter is deliberately installed at the logging boundary.  Individual
call sites should still avoid logging secrets, but this prevents a library
exception (notably ``requests`` including its prepared URL) from bypassing a
local safeguard.
"""

from __future__ import annotations

import logging
import re
import sys
from types import MethodType
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit, unquote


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
    "state", "transaction", "code_verifier", "code_challenge", "csrfmiddlewaretoken",
    "sessionid", "cookie", "set-cookie", "next", "redirect_uri",
}

_URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
_AUTH_RE = re.compile(r"(?i)\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+")
_NAMED_SECRET_RE = re.compile(
    r"(?i)([\"']?(?:access[_-]?token|api[_-]?key|apikey|authorization|"
    r"client[_-]?secret|id[_-]?token|password|refresh[_-]?token|secret|signature|token|"
    r"state|transaction|code(?:_verifier|_challenge)?|csrfmiddlewaretoken|sessionid|cookie|set-cookie|next|redirect_uri)"
    r"[\"']?\s*[:=]\s*)(?:\"[^\"\r\n]*\"|'[^'\r\n]*'|[^\s,;&}\]\"']+)"
)
_PERCENT_RE = re.compile(r'%([a-fA-F0-9]{2})')
_NONSPACE_RE = re.compile(r'\S+')
_TOKEN_RE = re.compile(r'\bqat[ar]_[A-Za-z0-9_-]{43}\b')
_HEADER_RE = re.compile(r'(?im)\b(Authorization|Proxy-Authorization|Cookie|Set-Cookie)\s*:\s*[^\r\n]*')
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

    try:
        hostname = parsed.hostname or ""
        port = f":{parsed.port}" if parsed.port else ""
    except ValueError:
        return REDACTED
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
    text = _TOKEN_RE.sub(REDACTED, text)
    text = _WEBHOOK_PATH_RE.sub(rf"\1{REDACTED}",text)
    return text


def redact_request_text(value) -> str:
    """Bounded error-stream boundary: no URL queries/fragments or credentials.

    Decode nested URL encoding before matching so relative/nested login targets
    cannot evade the formatter. Unusually deep or oversized input is replaced
    with an explicit metadata-only event, never a truncated secret prefix.
    This transforms logging copies only, not requests or stored application data.
    """
    text=str(value)
    if len(text)>131072:
        return '[REDACTED: oversized log payload]'
    def decode_structure(match):
        char=chr(int(match.group(1),16))
        # Never turn encoded data into a quote/whitespace boundary before it
        # has been removed: %22secret, %20secret and %0asecret are common evasions.
        return char if 32<ord(char)<127 and char not in '\"\'\\' else match.group(0)
    for _ in range(8):
        decoded=_PERCENT_RE.sub(decode_structure,text)
        if decoded==text:break
        text=decoded
    else:
        if _PERCENT_RE.sub(decode_structure,text)!=text:
            return '[REDACTED: excessive URL encoding]'
    def strip_query(match):
        token=match.group(0)
        positions=[pos for pos in (token.find('?'),token.find('#')) if pos>=0]
        if not positions:return token
        pos=min(positions)
        # Linear non-overlapping token scan, including // request targets.
        return token[:pos]+REDACTED if '/' in token[:pos] else token
    text=_NONSPACE_RE.sub(strip_query,text)
    # Queries are gone before decoding data delimiters. Normalize quoted JSON
    # copies too, so escaped key quotes cannot bypass named-field redaction.
    text=unquote(text,errors='replace')
    for _ in range(8):
        normalized=text.replace('\\"','"').replace("\\'", "'")
        if normalized==text:break
        text=normalized
    else:
        return '[REDACTED: excessive string escaping]'
    text=_HEADER_RE.sub(lambda m:m.group(1)+': '+REDACTED,text)
    return redact_text(text)


def safe_exception_summary(error: BaseException) -> str:
    """Keep the exception class and a redacted message, never request secrets."""
    return f"{type(error).__name__}: {redact_text(error)}"


class RedactingFormatter(logging.Formatter):
    """Last-line protection for normal messages and formatted tracebacks."""

    def format(self, record):
        return redact_text(super().format(record))


class RequestRedactingFormatter(logging.Formatter):
    """Sanitize the complete rendered message AND traceback, at each handler."""
    def format(self,record):
        try:
            return redact_request_text(super().format(record))
        except Exception as exc:
            # logging.Handler.handleError otherwise prints the original record.
            return '[logging_format_error] '+type(exc).__name__


class RequestFormatterWrapper(logging.Formatter):
    """Preserve an existing handler's timestamp/style while sanitizing output."""
    def __init__(self,original):
        super().__init__()
        self.original=original or logging.Formatter()
    def format(self,record):
        try:
            return redact_request_text(self.original.format(record))
        except Exception as exc:
            return '[logging_format_error] '+type(exc).__name__


def safe_handler_error(handler,record):
    """A failed write/flush must not print record.msg/args via handleError."""
    try:
        if sys.stderr:
            sys.stderr.write('[logging_sink_error] handler='+type(handler).__name__+'\n')
    except Exception:
        pass  # Never recurse or echo raw data when the fallback sink also fails.


class RequestStreamHandler(logging.StreamHandler):
    handleError=safe_handler_error


def protect_handler(handler):
    if not isinstance(handler.formatter,RequestFormatterWrapper):
        handler.setFormatter(RequestFormatterWrapper(handler.formatter))
    handler.handleError=MethodType(safe_handler_error,handler)
