"""Owner-controlled, read-only publication of FFXIV Journey progress."""

import hashlib
import json
import re
import secrets
import time
from datetime import datetime, timezone
from urllib.parse import urlencode

from django.http import HttpResponse, HttpResponseNotFound
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe
from django_ratelimit.decorators import ratelimit
from sqlalchemy import BigInteger, Boolean, Column, MetaData, String, Table, column, delete, func, inspect, insert, or_, select, table, text, update
from sqlalchemy.exc import SQLAlchemyError

from app.db import get_db_session
from app.journeys.state import SOURCE_SOULSLIKE, load_journey_state
from app.questlog_web.helpers import get_web_user
from app.questlog_web.models import WebUser
from . import labels, progress, schema, service
from .duty_catalog import DUTY_CATEGORIES

metadata = MetaData()
shares = Table(
    'web_ffxiv_journey_shares', metadata,
    Column('source_id', BigInteger, primary_key=True, autoincrement=False),
    Column('owner_id', BigInteger, nullable=False),
    Column('source_digest', String(64), nullable=False),
    Column('share_id', String(43), nullable=True, unique=True),
    Column('include_watchlist', Boolean, nullable=False),
    **schema.OPTIONS,
)
PAGE_SIZE = 50
SHARE_ID = re.compile(r'[A-Za-z0-9_-]{43}')


def schema_available(db):
    return inspect(db.connection()).has_table(shares.name)


def owner_share(db, row):
    available = schema_available(db)
    share = _owner_share(db, row) if available else None
    return {
        'available': available,
        'is_public': bool(row['is_public']),
        'include_watchlist': bool(share and share['include_watchlist']),
        'invite_path': reverse('ffxiv_journey_invite', args=[share['share_id']])
        if share and share['share_id'] and not row['is_public'] else None,
    }


def _source_digest(token):
    return hashlib.sha256(token.encode('utf-8')).hexdigest()


def _share_row(db, source_id):
    return db.execute(select(shares).where(shares.c.source_id == source_id)).mappings().first()


def _same_journey(share, row):
    return bool(share and share['owner_id'] == row['user_id']
                and share['source_digest'] == _source_digest(row['session_token']))


def _owner_share(db, row):
    share = _share_row(db, row['id'])
    return share if _same_journey(share, row) else None


def save_visibility(db, row, *, public, include_watchlist=None):
    """Change canonical visibility under the owner's existing Journey lock."""
    available = schema_available(db)
    if include_watchlist and not available:
        raise ValueError('Watchlist sharing is temporarily unavailable.')
    if available:
        _save_options(db, row, include_watchlist=include_watchlist,
                      invite=None if public or row['is_public'] else _KEEP_INVITE)
    db.execute(text(
        'UPDATE sl_collection_sessions SET is_public=:public WHERE id=:id AND user_id=:owner'
    ), {'public': int(public), 'id': row['id'], 'owner': row['user_id']})


_KEEP_INVITE = object()


def _save_options(db, row, *, include_watchlist=None, invite=_KEEP_INVITE):
    existing = _share_row(db, row['id'])
    values = {}
    if include_watchlist is not None:
        values['include_watchlist'] = include_watchlist
    if invite is not _KEEP_INVITE:
        values['share_id'] = invite
    if _same_journey(existing, row):
        if values:
            db.execute(update(shares).where(shares.c.source_id == row['id']).values(**values))
        return
    if not any(values.values()):
        return
    if existing:
        db.execute(delete(shares).where(shares.c.source_id == row['id']))
    values.setdefault('include_watchlist', False)
    db.execute(insert(shares).values(
        source_id=row['id'], owner_id=row['user_id'], source_digest=_source_digest(row['session_token']),
        **values,
    ))


def save_private_invite(db, row, *, create):
    if row['is_public'] or not schema_available(db):
        raise ValueError('Invite codes are available for private Journeys.')
    existing = _owner_share(db, row)
    if create and existing and existing['share_id']:
        return
    _save_options(db, row, invite=secrets.token_urlsafe(32) if create else None)


def canonical_row(db, *, token=None, source_id=None):
    return db.execute(text(
        'SELECT s.id, s.user_id, s.session_token, s.build_name, s.is_public, s.ended_at, '
        's.death_count, s.lifetime_playtime_sec, u.is_banned, u.is_disabled '
        'FROM sl_collection_sessions s JOIN web_users u ON u.id=s.user_id '
        "WHERE s.game='ffxiv' AND COALESCE(s.is_archived,0)!=2 AND "
        + ('s.session_token=:identity' if token is not None else 's.id=:identity')
    ), {'identity': token if token is not None else source_id}).mappings().first()


