"""Shared Steam evidence/cache budgets, never shared AI authorization."""
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import json
import time
from types import SimpleNamespace

from django.core.cache import cache
from sqlalchemy import select, insert, update, text, inspect

from app.alfador_tracker.database import session, engine
from app.alfador_ai import schema as s
from app.alfador_ai.protocol import opaque, digest


def record_link_generation(db, owner, steam_id):
    """Called after the profile UPDATE flush, in the same transaction.

    Before additive installation, preserve legacy linking. Delegated activity
    cannot be enabled without its tables; first use initializes a fresh epoch.
    """
    if not inspect(db.connection()).has_table(s.steam_links.name):
        return
    values = {'identity_digest': digest('steam-identity:' + str(steam_id or '')),
              'generation': opaque()}
    row = db.execute(select(s.steam_links).where(s.steam_links.c.owner_id == owner).with_for_update()).first()
    if row:
        db.execute(update(s.steam_links).where(s.steam_links.c.owner_id == owner).values(**values))
    else:
        db.execute(insert(s.steam_links).values(owner_id=owner, **values))


def owner_snapshot(owner):
    with session() as db:
        return snapshot_in(db, owner)


def snapshot_in(db, owner):
    from app.corvus_gateway.steam_activity import ActivityUnavailable
    suffix = ' FOR UPDATE' if db.bind.dialect.name != 'sqlite' else ''
    row = db.execute(text('SELECT id,steam_id,show_playing_status FROM web_users '
        'WHERE id=:id AND is_banned=0 AND is_disabled=0' + suffix), {'id': owner}).mappings().first()
    if not row:
        raise ActivityUnavailable('linked_identity_unavailable')
    linked = db.execute(select(s.steam_links).where(s.steam_links.c.owner_id == owner).with_for_update()).mappings().first()
    expected = digest('steam-identity:' + str(row['steam_id'] or ''))
    if not linked or linked['identity_digest'] != expected:
        record_link_generation(db, owner, row['steam_id'])
        linked = db.execute(select(s.steam_links).where(s.steam_links.c.owner_id == owner)).mappings().one()
    return SimpleNamespace(**dict(row), generation=linked['generation'])


@contextmanager
def named_lock(owner, namespace='ql:steam-activity:'):
    from app.corvus_gateway.steam_activity import ActivityUnavailable
    with engine().connect() as db:
        if db.execute(text('SELECT GET_LOCK(:name, 0)'), {'name': namespace + str(int(owner))}).scalar() != 1:
            raise ActivityUnavailable('activity_busy')
        try:
            yield
        finally:
            try:
                if db.execute(text('SELECT RELEASE_LOCK(:name)'), {'name': namespace + str(int(owner))}).scalar() != 1:
                    db.invalidate()
            except Exception:
                db.invalidate()
                raise


def budget_lock(owner):
    return named_lock(owner, 'ql:steam-activity-budget:')


def charge(key, limit, now, minimum_spacing=0):
    # Advisory owner lock serializes first inserts. Durable rows prevent normal
    # cache eviction/restart from resetting HTTP or upstream admission budgets.
    identity = digest('steam-budget:' + key)
    with session() as db:
        row = db.execute(select(s.steam_budgets).where(s.steam_budgets.c.key == identity).with_for_update()).mappings().first()
        events = json.loads(row['events']) if row else []
        if (not isinstance(events, list) or len(events) > 24 or
                any(type(stamp) not in (int, float) or stamp > now for stamp in events)):
            raise ValueError('invalid_budget_state')
        hits = [stamp for stamp in events if 0 <= now - stamp < 60]
        retry = 60 - (now - hits[0]) if len(hits) >= limit else 0
        if hits:
            retry = max(retry, minimum_spacing - (now - hits[-1]))
        if retry > 0:
            import math
            return min(60, max(1, math.ceil(retry)))
        values = {'events': json.dumps(hits + [now]), 'updated_at': int(now)}
        if row:
            db.execute(update(s.steam_budgets).where(s.steam_budgets.c.key == identity).values(**values))
        else:
            db.execute(insert(s.steam_budgets).values(key=identity, **values))
        return 0


def cache_key(snapshot):
    value = f'{snapshot.id}:{snapshot.steam_id}:{snapshot.generation}'
    return 'ql:steam-observation:v2:' + hashlib.sha256(value.encode()).hexdigest()


def upstream_failure(owner, now, reason=None):
    identity = digest('steam-budget:ql:steam-upstream:owner:' + str(owner))
    with session() as db:
        query = select(s.steam_budgets).where(s.steam_budgets.c.key == identity)
        row = db.execute(query.with_for_update() if reason is not None else query).mappings().first()
        if reason is not None:
            if not row:
                raise ValueError('missing_upstream_reservation')
            db.execute(update(s.steam_budgets).where(s.steam_budgets.c.key == identity).values(
                failure_until=int(now + 60), failure_reason=reason, updated_at=int(now)))
            return reason
        return row['failure_reason'] if row and row['failure_until'] > now else None


