"""Small security boundary for credentialed outbound HTTP requests."""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

import requests


class InsecureTransportError(ValueError):
    """Raised before a credential can be sent over an unsafe transport."""


def _is_loopback(hostname: str) -> bool:
    if hostname.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(hostname).is_loopback
    except ValueError:
        return False


def require_secure_transport(url: str, *, allow_loopback_http: bool = False) -> str:
    """Require HTTPS; optionally permit plain HTTP only on this machine.

    Loopback is the sole exception because packets do not leave the host.  LAN,
    public, malformed, user-info, and protocol-relative destinations fail
    closed before credentials are attached.
    """
    parsed = urlsplit(str(url or ""))
    if parsed.scheme == "https" and parsed.hostname:
        return url
    if (
        allow_loopback_http
        and parsed.scheme == "http"
        and parsed.hostname
        and _is_loopback(parsed.hostname)
    ):
        return url
    raise InsecureTransportError("Credentialed outbound requests require HTTPS")


def steam_api_get(url: str, api_key: str, *, params=None, timeout=10):
    """Call Valve without ever putting the Web API key in the URL.

    Valve officially supports ``x-webapi-key``.  Redirects are disabled so a
    credential cannot be forwarded to a different origin after a compromised
    or misconfigured upstream response.
    """
    require_secure_transport(url)
    parsed = urlsplit(url)
    if parsed.hostname != "api.steampowered.com":
        raise ValueError("Steam Web API requests must use api.steampowered.com")
    if not api_key:
        raise ValueError("Steam Web API key is required")
    return requests.get(
        url,
        params=dict(params or {}),
        headers={
            "Accept": "application/json",
            "x-webapi-key": api_key,
        },
        timeout=timeout,
        allow_redirects=False,
    )


def steam_owned_games_get(api_key: str, *, params=None, timeout=15):
    """Call Steam's GET-only owned-games endpoint with its user-key format.

    This is the sole, deliberately narrow exception to QuestLog's header-only
    API-key rule. The header form failed for QuestLog's personal key and this
    GET-only endpoint rejects POST bodies with HTTP 405. Use Valve's documented
    GET parameter while TLS, an exact destination, disabled redirects, and
    application-wide URL redaction contain the vendor-required risk.
    """
    url = "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/"
    require_secure_transport(url)
    parsed = urlsplit(url)
    if (
        parsed.hostname != "api.steampowered.com"
        or parsed.path != "/IPlayerService/GetOwnedGames/v1/"
        or parsed.port not in (None, 443)
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("Invalid Steam owned-games endpoint")
    if not api_key:
        raise ValueError("Steam Web API key is required")

    request_params = {
        name: value
        for name, value in dict(params or {}).items()
        if str(name).lower() != "key"
    }
    request_params["key"] = api_key
    return requests.get(
        url,
        params=request_params,
        headers={"Accept": "application/json"},
        timeout=timeout,
        allow_redirects=False,
    )


def google_api_headers(api_key: str, headers=None) -> dict:
    """Use Google's supported header form so API keys stay out of URLs."""
    result = dict(headers or {})
    if api_key:
        result["X-Goog-Api-Key"] = api_key
    return result