def public_directory_rows(db, *, completed_after: int):
    """List published FFXIV Journeys using only their public summary fields."""
    journeys = table(
        'sl_collection_sessions',
        *(column(name) for name in (
            'id', 'user_id', 'session_token', 'build_name', 'game', 'is_public',
            'is_archived', 'started_at', 'ended_at', 'death_count', 'lifetime_playtime_sec',
        )),
    )
    journey = journeys.c
    owners = WebUser.__table__
    owner = owners.c
    query = (
        select(journey.session_token, journey.build_name, journey.ended_at,
               journey.death_count, journey.lifetime_playtime_sec, owner.username, owner.avatar_url)
        .select_from(journeys.join(owners, owner.id == journey.user_id))
        .where(
            journey.game == 'ffxiv', journey.is_public == 1,
            func.coalesce(journey.is_archived, 0) == 0,
            func.coalesce(owner.is_banned, False).is_(False),
            func.coalesce(owner.is_disabled, False).is_(False),
            func.length(journey.session_token).between(16, 100),
            or_(journey.ended_at.is_(None), journey.ended_at > completed_after),
        )
        .order_by(journey.ended_at.is_(None).desc(), journey.started_at.desc(), journey.id.desc())
        .limit(PAGE_SIZE)
    )
    return db.execute(query).mappings().all()


def _achievement(name, current, target, completed):
    return {'name': name, 'current': current, 'target': target, 'completed': bool(completed)}


def _watchlist(db, snapshot, query, page):
    watch, catalog = schema.watch, schema.catalog
    rows = select(watch.c.achievement_id, watch.c.current, watch.c.target, watch.c.completed,
                  catalog.c.name).select_from(watch.outerjoin(catalog, watch.c.achievement_id == catalog.c.achievement_id))
    rows = rows.where(watch.c.snapshot_id == snapshot['id'])
    if query:
        fallback_ids = [int(key) for key, name in labels.tables().get('Achievement', {}).items()
                        if query in name.casefold()]
        rows = rows.where(or_(
            func.lower(catalog.c.name).contains(query, autoescape=True),
            catalog.c.name.is_(None) & watch.c.achievement_id.in_(fallback_ids),
        ))
    items = db.execute(rows.order_by(watch.c.achievement_id).offset(page * PAGE_SIZE).limit(PAGE_SIZE + 1)).mappings().all()
    return [
        _achievement(row['name'] or labels.label('Achievement', row['achievement_id']),
                     row['current'], row['target'], row['completed'])
        for row in items[:PAGE_SIZE]
    ], len(items) > PAGE_SIZE


def _public_moments(db, source_id, *, duties_only=False):
    receipts = schema.receipts
    completed = receipts.c.payload.like('%"kind":"duty_completed"%')
    relevant = completed if duties_only else or_(
        completed, receipts.c.payload.like('%"kind":"player_died"%'),
    )
    rows = db.execute(select(receipts.c.created_at, receipts.c.payload).where(
        receipts.c.journey_id == source_id, relevant,
    ).order_by(receipts.c.created_at.desc(), receipts.c.operation_id.desc())
        .limit(10 if duties_only else 20)).mappings()
    moments = []
    for record in rows:
        event = json.loads(record['payload']).get('event', {})
        kind = event.get('kind')
        date = datetime.fromtimestamp(record['created_at'], timezone.utc).date()
        if kind == 'duty_completed':
            name = labels.label('ContentFinderCondition', event.get('duty_id'))
            title = f'Completed {name}' if name else 'Duty completed'
        elif kind == 'player_died' and not duties_only:
            title = 'Personal death reported'
        else:
            continue
        moments.append({'title': title, 'date': date})
    return moments


_DUTY_GROUP = {identity: group for group, identities in DUTY_CATEGORIES.items() for identity in identities}


def duty_groups(db, source, now, *, authorized=False):
    if source is None or not (authorized or service.source_authorized(db, source, now)):
        return {}
    receipts = schema.receipts
    duty = func.json_extract(receipts.c.payload, '$.event.duty_id')
    latest = func.max(receipts.c.created_at)
    rows = db.execute(select(duty, latest, func.count()).where(
        receipts.c.journey_id == source['id'], receipts.c.payload.like('%"kind":"duty_completed"%'),
    ).group_by(duty).order_by(latest.desc(), duty)).all()
    groups = {name: [] for name in ('Dungeons', 'Raids', 'Trials', 'Alliance raids', 'Other recorded duties')}
    for identity, recorded_at, count in rows:
        if not str(identity).isdigit():
            continue
        identity = int(identity)
        groups[_DUTY_GROUP.get(identity, 'Other recorded duties')].append({
            'name': labels.label('ContentFinderCondition', identity) or 'Name unavailable',
            'date': datetime.fromtimestamp(recorded_at, timezone.utc).date(),
            'count': count,
        })
    return {name: results for name, results in groups.items() if results}


