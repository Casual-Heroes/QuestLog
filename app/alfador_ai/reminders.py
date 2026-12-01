"""Private, one-time reminders for the explicitly configured Alfador owner."""
from datetime import datetime
from hmac import compare_digest
import json
import os
import re
import time
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.http import Http404, JsonResponse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from sqlalchemy import BigInteger, Index, MetaData, String, Table, Column, UniqueConstraint, insert, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.alfador_tracker.database import session
from . import service
from .protocol import Denied, DEVICE_RE, SCOPES, TOKEN_RE

metadata = MetaData()
records = Table('web_alfador_reminders', metadata,
    Column('id', String(32), primary_key=True),
    Column('owner_id', BigInteger, nullable=False),
    Column('label', String(240), nullable=False),
    Column('due_at', BigInteger, nullable=False),
    Column('time_zone', String(64), nullable=False),
    Column('cancelled_at', BigInteger),
    Column('deduplication', String(64), nullable=False),
    UniqueConstraint('owner_id', 'deduplication', name='uq_alfador_reminder_operation'),
    Index('ix_alfador_reminder_due', 'owner_id', 'cancelled_at', 'due_at'),
    mysql_engine='InnoDB', mysql_charset='utf8mb4', mysql_collate='utf8mb4_bin')

SCHEMA = 'alfador.reminders.v1'


def owner_setting():
    raw = os.environ.get('ALFADOR_WEB_OWNER_ID', '')
    if (os.environ.get('ALFADOR_REMINDERS_ENABLED') == 'true'
            and re.fullmatch(r'[1-9][0-9]{0,18}', raw)):
        return int(raw)
    return None


def fail(code='invalid_request', status=400):
    raise Denied(code, status)


def fields(data, expected):
    if type(data) is not dict or data.keys() != set(expected):
        fail()


def label(value):
    if (type(value) is not str or not 1 <= len(value) <= 240
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in value)):
        fail()
    return ' '.join(value.split()) or fail()


def project(row, now):
    zone = ZoneInfo(row['time_zone'])
    return {'id': row['id'], 'label': row['label'], 'due_at': row['due_at'],
            'time_zone': row['time_zone'],
            'local_due': datetime.fromtimestamp(row['due_at'], zone).isoformat(timespec='minutes'),
            'status': 'cancelled' if row['cancelled_at'] is not None else 'due' if row['due_at'] <= now else 'scheduled'}


def listing(db, owner, now, *, due_only=False):
    from .reminder_completions import active_filter

    query = select(records).where(records.c.owner_id == owner, records.c.cancelled_at.is_(None),
                                  active_filter(db, owner, now, records))
    if due_only:
        query = query.where(records.c.due_at <= now)
    return [project(row, now) for row in db.execute(
        query.order_by(records.c.due_at, records.c.id).limit(25)).mappings()]


def perform(db, owner, operation, args, now):
    if operation == 'announcement_complete':
        from .reminder_completions import complete

        return complete(db, owner, args, now)
    if operation in {'announcement_next', 'announcement_claim', 'announcement_valid'}:
        from .reminder_announcements import operation as announce

        return announce(db, owner, operation, args, now)
    if operation == 'list':
        if type(args) is not dict or args.keys() - {'due_only'} or type(args.get('due_only', False)) is not bool:
            fail()
        return {'reminders': listing(db, owner, now, due_only=args.get('due_only', False))}
    if operation == 'delivery_options':
        from .reminder_delivery_choices import active, available

        fields(args, ())
        if not active(db):
            fail('delivery_unavailable', 503)
        return {'delivery': available(db, owner)}
    if operation == 'create':
        from . import reminder_delivery_choices as delivery

        expected = ('label', 'due_at', 'time_zone', 'operation_id')
        if type(args) is not dict:
            fail()
        fields(args, (*expected, 'delivery') if 'delivery' in args else expected)
        selection = args.get('delivery')
        if 'delivery' in args:
            fields(selection, ('email', 'calendar'))
            if any(type(value) is not bool for value in selection.values()):
                fail()
        name = label(args['label'])
        due, zone, identity = (args[key] for key in ('due_at', 'time_zone', 'operation_id'))
        if (type(due) is not int or not 0 < due <= now + 366 * 86400
                or type(zone) is not str or len(zone) > 64
                or type(identity) is not str or not re.fullmatch('[a-f0-9]{64}', identity)):
            fail()
        try:
            ZoneInfo(zone)
        except (ZoneInfoNotFoundError, ValueError):
            fail()
        # Serialize for this owner with the existing account row. Duplicate
        # requests return the previous row even if its due time has passed.
        service.account(db, owner)
        prior = db.execute(select(records).where(records.c.owner_id == owner,
                             records.c.deduplication == identity)).mappings().first()
        if prior:
            if ((prior['label'], prior['due_at'], prior['time_zone']) != (name, due, zone)
                    or delivery.saved(db, prior['id']) != selection):
                fail('request_conflict', 409)
            return {'reminder': project(prior, now)}
        if due <= now:
            fail('time_passed', 409)
        if selection is not None:
            if not delivery.active(db):
                fail('delivery_unavailable', 503)
            current = delivery.available(db, owner)
            if any(enabled and not current[channel] for channel, enabled in selection.items()):
                fail('delivery_unavailable', 409)
        row = dict(id=uuid4().hex, owner_id=owner, label=name, due_at=due, time_zone=zone,
                   cancelled_at=None, deduplication=identity)
        db.execute(insert(records).values(**row))
        from .calendar_sync import enqueue

        if selection is not None:
            delivery.record(db, row['id'], selection, now)
        if selection is None or selection['calendar']:
            enqueue(db, owner, row)
        return {'reminder': project(row, now)}
    if operation == 'cancel':
        fields(args, ('label',))
        name = label(args['label'])
        service.account(db, owner)
        query = select(records).where(records.c.owner_id == owner, records.c.label == name,
                                      records.c.cancelled_at.is_(None)).limit(2)
        matches = db.execute(query).mappings().all()
        if len(matches) > 1:
            fail('ambiguous_reminder', 409)
        if not matches:
            fail('reminder_not_found', 404)
        row = {**matches[0], 'cancelled_at': now}
        db.execute(update(records).where(records.c.id == row['id'], records.c.owner_id == owner)
                   .values(cancelled_at=now))
        return {'reminder': project(row, now)}
    fail()


