"""Minimal owner-permitted Steam activity. No library/profile data leaves here."""

from contextlib import contextmanager
from copy import deepcopy
from datetime import datetime, timezone
from functools import wraps
import hashlib
import json
import logging
import re
import time

from django.core.cache import cache
from django.http import JsonResponse
import requests
from sqlalchemy import text

from app.db import get_engine
from app.questlog_web.soulslike_games import SOULSLIKE_GAMES
from .auth import CORVUS_READ_SCOPE, corvus_read_required
from .registry import GAME_ALIASES

SCHEMA = 'questlog.steam-activity.v1'
ROUTE = '/api/v1/corvus/me/steam-activity/'
POLL_SECONDS = 60
STALE_SECONDS = 300
MAX_REQUESTS_PER_MINUTE = 6
STEAM_URL = 'https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/'
MAX_BYTES = 16384
# Existing server-owned app mappings in questlog_web/landing_context.py.
OTHER_GAME_APPS = {
    1203620: ('enshrouded', 'Enshrouded'),
    39210: ('ffxiv', 'Final Fantasy XIV'),
    553850: ('helldivers_2', 'Helldivers 2'),
}
logger = logging.getLogger(__name__)


class ActivityUnavailable(Exception):
    """Fixed, non-sensitive reason codes only; never wrap upstream exceptions."""


def discovery():
    return {'method': 'GET', 'url': ROUTE, 'schema': SCHEMA,
            'required_scope': CORVUS_READ_SCOPE, 'owner_bound': True,
            'minimum_poll_interval_seconds': POLL_SECONDS,
            'fresh_for_seconds': POLL_SECONDS, 'stale_after_seconds': POLL_SECONDS,
            'maximum_stale_seconds': STALE_SECONDS,
            'maximum_requests_per_owner_per_minute': MAX_REQUESTS_PER_MINUTE,
            'http_cache_policy': 'private, no-store',
            'permission_source': 'linked_owner.show_playing_status',
            'accepts_account_selectors': False,
            'mod_detection': False}


def _iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat().replace('+00:00', 'Z')


def _base(now, *, linked='linked', permission='permitted', reason='unknown'):
    return {'schema': SCHEMA, 'account_link': linked, 'permission': permission,
            'availability': 'unavailable', 'activity': 'unknown', 'game': None,
            'reason': reason, 'observed_at': None, 'age_seconds': None,
            'freshness': 'unknown', 'checked_at': _iso(now),
            'minimum_poll_interval_seconds': POLL_SECONDS,
            'retry_after_seconds': POLL_SECONDS}


def _game(appid, name):
    matches = {GAME_ALIASES.get(g.key, g.key): g.name for g in SOULSLIKE_GAMES
               if g.is_available and g.steam_app_id == appid}
    if appid in OTHER_GAME_APPS:
        key, label = OTHER_GAME_APPS[appid]
        matches[key] = label
    ids = sorted(matches)
    # Steam cannot distinguish ER from ERR: never choose a mod from presence.
    key = ids[0] if len(ids) == 1 else None
    safe_name = re.sub(r'[\x00-\x1f\x7f]', '', name).strip()[:255] if isinstance(name, str) else ''
    return {'steam_app_id': appid, 'display_name': safe_name or matches.get(key),
            'questlog_game_id': key, 'questlog_game_candidates': ids,
            'mapping': 'supported' if key else 'ambiguous' if ids else 'unsupported'}


def _parse_player(player, now):
    result = _base(now)
    result.update(availability='available', observed_at=_iso(now),
                  age_seconds=0, freshness='fresh')
    gameid = str(player.get('gameid') or '')
    if gameid.isascii() and gameid.isdigit() and 0 < int(gameid) <= 4294967295:
        result.update(activity='playing', reason='visible_active_game',
                      game=_game(int(gameid), player.get('gameextrainfo')))
    elif player.get('communityvisibilitystate') in (1, 2):
        result.update(permission='privacy_limited', reason='profile_visibility_limited')
    else:
        # A public profile does not prove public game details or absence of play.
        result['reason'] = 'no_visible_active_game'
    return result


def _fetch_player(steam_id, api_key):
    """Fixed HTTPS origin, header key, no proxy/redirect, bounded streamed JSON."""
    started = time.monotonic()
    with requests.Session() as session:
        session.trust_env = False
        with session.get(STEAM_URL, params={'steamids': steam_id},
                         headers={'Accept': 'application/json', 'Accept-Encoding': 'identity',
                                  'x-webapi-key': api_key},
                         timeout=(2, 2), allow_redirects=False, stream=True) as response:
            if response.status_code == 429:
                raise ActivityUnavailable('steam_rate_limited')
            if response.status_code != 200:
                raise ActivityUnavailable('steam_upstream_error')
            if response.headers.get('Content-Encoding', 'identity').lower() not in ('', 'identity'):
                raise ActivityUnavailable('steam_invalid_response')
            chunks = bytearray()
            for chunk in response.iter_content(chunk_size=2048):
                chunks.extend(chunk)
                if len(chunks) > MAX_BYTES or time.monotonic() - started > 5:
                    raise ActivityUnavailable('steam_invalid_response')
            payload = json.loads(chunks)
    players = payload.get('response', {}).get('players') if isinstance(payload, dict) else None
    if not isinstance(players, list) or len(players) > 1:
        raise ActivityUnavailable('steam_invalid_response')
    if not players:
        return None
    player = players[0]
    if not isinstance(player, dict) or player.get('steamid') != steam_id:
        raise ActivityUnavailable('steam_invalid_response')
    return player


