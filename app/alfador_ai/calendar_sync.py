"""Sync future owner reminders to one explicitly selected writable calendar."""
from datetime import datetime, timedelta
from hashlib import sha256
import time
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx
from cryptography.fernet import InvalidToken
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import redirect
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from sqlalchemy import BigInteger, Column, String, Table, delete, insert, inspect, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.alfador_tracker.database import session
from . import gmail_views as oauth, service
from .gmail_delivery import access
from .gmail_oauth import Unavailable, google_json
from .protocol import Denied
from .web_body import owner_only

API = 'https://www.googleapis.com/calendar/v3'
targets = Table(
    'web_alfador_calendar_targets', oauth.metadata,
    Column('owner_id', BigInteger, primary_key=True),
    Column('calendar_id', String(768), nullable=False),
    Column('calendar_name', String(240), nullable=False),
    Column('grant_key', String(64), nullable=False), **oauth.mysql)
queue = Table(
    'web_alfador_calendar_queue', oauth.metadata,
    Column('reminder_id', String(32), primary_key=True),
    Column('owner_id', BigInteger, nullable=False, index=True),
    Column('calendar_id', String(768), nullable=False),
    Column('grant_key', String(64), nullable=False),
    Column('attempts', BigInteger, nullable=False),
    Column('retry_at', BigInteger, nullable=False),
    Column('status', String(16), nullable=False), **oauth.mysql)


def selection(db, owner):
    return db.execute(select(targets).where(targets.c.owner_id == owner)).mappings().first()


def credential(db, owner):
    grant = oauth.grants
    return db.execute(select(grant.c.credential).where(oauth.key(grant, owner, 'calendar'))).scalar_one_or_none()


def panel(owner):
    if oauth.config('calendar') is None:
        return None
    try:
        with session() as db:
            if not inspect(db.connection()).has_table(targets.name):
                return None
            connected = credential(db, owner)
            target = selection(db, owner) if connected else None
    except SQLAlchemyError:
        return None
    return {'connected': bool(connected),
            'calendar_name': target['calendar_name'] if target else None}


def writable(client, headers):
    page = None
    found = {}
    for _ in range(4):
        params = {'minAccessRole': 'writer', 'maxResults': 50,
                  'fields': 'items(id,summary,summaryOverride,accessRole,deleted,primary),nextPageToken'}
        if page:
            params['pageToken'] = page
        data = google_json(client, 'GET', API + '/users/me/calendarList',
                           headers=headers, params=params)
        for item in data.get('items', [])[:50]:
            key = item.get('id')
            name = next((label.strip() for label in (item.get('summaryOverride'), item.get('summary'))
                         if isinstance(label, str) and label.strip()), '')
            if not name and item.get('primary') is True:
                name = 'Primary calendar'
            if (not item.get('deleted') and item.get('accessRole') in ('owner', 'writer')
                    and isinstance(key, str) and 0 < len(key) <= 768
                    and name):
                found[key] = name[:240]
        page = data.get('nextPageToken')
        if not isinstance(page, str) or not page or len(page) > 768:
            break
    return found


def picker_choices(owner: int) -> list[tuple[str, str]] | None:
    try:
        with httpx.Client() as client, session() as db:
            grant, headers = access(client, db, owner, 'calendar')
            if grant is None:
                return None
            return list(writable(client, headers).items())
    except (SQLAlchemyError, Denied, Unavailable, InvalidToken, TypeError, AttributeError):
        return None


@require_http_methods(['GET', 'POST'])
@owner_only
@csrf_protect
def choose(request):
    if oauth.config('calendar') is None:
        raise Http404
    if request.method == 'GET':
        response = redirect('alfador_web_settings')
        response['Location'] += '?calendar=choose#calendar-settings'
        return response
    owner = request.web_user.id
    values = request.POST.getlist('calendar_id')
    if len(values) != 1 or not 0 < len(values[0]) <= 768:
        return HttpResponseBadRequest('Select a writable calendar.')
    try:
        with httpx.Client() as client, session() as db:
            grant, headers = access(client, db, owner, 'calendar')
            if grant is None:
                return oauth.returned('failed', calendar=True)
            authorized = writable(client, headers)
            grant_key = oauth.hashed(grant['credential'])
        selected = values[0]
        if selected not in authorized:
            return HttpResponseBadRequest('Select a writable calendar from Google.')
        with session() as db:
            service.account(db, owner)
            now = credential(db, owner)
            if now is None or oauth.hashed(now) != grant_key:
                return oauth.returned('expired', calendar=True)
            db.execute(delete(targets).where(targets.c.owner_id == owner))
            db.execute(insert(targets).values(owner_id=owner, calendar_id=selected,
                calendar_name=authorized[selected], grant_key=grant_key))
    except (SQLAlchemyError, Denied, Unavailable, InvalidToken, TypeError, AttributeError):
        return oauth.returned('failed', calendar=True)
    response = oauth.returned('saved', calendar=True)
    response['Location'] += '#calendar-settings'
    return response