def core_credential(request):
    configured = os.environ.get('ALFADOR_REMINDERS_CORE_TOKEN', '')
    return (request.is_secure() and not request.GET and not request.headers.get('Cookie')
            and len(configured) >= 43
            and compare_digest(request.headers.get('Authorization', '').encode(),
                                ('Bearer ' + configured).encode()))


def require_current_owner(db, token, device, owner, now):
    grant, credential = service.grant_for(db, token, 'access', device, now)
    if (grant['owner_id'] != owner or SCOPES[0] not in grant['scopes'].split()
            or credential['consumed_at'] is not None
            or not 0 < credential['expires_at'] - credential['issued_at'] <= 600):
        fail('not_authorized', 403)


@require_POST
@never_cache
@csrf_exempt
def core_api(request):
    # The machine credential alone cannot act on anyone's reminders.
    owner = owner_setting()
    if owner is None or not core_credential(request):
        raise Http404
    try:
        if request.content_type != 'application/json':
            fail()
        raw = request.read(4097)
        if len(raw) > 4096:
            fail('request_too_large', 413)
        data = json.loads(raw)
        fields(data, ('token', 'device_id', 'operation', 'args'))
        token, device = data['token'], data['device_id']
        if (type(token) is not str or not TOKEN_RE.fullmatch(token)
                or type(device) is not str or not DEVICE_RE.fullmatch(device)):
            fail('not_authorized', 403)
        now = int(time.time())
        with session() as db:
            require_current_owner(db, token, device, owner, now)
            if data['operation'] != 'gmail_find':
                value = perform(db, owner, data['operation'], data['args'], now)
        if data['operation'] == 'gmail_find':
            from cryptography.fernet import InvalidToken
            from .gmail_delivery import find
            from .gmail_oauth import Unavailable

            try:
                # Google I/O must not hold QuestLog account or Tracker locks.
                with session() as db:
                    value = find(db, owner, data['args'])
            except (Unavailable, InvalidToken, AttributeError, TypeError):
                value = {'gmail_status': 'unavailable'}
            with session() as db:
                require_current_owner(db, token, device, owner, int(time.time()))
        return JsonResponse({'schema': SCHEMA, **value})
    except Denied as error:
        return JsonResponse({'schema': SCHEMA, 'error': error.code}, status=error.status)
    except (ValueError, TypeError, UnicodeError, RecursionError):
        return JsonResponse({'schema': SCHEMA, 'error': 'invalid_request'}, status=400)
    except SQLAlchemyError:
        return JsonResponse({'schema': SCHEMA, 'error': 'unavailable'}, status=503)


def browser_panel(owner):
    if owner != owner_setting():
        return None
    try:
        with session() as db:
            from sqlalchemy import inspect
            from .reminder_announcements import lead_minutes, settings

            items = listing(db, owner, int(time.time()))
            lead = (lead_minutes(db, owner) if inspect(db.connection()).has_table(settings.name) else None)
    except SQLAlchemyError:
        return {'unavailable': True}
    for item in items:
        when = datetime.fromisoformat(item['local_due'])
        item['display_due'] = f"{when:%a, %b} {when.day} at {when:%I:%M %p}".replace(' at 0', ' at ')
        item['display_due'] += ' ' + datetime.fromtimestamp(item['due_at'], ZoneInfo(item['time_zone'])).strftime('%Z')
    return {'items': items, 'lead_minutes': lead}


def due_panel(owner):
    """Serve a compatible panel while a previous worker drains."""
    return browser_panel(owner)
