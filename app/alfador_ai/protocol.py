"""Closed wire vocabulary and independently domain-separated secrets."""
import base64
import hashlib
import hmac
import re
import secrets
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from django.conf import settings

CLIENT = 'alfador-ai-windows'
AUDIENCE = 'alfador.core.ai.v1'
ISSUER = 'https://questlog.casual-heroes.com'
CONSENT = 'alfador-ai-connect-v1'
CONSENT_V2 = 'alfador-ai-connect-v2'
CONSENT_V3 = 'alfador-ai-connect-v3'
WORKLOAD = 'urn:alfador:workload:alfador-core-server-b'
SCOPES = ('ai:conversation', 'ai:observations')
ACTIVITY_SCOPE = 'ai:activity:read'
SCOPES_V2 = (*SCOPES, ACTIVITY_SCOPE)
RESEARCH_SCOPE = 'ai:research'
SCOPES_V3 = (*SCOPES_V2, RESEARCH_SCOPE)
ACCESS_SECONDS = 600
IDLE_SECONDS = 30 * 86400
ABSOLUTE_SECONDS = 90 * 86400
TOKEN_RE = re.compile(r'[A-Za-z0-9_-]{43,512}\Z')
DEVICE_RE = re.compile(r'[A-Za-z0-9._:-]{1,128}\Z')


class Denied(ValueError):
    def __init__(self, code='invalid_request', status=400, persist=False):
        self.code, self.status, self.persist = code, status, persist
        super().__init__(code)


def opaque():
    return secrets.token_urlsafe(32)


def digest(value):
    return hmac.new(settings.SECRET_KEY.encode(), ('alfador-ai-v1:' + value).encode(), hashlib.sha256).hexdigest()


def cipher():
    key = hmac.new(settings.SECRET_KEY.encode(), b'alfador-ai-state-v1', hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def fields(data, allowed, required=None):
    if not isinstance(data, dict) or set(data) - set(allowed) or set(required if required is not None else allowed) - set(data):
        raise Denied()
    if any(not isinstance(v, str) or len(v) > 1024 for v in data.values()):
        raise Denied()


def redirect(value):
    if not isinstance(value, str) or len(value) > 200:
        raise Denied('invalid_redirect_uri')
    try:
        uri = urlsplit(value)
        port = uri.port
    except ValueError:
        raise Denied('invalid_redirect_uri') from None
    if (not port or not 1024 <= port <= 65535
            or value != f'http://127.0.0.1:{port}/alfador-ai/callback'):
        raise Denied('invalid_redirect_uri')
    return value


def scopes(value, consent_version=CONSENT):
    allowed = (SCOPES if consent_version == CONSENT else SCOPES_V2 if consent_version == CONSENT_V2
               else SCOPES_V3 if consent_version == CONSENT_V3 else ())
    values = value.split(' ')
    if not allowed or len(set(values)) != len(values) or SCOPES[0] not in values or any(v not in allowed for v in values):
        raise Denied('invalid_scope')
    return ' '.join(s for s in allowed if s in values)


def challenge(verifier):
    if not re.fullmatch(r'[A-Za-z0-9._~-]{43,128}', verifier):
        raise Denied('invalid_grant')
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()