@contextmanager
def _owner_lock(owner_id):
    """Cross-worker, non-waiting MySQL lock; never use a process-local limiter."""
    name = 'ql:steam-activity:' + str(int(owner_id))
    with get_engine().connect() as db:
        if db.execute(text('SELECT GET_LOCK(:name, 0)'), {'name': name}).scalar() != 1:
            raise ActivityUnavailable('activity_busy')
        try:
            yield
        finally:
            try:
                released = db.execute(text('SELECT RELEASE_LOCK(:name)'), {'name': name}).scalar()
                if released != 1:
                    db.invalidate()
            except Exception:
                # Never return a possibly lock-owning physical connection to pool.
                db.invalidate()
                raise


def _materialize(entry, now, *, stale=False):
    result = deepcopy(entry['payload'])
    age = max(0, int(now - entry['observed_epoch']))
    result.update(age_seconds=age, checked_at=_iso(now),
                  freshness='stale' if stale or age >= POLL_SECONDS else 'fresh')
    if result.get('game') and result['freshness'] == 'fresh':
        game = result['game']
        result['game'] = _game(game['steam_app_id'], game.get('display_name'))
    if result['freshness'] == 'stale':
        # Historic evidence must never masquerade as current activity.
        result.update(activity='unknown', game=None, availability='unavailable',
                      reason='refresh_unavailable')
    return result


def activity_for_owner(actor, api_key):
    now = time.time()
    # Every request rechecks the freshly authenticated owner, before cache access.
    steam_id = getattr(actor, 'steam_id', None)
    if not steam_id:
        return _base(now, linked='unlinked', permission='denied', reason='steam_not_linked'), 200
    if not getattr(actor, 'show_playing_status', False):
        return _base(now, permission='denied', reason='playing_status_disabled'), 200
    if not re.fullmatch(r'\d{17}', str(steam_id), flags=re.ASCII):
        return _base(now, reason='linked_identity_unavailable'), 503
    if not api_key:
        return _base(now, reason='steam_service_unconfigured'), 503
    digest = hashlib.sha256(f'{actor.id}:{steam_id}'.encode()).hexdigest()
    key = 'corvus:steam-activity:v1:' + digest
    try:
        with _owner_lock(actor.id):
            hits_key = 'corvus:steam-activity:hits:' + str(int(actor.id))
            hits = [stamp for stamp in cache.get(hits_key, []) if now - stamp < 60]
            if len(hits) >= MAX_REQUESTS_PER_MINUTE:
                result = _base(now, reason='owner_rate_limited')
                result['retry_after_seconds'] = max(1, int(60 - (now - hits[0])) + 1)
                return result, 429
            cache.set(hits_key, hits + [now], timeout=60)
            entry = cache.get(key)
            if entry and now - entry['observed_epoch'] < POLL_SECONDS:
                return _materialize(entry, now), 200
            failure = cache.get(key + ':failure')
            if not failure:
                try:
                    player = _fetch_player(str(steam_id), api_key)
                    observed = time.time()
                    payload = _parse_player(player, observed) if player else _base(
                        observed, permission='unknown', reason='steam_player_unavailable')
                    if player:
                        fresh = {'payload': payload, 'observed_epoch': observed}
                        cache.set(key, fresh, timeout=STALE_SECONDS)
                        return payload, 200
                    failure = 'steam_player_unavailable'
                except requests.Timeout:
                    failure = 'steam_timeout'
                except ActivityUnavailable as error:
                    failure = str(error)
                except (requests.RequestException, ValueError, TypeError, AttributeError):
                    failure = 'steam_upstream_error'
                cache.set(key + ':failure', failure, timeout=POLL_SECONDS)
            if entry and now - entry['observed_epoch'] <= STALE_SECONDS:
                payload = _materialize(entry, now, stale=True)
                payload['reason'] = failure
                if failure == 'steam_player_unavailable':
                    payload['permission'] = 'unknown'
                return payload, 503
            return _base(now, permission='unknown' if failure == 'steam_player_unavailable' else 'permitted',
                         reason=failure), 503
    except ActivityUnavailable as error:
        return _base(now, reason=str(error)), 503
    except Exception:
        # Do not log exception objects/SQL/URLs containing linked Steam identity.
        logger.warning('Corvus Steam activity storage unavailable')
        return _base(now, reason='activity_storage_unavailable'), 503


def _private(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        response = view(request, *args, **kwargs)
        response['Cache-Control'] = 'private, no-store'
        response['Vary'] = 'Authorization'
        response['X-Content-Type-Options'] = 'nosniff'
        return response
    return wrapped


@_private
@corvus_read_required
def steam_activity(request):
    if request.GET or request.META.get('CONTENT_LENGTH', '') not in ('', '0'):
        return JsonResponse({'schema': SCHEMA, 'error': {
            'code': 'unexpected_parameters',
            'message': 'Steam activity takes no query parameters or request body.'}}, status=400)
    from app.questlog_web.helpers import STEAM_API_KEY
    result, status = activity_for_owner(request.corvus_principal.actor, STEAM_API_KEY)
    response = JsonResponse(result, status=status)
    response['Retry-After'] = str(result['retry_after_seconds'])
    return response
