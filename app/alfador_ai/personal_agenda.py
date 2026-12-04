"""Read only the separately authorized Google Calendar selected by the owner."""
from datetime import date, datetime, time, timedelta
from hmac import compare_digest
from urllib.parse import quote

import httpx
from cryptography.fernet import InvalidToken
from django.conf import settings
from django.http import HttpResponseBadRequest, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_http_methods
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.alfador_tracker.database import session
from . import gmail_views as oauth, personal_read, reminders, service
from .calendar_sync import API
from .gmail_delivery import refresh_headers
from .gmail_oauth import Unavailable, google_json
from .protocol import Denied
from .web_body import owner_only


def credential(db, owner):
    return db.execute(select(oauth.grants.c.credential).where(
        oauth.key(oauth.grants, owner, 'agenda'))).scalar_one_or_none()


def panel(owner, consent):
    if oauth.config('agenda') is None:
        return {'configured': False}
    try:
        with session() as db:
            encrypted = credential(db, owner)
    except SQLAlchemyError:
        return {'configured': True, 'unavailable': True}
    chosen = consent or {}
    matching = encrypted and chosen.get('calendar_grant') == oauth.hashed(encrypted)
    return {'configured': True, 'connected': bool(encrypted),
            'calendar_name': chosen.get('calendar_name') if matching else None}


def source(db, owner, consent):
    config, encrypted = oauth.config('agenda'), credential(db, owner)
    if not config or not encrypted or not consent or not consent['calendar_id']:
        reminders.fail('disconnected', 409)
    digest = oauth.hashed(encrypted)
    if not compare_digest(digest, consent['calendar_grant'] or ''):
        reminders.fail('disconnected', 409)
    return config, encrypted, consent['calendar_id']


def current(db, owner, original):
    try:
        return source(db, owner, personal_read.selection(db, owner)) == original
    except Denied:
        return False


def readable(client, headers):
    options = {}
    params = {'minAccessRole': 'reader', 'maxResults': 50,
              'fields': 'items(id,summary,summaryOverride,accessRole,deleted,primary),nextPageToken'}
    for _ in range(4):
        reply = google_json(client, 'GET', API + '/users/me/calendarList',
                            headers=headers, params=params, request_timeout=3)
        for entry in reply.get('items', []):
            identity = entry.get('id')
            title = next((label.strip() for label in (entry.get('summaryOverride'), entry.get('summary'))
                          if isinstance(label, str) and label.strip()), '')
            if not title and entry.get('primary') is True:
                title = 'Primary calendar'
            if (entry.get('accessRole') in {'reader', 'writer', 'owner'} and not entry.get('deleted')
                    and isinstance(identity, str) and 0 < len(identity) <= 768
                    and title):
                options[identity] = title[:240]
        page = reply.get('nextPageToken')
        if not isinstance(page, str) or not 0 < len(page) <= 768:
            break
        params['pageToken'] = page
    return options


def picker_choices(owner: int) -> list[tuple[str, str]] | None:
    config = oauth.config('agenda')
    if config is None:
        return None
    try:
        with session() as db:
            encrypted = credential(db, owner)
        if not encrypted:
            return None
        with httpx.Client() as client:
            options = readable(client, refresh_headers(client, config, 'agenda', encrypted))
        with session() as db:
            if credential(db, owner) != encrypted:
                return None
        return list(options.items())
    except (SQLAlchemyError, Denied, Unavailable, InvalidToken, TypeError, AttributeError):
        return None


@require_http_methods(['GET', 'POST'])
@never_cache
@owner_only
@csrf_protect
def choose(request):
    if request.method == 'GET':
        return oauth.returned('choose', agenda=True)
    owner, config = request.web_user.id, oauth.config('agenda')
    if config is None:
        return oauth.returned('failed', agenda=True)
    values = request.POST.getlist('calendar_id')
    if len(values) != 1 or not 0 < len(values[0]) <= 768:
        return HttpResponseBadRequest('Select one calendar.')
    try:
        with session() as db:
            encrypted = credential(db, owner)
        if not encrypted:
            return oauth.returned('failed', agenda=True)
        with httpx.Client() as client:
            options = readable(client, refresh_headers(client, config, 'agenda', encrypted))
        calendar = values[0]
        if calendar not in options:
            return HttpResponseBadRequest('Select an authorized calendar.')
        with session() as db:
            # Serialize with OAuth revocation before checking the credential.
            service.account(db, owner)
            if credential(db, owner) != encrypted:
                return oauth.returned('expired', agenda=True)
            personal_read.save_selection(db, owner, calendar_id=calendar,
                calendar_name=options[calendar], calendar_grant=oauth.hashed(encrypted))
            service.audit(db, 'agenda_selection', owner=owner)
        return oauth.returned('saved', agenda=True)
    except (SQLAlchemyError, Denied, Unavailable, InvalidToken, TypeError, AttributeError):
        return oauth.returned('failed', agenda=True)