def read(actor, api_key, *, ai=False, grant_id=None):
    from app.corvus_gateway import steam_activity as legacy
    import requests
    started = time.monotonic()

    def project(payload):
        payload = deepcopy(payload)
        if ai:
            payload['schema'] = 'questlog.steam-activity.v2'
            payload['minimum_poll_interval_seconds'] = 15
            if payload['permission'] == 'permitted' and payload['availability'] == 'available' and payload['freshness'] == 'fresh':
                payload['retry_after_seconds'] = 15
        return payload

    def unknown(reason, status=503, retry=60):
        value = legacy._base(time.time(), reason=reason)
        value['retry_after_seconds'] = retry
        return project(value), status

    def finalize(payload, status, original):
        current = owner_snapshot(actor.id)
        if not current.steam_id:
            return project(legacy._base(time.time(), linked='unlinked', permission='denied', reason='steam_not_linked')), 200
        if not current.show_playing_status:
            return project(legacy._base(time.time(), permission='denied', reason='playing_status_disabled')), 200
        if (current.steam_id, current.generation) != (original.steam_id, original.generation):
            return unknown('linked_identity_unavailable')
        return project(payload), status

    try:
        original = owner_snapshot(actor.id)
        now = time.time()
        with budget_lock(actor.id):
            retry = charge('ql:steam-http:owner:' + str(actor.id), 24, now)
            retry = retry or charge(('ql:steam-http:grant:' + str(grant_id)) if ai else
                ('corvus:steam-activity:hits:' + str(actor.id)), 6, now)
        if retry:
            return unknown('owner_rate_limited', 429, retry)
        if not original.steam_id:
            return project(legacy._base(now, linked='unlinked', permission='denied', reason='steam_not_linked')), 200
        if not original.show_playing_status:
            return project(legacy._base(now, permission='denied', reason='playing_status_disabled')), 200
        import re
        if not re.fullmatch(r'[0-9]{17}', str(original.steam_id)):
            return unknown('linked_identity_unavailable')
        if not api_key:
            return unknown('steam_service_unconfigured')
        key = cache_key(original)

        def cached(entry, *, stale=False, reason=None):
            value = legacy._materialize(entry, time.time(), stale=stale)
            if reason:
                value['reason'] = reason
            return finalize(value, 503 if stale else 200, original)

        try:
            with legacy._owner_lock(actor.id):
                now = time.time()
                entry = cache.get(key)
                failure = upstream_failure(actor.id, now)
                age = now - entry['observed_epoch'] if entry else None
                # Old Corvus v1 continues cache-first refresh-at-60 behavior.
                if entry and 0 <= age < (30 if ai else 60) and not failure:
                    return cached(entry)
                if not failure:
                    attempts_key = 'ql:steam-upstream:owner:' + str(actor.id)
                    retry = charge(attempts_key, 2, now, minimum_spacing=30)
                    if retry:
                        if entry and 0 <= age < 60 and (not ai or 60 - age >= 23):
                            return cached(entry)
                        return unknown('activity_busy')
                    # The slot was durably reserved before upstream I/O.
                    try:
                        player = legacy._fetch_player(str(original.steam_id), api_key)
                        observed = time.time()
                        if player:
                            payload = legacy._parse_player(player, observed)
                            # Do not cache a result belonging to a replaced link.
                            result, status = finalize(payload, 200, original)
                            if status == 200 and result['permission'] not in ('denied',):
                                cache.set(key, {'payload': payload, 'observed_epoch': observed}, timeout=300)
                            return result, status
                        failure = 'steam_player_unavailable'
                    except requests.Timeout:
                        failure = 'steam_timeout'
                    except legacy.ActivityUnavailable as exc:
                        failure = exc.reason
                    except (requests.RequestException, ValueError, TypeError, AttributeError):
                        failure = 'steam_upstream_error'
                    upstream_failure(actor.id, time.time(), failure)
                if entry and time.time() - entry['observed_epoch'] <= 300:
                    return cached(entry, stale=True, reason=failure)
                value, status = unknown(failure)
                if failure == 'steam_player_unavailable':
                    value['permission'] = 'unknown'
                return finalize(value, status, original)
        except legacy.ActivityUnavailable as exc:
            if exc.reason != 'activity_busy':
                raise
            # The HTTP read was already charged, even when refresh is busy.
            while True:
                entry = cache.get(key)
                if entry:
                    age = time.time() - entry['observed_epoch']
                    if 0 <= age < 60 and (not ai or 60 - age >= 23) and not upstream_failure(actor.id, time.time()):
                        return cached(entry)
                if time.monotonic() >= started + 6:
                    return unknown('activity_busy')
                time.sleep(0.05)
    except legacy.ActivityUnavailable as exc:
        return unknown(exc.reason)
    except Exception:
        legacy.logger.warning('Shared Steam activity unavailable')
        return unknown('activity_storage_unavailable')
