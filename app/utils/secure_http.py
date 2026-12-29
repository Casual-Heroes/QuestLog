"""Small security boundary for credentialed outbound HTTP requests."""

from __future__ import annotations

import ipaddress
import json
from pathlib import Path
import subprocess
import sys
from urllib.parse import urlsplit

import requests

from app.utils import steam_measurement, steam_quota


class InsecureTransportError(ValueError):
    """Raised before a credential can be sent over an unsafe transport."""


def http_hostname(url: str) -> str:
    """Return the host of an HTTP(S) link without user information."""
    if not isinstance(url, str) or '\\' in url:
        return ''
    if any(character.isspace() or ord(character) < 32 or ord(character) == 127 for character in url):
        return ''
    try:
        parsed = urlsplit(url)
        if parsed.scheme in ('http', 'https') and parsed.username is None and parsed.password is None:
            return (parsed.hostname or '').rstrip('.')
    except ValueError:
        pass
    return ''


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
    steam_quota.reserve()
    steam_measurement.record_attempt()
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


def steam_owned_games_get(api_key: str, *, params=None, timeout=15, max_response_bytes=None):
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
    if max_response_bytes is not None:
        if type(max_response_bytes) is not int or not 1<=max_response_bytes<=8*1024*1024:
            raise ValueError('Invalid Steam response budget')
        try:
            payload=json.dumps({'params':request_params,'maximum':max_response_bytes}).encode()
            if len(payload)>32768:raise ValueError('Invalid Steam request')
            steam_quota.reserve()
            steam_measurement.record_attempt()
            result=subprocess.run([sys.executable,'-I',str(Path(__file__).with_name('steam_library_worker.py'))],
                input=payload,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=8,
                env={'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'},check=False)
            if result.returncode or len(result.stdout)>max_response_bytes*6+256:raise ValueError('Steam response budget exceeded')
            value=json.loads(result.stdout)
            if not isinstance(value,dict) or value.get('error') or type(value.get('status')) is not int or not isinstance(value.get('body'),str):
                raise ValueError('Invalid Steam response')
            body=value['body'].encode('utf-8')
            if len(body)>max_response_bytes:raise ValueError('Steam response budget exceeded')
            response=requests.Response()
            response.status_code=value['status']
            response._content=body
            response._content_consumed=True
            # No credential-bearing request/URL is attached to this response.
            return response
        except steam_quota.SteamUnavailable:
            raise
        except (OSError,subprocess.TimeoutExpired,ValueError):
            raise requests.RequestException('Steam library transport unavailable') from None
    steam_quota.reserve()
    steam_measurement.record_attempt()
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