def event_fields(item, zone):
    if not isinstance(item, dict) or item.get('status') == 'cancelled':
        return None
    try:
        start, end = (item[key] for key in ('start', 'end'))
        all_day = 'date' in start
        if all_day:
            first, last = (date.fromisoformat(x['date']) for x in (start, end))
        else:
            first, last = (datetime.fromisoformat(x['dateTime']) for x in (start, end))
            if first.tzinfo is None or last.tzinfo is None:
                return None
            if last.timestamp() <= first.timestamp():
                return None
            first, last = (x.astimezone(zone) for x in (first, last))
        if all_day and last <= first:
            return None
    except (KeyError, TypeError, ValueError, OverflowError):
        return None
    name = 'Busy' if item.get('visibility') in ('private', 'confidential') else item.get('summary')
    title = ' '.join(name.split())[:240] if isinstance(name, str) else ''
    return {'title': title or 'Busy', 'start': first.isoformat(), 'end': last.isoformat(), 'all_day': all_day}


def events(approved_source, zone, chosen, days):
    config, encrypted, identity = approved_source
    params = {'timeMin': datetime.combine(chosen, time.min, zone).isoformat(),
              'timeMax': datetime.combine(chosen + timedelta(days=days), time.min, zone).isoformat(),
              'timeZone': zone.key, 'singleEvents': 'true', 'orderBy': 'startTime',
              'showDeleted': 'false', 'maxResults': 25,
              'fields': 'items(summary,start,end,status,visibility),nextPageToken'}
    url = API + '/calendars/' + quote(identity, safe='') + '/events'
    results = []
    partial = False
    try:
        with httpx.Client() as client:
            headers = refresh_headers(client, config, 'agenda', encrypted, request_timeout=3)
            for _ in range(2):
                reply = google_json(client, 'GET', url, headers=headers, params=params, request_timeout=3)
                items = reply.get('items', [])
                if not isinstance(items, list) or len(items) > params['maxResults']:
                    raise Unavailable('Unexpected agenda page')
                results.extend(event for item in items if (event := event_fields(item, zone)) is not None)
                page = reply.get('nextPageToken')
                partial = bool(page)
                if not isinstance(page, str) or not 0 < len(page) <= 768:
                    break
                params['pageToken'] = page
    except (Unavailable, InvalidToken, ValueError):
        reminders.fail('provider_unavailable', 503)
    return {'events': results, 'partial': partial, 'date': chosen.isoformat(), 'days': days, 'time_zone': zone.key}


@require_GET
@owner_only
def dashboard_agenda(request):
    """Render only the signed-in owner's selected calendar through the existing read grant."""
    from time import time as current_time
    from . import dashboard_personal

    owner = request.web_user.id
    now = int(current_time())
    try:
        with session() as db:
            consent = personal_read.selection(db, owner)
            approved = source(db, owner, consent)
            saved = dashboard_personal.read(db, owner) or {}
            zone, chosen, days = personal_read.window(
                saved, {'days': 7, 'time_zone': settings.TIME_ZONE}, 'read_agenda', now,
            )
            service.rate(db, f'dashboard-agenda:{owner}', 12, now)
        result = events(approved, zone, chosen, days)
        with session() as db:
            if not current(db, owner, approved):
                reminders.fail('disconnected', 409)
    except Denied as exc:
        return JsonResponse({'status': exc.code}, status=exc.status)
    except SQLAlchemyError:
        return JsonResponse({'status': 'unavailable'}, status=503)
    return JsonResponse({'status': 'ready', **result})
