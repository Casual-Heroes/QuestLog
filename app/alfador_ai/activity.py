"""Per-grant authorization around a shared, non-authorizing Steam observation."""
from datetime import datetime
import time
from types import SimpleNamespace

from app.alfador_tracker.database import session
from app.questlog_web import steam_activity_shared as provider
from . import service
from .protocol import AUDIENCE, CONSENT_V2, CONSENT_V3, ACTIVITY_SCOPE, Denied, fields

ROUTE = '/api/v1/alfador-ai/steam-activity/'


def descriptor(enabled=False):
    return {
        'schema': 'questlog.alfador-ai.activity-manifest.v1', 'version': '1.0.1',
        'implemented': True, 'enabled': bool(enabled), 'method': 'POST', 'url': ROUTE,
        'required_scope': ACTIVITY_SCOPE, 'requires_scopes': ['ai:conversation', ACTIVITY_SCOPE],
        'consent_version': CONSENT_V2, 'introspection_schema': 'questlog.alfador-ai.introspection.v2',
        'response_schema': 'questlog.alfador-ai.steam-activity.v1', 'activity_schema': 'questlog.steam-activity.v2',
        'authentication': 'mutual_tls_and_independent_ai_grant', 'owner_bound': True,
        'request_fields': ['token', 'device_id', 'audience'], 'accepts_account_selectors': False,
        'tracker_credentials_accepted': False, 'corvus_credentials_accepted': False,
        'local_observation_permission_implied': False, 'writes': False,
        'minimum_poll_interval_seconds': 15, 'recommended_poll_interval_seconds': 15,
        'poll_schedule_anchor': 'request_start_monotonic', 'fresh_for_seconds': 60,
        'shared_refresh_after_age_seconds': 30, 'minimum_upstream_refresh_interval_seconds': 30,
        'maximum_upstream_requests_per_owner_per_rolling_minute': 2,
        'maximum_requests_per_owner_per_minute': 24, 'maximum_ai_requests_per_grant_per_minute': 6,
        'maximum_corvus_requests_per_owner_per_minute': 6,
        'http_cache_policy': 'private, no-store', 'request_maximum_bytes': 4096,
        'response_maximum_bytes': 16384, 'activity_worker_timeout_seconds': 10,
        'core_http_timeout_seconds': 8, 'core_wrapper_timeout_seconds': 9,
        'healthy_200_retry_after_header': False, 'cached_reads_extend_freshness': False,
        'v2_issuance_requires_verified_compatible_core_and_desktop': True,
        'enabled_is_not_live_owner_acceptance': True,
    }


def authorize(db, data, now):
    fields(data, {'token', 'device_id', 'audience'})
    if data['audience'] != AUDIENCE:
        raise Denied('invalid_token', 401)
    try:
        service.policy(db)
    except Denied:
        raise Denied('invalid_token', 401) from None
    # Check policy separately so disabled activity is not mistaken for offline.
    if not service.activity_enabled(db):
        raise Denied('activity_not_enabled', 403)
    try:
        grant, _ = service.grant_for(db, data['token'], 'access', data['device_id'], now)
    except Denied:
        raise Denied('invalid_token', 401) from None
    if grant['consent_version'] not in (CONSENT_V2, CONSENT_V3) or ACTIVITY_SCOPE not in grant['scopes'].split():
        raise Denied('insufficient_scope', 403)
    receipt = service.introspect(db, data, now)
    if not receipt.get('active'):
        raise Denied('invalid_token', 401)
    return grant['owner_id'], receipt


def read(data, api_key, request_id):
    with session() as db:
        owner, initial = authorize(db, data, int(time.time()))
        linked = provider.snapshot_in(db, owner)
    # No grant/account row lock or transaction survives across network I/O.
    observation, status = provider.read(SimpleNamespace(id=owner), api_key,
        ai=True, grant_id=initial['grant_id'])
    with session() as db:
        now = int(time.time())
        final_owner, final = authorize(db, data, now)
        if final_owner != owner or initial != final:
            raise Denied('invalid_token', 401)
        # Recheck preferences/link after the provider as well. A generation
        # change is never inferred from user prose or a stale actor cache.
        current = provider.snapshot_in(db, owner)
        if ((current.steam_id, current.generation, bool(current.show_playing_status)) !=
                (linked.steam_id, linked.generation, bool(linked.show_playing_status))):
            from app.corvus_gateway.steam_activity import _base
            reason = 'steam_not_linked' if not current.steam_id else 'playing_status_disabled' if not current.show_playing_status else 'linked_identity_unavailable'
            observation = _base(now, linked='unlinked' if not current.steam_id else 'linked',
                permission='denied' if not current.steam_id or not current.show_playing_status else 'permitted', reason=reason)
            observation.update(schema='questlog.steam-activity.v2', minimum_poll_interval_seconds=15)
            status = 200 if observation['permission'] == 'denied' else 503
        count = service.rate(db, 'activity-metrics:' + final['grant_id'], 3600, now)
        if count == 1:
            service.audit(db, 'activity_window', owner=owner, grant=final['grant_id'], request_id=request_id, now=now)
    deadline = None
    if (observation['permission'] == 'permitted' and observation['availability'] == 'available'
            and observation['freshness'] == 'fresh' and observation['observed_at']):
        observed = datetime.fromisoformat(observation['observed_at'].replace('Z', '+00:00')).timestamp()
        candidate = min(int(observed + 60), final['expires_at'])
        if observed <= now + 5 and candidate > now:
            deadline = candidate
        else:
            observation = {**observation, 'activity': 'unknown', 'game': None,
                'freshness': 'stale', 'availability': 'unavailable', 'reason': 'refresh_unavailable'}
            status = 503
    receipt = {key: value for key, value in final.items() if key not in ('schema', 'active')}
    return {**receipt, 'schema': ('questlog.alfador-ai.steam-activity.v2' if final['consent_version'] == CONSENT_V3
        else 'questlog.alfador-ai.steam-activity.v1'), 'authorized': True,
        'authorized_at': now, 'activity_fresh_until': deadline, 'activity': observation,
        'next_poll_after_seconds': 15 if status == 200 else max(15, min(60, observation['retry_after_seconds']))}, status
