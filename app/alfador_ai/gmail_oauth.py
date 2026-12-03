"""Google OAuth exchange for separately authorized Gmail capabilities."""
from base64 import urlsafe_b64encode
from dataclasses import dataclass, field
from hashlib import sha256
import re
from secrets import token_urlsafe
from urllib.parse import urlencode, urlsplit

import httpx

SCOPES = {
    'read': 'https://www.googleapis.com/auth/gmail.readonly',
    'reminders': 'https://www.googleapis.com/auth/gmail.send',
    'youtube': ('https://www.googleapis.com/auth/youtube.readonly '
                'https://www.googleapis.com/auth/yt-analytics.readonly '
                'https://www.googleapis.com/auth/yt-analytics-monetary.readonly'),
    'agenda': ('https://www.googleapis.com/auth/calendar.calendarlist.readonly '
               'https://www.googleapis.com/auth/calendar.events.readonly'),
    'calendar': ('https://www.googleapis.com/auth/calendar.calendarlist.readonly '
                 'https://www.googleapis.com/auth/calendar.events'),
}
AUTHORIZE = 'https://accounts.google.com/o/oauth2/v2/auth'
GOOGLE_TOKEN_ENDPOINT = 'https://oauth2.googleapis.com/token'
IDENTITY = 'https://openidconnect.googleapis.com/v1/userinfo'
EMAIL = re.compile(r'[^\s@<>]+@[^\s@<>]+')


@dataclass(frozen=True)
class ClientConfig:
    client_id: str
    client_secret: str = field(repr=False)
    redirect_uri: str

    def __post_init__(self):
        url = urlsplit(self.redirect_uri)
        if (not self.client_id or not self.client_secret or url.scheme != 'https'
                or not url.hostname or url.username or url.password or url.fragment or url.query):
            raise ValueError('A Google web client and exact HTTPS callback are required')


@dataclass(frozen=True)
class Consent:
    url: str = field(repr=False)
    state: str = field(repr=False)
    verifier: str = field(repr=False)


@dataclass(frozen=True)
class Grant:
    subject: str
    mailbox: str = field(repr=False)
    refresh: str = field(repr=False)


def begin(config, capability):
    state, verifier = token_urlsafe(32), token_urlsafe(48)
    challenge = urlsafe_b64encode(sha256(verifier.encode('ascii')).digest()).rstrip(b'=').decode('ascii')
    url = AUTHORIZE + '?' + urlencode({
        'client_id': config.client_id, 'redirect_uri': config.redirect_uri,
        'response_type': 'code', 'scope': 'openid email ' + SCOPES[capability],
        'state': state, 'access_type': 'offline', 'prompt': 'consent select_account',
        'include_granted_scopes': 'false', 'code_challenge': challenge,
        'code_challenge_method': 'S256',
    })
    return Consent(url, state, verifier)


class Unavailable(Exception):
    pass


def google_json(client, method, url, *, request_timeout=8, **kwargs):
    try:
        response = client.request(method, url, timeout=request_timeout, follow_redirects=False, **kwargs)
        if response.status_code != 200 or len(response.content) > 32768:
            raise Unavailable('Google authorization was unavailable')
        data = response.json()
    except (httpx.HTTPError, ValueError):
        raise Unavailable('Google authorization was unavailable') from None
    if not isinstance(data, dict):
        raise Unavailable('Invalid Google authorization response')
    return data


def bounded_token(value):
    if not isinstance(value, str) or not 10 <= len(value) <= 8192 or any(c.isspace() for c in value):
        raise Unavailable('Google did not provide the required token')
    return value


def verify_scope(value, capability):
    if not isinstance(value, str):
        raise Unavailable('Google did not confirm Gmail scope')
    scopes = set(value.split())
    if capability in ('calendar', 'youtube', 'agenda'):
        api_scopes = scopes - {'openid', 'email', 'profile',
                               'https://www.googleapis.com/auth/userinfo.email',
                               'https://www.googleapis.com/auth/userinfo.profile'}
        if api_scopes != set(SCOPES[capability].split()):
            raise Unavailable('Google granted different API scopes')
        return
    gmail = {item for item in scopes if item.startswith('https://www.googleapis.com/auth/gmail.')}
    if gmail != {SCOPES[capability]} or 'https://mail.google.com/' in scopes:
        raise Unavailable('Google granted a different Gmail scope')


def exchange(client, config, capability, code, verifier):
    """Call only after consuming the owner-session-bound OAuth state."""
    tokens = google_json(client, 'POST', GOOGLE_TOKEN_ENDPOINT, data={
        'grant_type': 'authorization_code', 'code': bounded_token(code),
        'code_verifier': bounded_token(verifier), 'client_id': config.client_id,
        'client_secret': config.client_secret, 'redirect_uri': config.redirect_uri,
    })
    verify_scope(tokens.get('scope'), capability)
    access, refresh = bounded_token(tokens.get('access_token')), bounded_token(tokens.get('refresh_token'))
    identity = google_json(client, 'GET', IDENTITY, headers={'Authorization': 'Bearer ' + access})
    subject, mailbox = identity.get('sub'), identity.get('email')
    if (identity.get('email_verified') is not True or not isinstance(subject, str)
            or not re.fullmatch(r'[A-Za-z0-9_-]{1,255}', subject) or not isinstance(mailbox, str)
            or len(mailbox) > 254 or not EMAIL.fullmatch(mailbox)):
        raise Unavailable('Google did not confirm the owner mailbox')
    return Grant(subject, mailbox, refresh)