def public_context(db, row, query, page, now, *, share=None, params=None):
    share = share or (_owner_share(db, row) if schema_available(db) else None)
    show_watchlist = bool(share and share['include_watchlist'])
    plan = load_journey_state(db, source_type=SOURCE_SOULSLIKE, source_id=row['session_token'],
                             owner_user_id=row['user_id'], is_owner=False)
    minutes = max(0, int(row['lifetime_playtime_sec'] or 0)) // 60
    hours, minutes = divmod(minutes, 60)
    context = {
        'journey_name': row['build_name'], 'show_watchlist': show_watchlist,
        'ended': row['ended_at'] is not None, 'playtime_hours': hours,
        'playtime_minutes': minutes, 'deaths': row['death_count'] or 0,
        'current_goal': plan['current_goal'], 'next_action': plan['next_action'],
        'journey_progress': progress.context(db, row, params=params),
        'queued_objectives': [item['title'] for item in plan['quest_queue']],
        'completed_objectives': [item['title'] for item in plan['completed_objectives']],
        'moments': [], 'completed_duties': [], 'duty_groups': {},
        'goals': [], 'watch_rows': [], 'watch_status': 'unavailable', 'has_next': False,
    }

    # Only exact owner-bound Tracker evidence is eligible for public projection.
    # Import locally because the owner workspace also uses this module.
    from .workspace import extension

    source = extension(db, row)
    if source is None or not service.source_authorized(db, source, now):
        return context
    context['moments'] = _public_moments(db, source['id'])
    context['completed_duties'] = _public_moments(db, source['id'], duties_only=True)
    context['duty_groups'] = duty_groups(db, source, now, authorized=True)

    for goal in service.goal_projection(db, source, now)['results']:
        entry = _achievement(goal['name'] or labels.label('Achievement', goal['achievement_id']),
                             goal['current'], goal['target'], goal['completed'])
        entry['status'] = 'current' if goal['fresh'] else (
            'saved' if goal['observed_at'] is not None else 'unavailable'
        )
        context['goals'].append(entry)

    if not show_watchlist or not source['active_snapshot']:
        return context
    snapshot = db.execute(select(schema.snapshots).where(
        schema.snapshots.c.id == source['active_snapshot'], schema.snapshots.c.journey_id == source['id'],
        schema.snapshots.c.status == 'committed', schema.snapshots.c.complete.is_(True),
    )).mappings().first()
    if snapshot is not None:
        context['watch_status'] = ('current' if service.snapshot_is_current(snapshot, json.loads(source['state']), now)
                                   else 'saved')
        context['watch_rows'], context['has_next'] = _watchlist(db, snapshot, query, page)
    return context


def render_view(request, db, row, *, share=None):
    if request.GET.get('collection_fragment') == '1':
        return progress.render_collection_fragment(request, db, row)
    query = request.GET.get('q', '').strip()
    raw_page = request.GET.get('page', '0')
    if len(query) > 80 or not re.fullmatch(r'[0-9]{1,5}', raw_page):
        return HttpResponse('Invalid watchlist search.', status=400)
    page = int(raw_page)
    context = public_context(db, row, query.casefold(), page, int(time.time()), share=share, params=request.GET)
    context.update(web_user=request.web_user, search_query=query, page_number=page, active_page='ffxiv_tools',
                   preview_public_journey=(share is None and bool(row['is_public'])),
                   next_url='?' + urlencode({'page': page + 1, 'q': query}),
                   previous_url='?' + urlencode({'page': max(0, page - 1), 'q': query}))
    response = render(request, 'questlog_web/ffxiv_public_journey.html', context)
    response['X-Robots-Tag'] = 'noindex'
    response['Referrer-Policy'] = 'no-referrer'
    return response


@never_cache
@require_safe
@ratelimit(key='ip', rate='90/m', block=True)
def private_invite(request, share_id):
    if not SHARE_ID.fullmatch(share_id):
        return HttpResponseNotFound('Shared Journey unavailable.')
    request.web_user = get_web_user(request)
    try:
        with get_db_session() as db:
            if not schema_available(db):
                return HttpResponseNotFound('Shared Journey unavailable.')
            share = db.execute(select(shares).where(shares.c.share_id == share_id)).mappings().first()
            row = canonical_row(db, source_id=share['source_id']) if share else None
            if not row or row['is_public'] or row['is_banned'] or row['is_disabled'] or not _same_journey(share, row):
                return HttpResponseNotFound('Shared Journey unavailable.')
            return render_view(request, db, row, share=share)
    except SQLAlchemyError:
        return HttpResponse('Shared Journey temporarily unavailable.', status=503)