def enqueue(db, owner, row):
    if oauth.config('calendar') is None:
        return
    if not inspect(db.connection()).has_table(targets.name):
        return
    target = selection(db, owner)
    if target is not None:
        db.execute(insert(queue).values(reminder_id=row['id'], owner_id=owner,
            calendar_id=target['calendar_id'], grant_key=target['grant_key'],
            attempts=0, retry_at=0, status='pending'))


def event_data(row):
    zone = ZoneInfo(row['time_zone'])
    start = datetime.fromtimestamp(row['due_at'], zone)
    event = sha256(('alfador-reminder:' + row['id']).encode()).hexdigest()
    return {
        'id': event, 'summary': row['label'], 'visibility': 'private',
        'transparency': 'transparent', 'reminders': {
            'useDefault': False, 'overrides': [{'method': 'popup', 'minutes': 0}],
        },
        'start': {'dateTime': start.isoformat(), 'timeZone': row['time_zone']},
        'end': {'dateTime': datetime.fromtimestamp(row['due_at'] + 900, zone).isoformat(),
                'timeZone': row['time_zone']},
        'extendedProperties': {'private': {'alfadorReminder': row['id']}},
    }


def write_event(client, headers, calendar, row):
    route = API + '/calendars/' + quote(calendar, safe='') + '/events'
    event = event_data(row)
    try:
        result = client.post(route, headers=headers, json=event, params={'sendUpdates': 'none'},
                             timeout=8, follow_redirects=False)
        if result.status_code == 409:
            confirmed = google_json(client, 'GET', route + '/' + event['id'], headers=headers,
                                    params={'fields': 'id,status,extendedProperties(private)'})
            return (confirmed.get('id') == event['id'] and confirmed.get('status') != 'cancelled'
                    and confirmed.get('extendedProperties', {}).get('private', {}).get('alfadorReminder') == row['id'])
        return result.status_code == 200 and result.json().get('id') == event['id']
    except (httpx.HTTPError, ValueError, TypeError, AttributeError):
        return False


def sync_one(owner, now=None):
    from .reminders import records

    if oauth.config('calendar') is None:
        return
    now = int(time.time()) if now is None else now
    with session() as db:
        service.account(db, owner)
        target = selection(db, owner)
        if not target:
            return
        match = (queue.c.owner_id == owner, queue.c.grant_key == target['grant_key'],
                 queue.c.calendar_id == target['calendar_id'], queue.c.status == 'pending')
        item = db.execute(select(queue.c.attempts, *records.c).select_from(
            queue.join(records, records.c.id == queue.c.reminder_id)).where(
            *match, queue.c.retry_at <= now, queue.c.attempts < 5,
            records.c.cancelled_at.is_(None),
            records.c.due_at > now - 600,
        ).order_by(queue.c.retry_at, records.c.due_at).limit(1)).mappings().first()
        if item is None:
            return
        binding = queue.c.reminder_id == item['id']
        db.execute(update(queue).where(binding).values(
            attempts=item['attempts'] + 1, retry_at=now + 60 * (item['attempts'] + 1)))
    try:
        with session() as db, httpx.Client() as client:
            grant, headers = access(client, db, owner, 'calendar')
            current = selection(db, owner)
            if (grant is None or oauth.hashed(grant['credential']) != target['grant_key']
                    or current != target or db.execute(select(records.c.cancelled_at).where(
                        records.c.id == item['id'])).scalar_one() is not None):
                return
            sent = write_event(client, headers, target['calendar_id'], item)
    except (Unavailable, InvalidToken, ValueError):
        return
    if sent:
        with session() as db:
            db.execute(update(queue).where(binding).values(status='synced'))
