"""Fixed protocol, strict input validation and purpose-separated cryptography."""
import base64
import hashlib
import hmac
import re
import secrets
from urllib.parse import urlsplit
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings

CLIENT = 'alfador-tracker-windows'
AUDIENCE = 'questlog.alfador-tracker.v1'
SCOPES = ('tracker:profile:read', 'tracker:builds:read', 'tracker:journeys:read')
BUILD_WRITE_SCOPE = 'tracker:builds:write'
JOURNEY_LIFECYCLE_SCOPE = 'tracker:journeys:lifecycle'
GAME_READ_SCOPE = 'tracker:data:read'
GAME_ANALYZE_SCOPE = 'tracker:data:calculate'
ENROLLMENT_SCOPE = 'tracker:enroll:write'
PLAY_CONTROL_SCOPE = 'tracker:timing'
PLAY_DEATH_SCOPE = 'tracker:deaths'
PLAY_PROGRESS_SCOPE = 'tracker:progress'
PLAY_ITEMS_SCOPE = 'tracker:collections'
RECOVERY_SCOPE = 'tracker:recover'
GAMEPLAY_SCOPES = (PLAY_CONTROL_SCOPE, PLAY_DEATH_SCOPE, PLAY_PROGRESS_SCOPE, PLAY_ITEMS_SCOPE)
SCOPE_STORAGE_MAX = 256
ALLOWED_SCOPES = (*SCOPES, BUILD_WRITE_SCOPE, JOURNEY_LIFECYCLE_SCOPE,
                  GAME_READ_SCOPE, GAME_ANALYZE_SCOPE, ENROLLMENT_SCOPE, *GAMEPLAY_SCOPES, RECOVERY_SCOPE)
ACCESS_SECONDS = 600
IDLE_SECONDS = 30 * 86400
ABSOLUTE_SECONDS = 90 * 86400
CALLBACK_PATH = '/alfador-tracker/callback'
ID_RE = re.compile(r'^[A-Za-z0-9_-]{22,80}$')
STATE_RE = re.compile(r'^[A-Za-z0-9_-]{43,128}$')
VERSION_RE = re.compile(r'^(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})\.(0|[1-9][0-9]{0,4})$')


class TrackerError(ValueError):
    def __init__(self, code, message='The Tracker request was rejected.', status=400, persist=False):
        self.code, self.message, self.status, self.persist = code, message, status, persist
        super().__init__(code)


def opaque():
    return secrets.token_urlsafe(24)


def digest(value):
    return hashlib.sha256(str(value).encode()).hexdigest()


def purpose_hash(purpose, value):
    return hmac.new(settings.SECRET_KEY.encode(), (purpose + ':' + str(value)).encode(), hashlib.sha256).hexdigest()


def cipher():
    key = hmac.new(settings.SECRET_KEY.encode(), b'alfador-tracker-state-encryption-v1', hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(key))


def decrypt_state(value):
    try:
        return cipher().decrypt(value.encode(), ttl=360).decode()
    except (InvalidToken, UnicodeError, ValueError):
        raise TrackerError('invalid_grant') from None


def challenge(verifier):
    if not re.fullmatch(r'[A-Za-z0-9._~-]{43,128}', str(verifier)):
        raise TrackerError('invalid_grant')
    return base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b'=').decode()


def scopes(value):
    selected = str(value).split(' ')
    if not selected or len(set(selected)) != len(selected) or any(v not in ALLOWED_SCOPES for v in selected):
        raise TrackerError('invalid_scope')
    if BUILD_WRITE_SCOPE in selected and SCOPES[1] not in selected:
        raise TrackerError('invalid_scope')
    if JOURNEY_LIFECYCLE_SCOPE in selected and SCOPES[2] not in selected:
        raise TrackerError('invalid_scope')
    if ENROLLMENT_SCOPE in selected and SCOPES[2] not in selected:
        raise TrackerError('invalid_scope')
    if RECOVERY_SCOPE in selected and SCOPES[2] not in selected:
        raise TrackerError('invalid_scope')
    if set(selected)&set(GAMEPLAY_SCOPES) and SCOPES[2] not in selected:
        raise TrackerError('invalid_scope')
    if set(selected)&{PLAY_DEATH_SCOPE,PLAY_PROGRESS_SCOPE,PLAY_ITEMS_SCOPE} and PLAY_CONTROL_SCOPE not in selected:
        raise TrackerError('invalid_scope')
    canonical = ' '.join(v for v in ALLOWED_SCOPES if v in selected)
    if len(canonical) > SCOPE_STORAGE_MAX:
        raise TrackerError('invalid_scope')
    return canonical


def redirect_uri(value):
    if not isinstance(value, str) or len(value) > 200 or any(ord(c) < 33 or ord(c) > 126 for c in value):
        raise TrackerError('invalid_redirect_uri')
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        raise TrackerError('invalid_redirect_uri') from None
    if (parsed.scheme != 'http' or parsed.hostname != '127.0.0.1'
            or parsed.path != CALLBACK_PATH or not port or not 1 <= port <= 65535
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.netloc != f'127.0.0.1:{port}'):
        raise TrackerError('invalid_redirect_uri')
    return value


def version(app, protocol, minimum):
    if not VERSION_RE.fullmatch(str(app)) or str(protocol) != '1':
        raise TrackerError('unsupported_version', 'A supported Alfador Tracker app/protocol version is required.', 426)
    if tuple(map(int, app.split('.'))) < tuple(map(int, minimum.split('.'))):
        raise TrackerError('unsupported_version', 'Update Alfador Desktop to a compatible release.', 426)


def exact_fields(data, allowed, required=()):
    if set(data) - set(allowed) or set(required) - set(data):
        raise TrackerError('invalid_request')


def identifier(value):
    if not ID_RE.fullmatch(str(value)):
        raise TrackerError('not_found', status=404)
    return str(value)
