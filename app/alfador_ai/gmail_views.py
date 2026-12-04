"""Owner-only Gmail enrollment. Google grants never leave QuestLog."""
from hashlib import sha256
from hmac import compare_digest
import os
import time

import httpx
from cryptography.fernet import InvalidToken
from django.conf import settings as django_settings
from django.http import Http404, HttpResponseBadRequest
from django.shortcuts import redirect, render
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_GET, require_POST
from sqlalchemy import BigInteger, Column, MetaData, String, Table, Text, delete, insert, inspect, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.alfador_tracker.database import session
from . import service
from .gmail_oauth import ClientConfig, SCOPES, Unavailable, begin, exchange
from .protocol import Denied, cipher
from .web_body import owner_only

CALLBACK = 'https://questlog.casual-heroes.com/alfador/gmail/callback/'
metadata = MetaData()
mysql = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_bin'}
grants = Table(
    'web_alfador_gmail_grants', metadata,
    Column('owner_id', BigInteger, primary_key=True),
    Column('capability', String(16), primary_key=True),
    Column('subject', String(255), nullable=False),
    Column('mailbox', String(254), nullable=False),
    Column('credential', Text, nullable=False),
    Column('connected_at', BigInteger, nullable=False), **mysql,
)
attempts = Table(
    'web_alfador_gmail_attempts', metadata,
    Column('owner_id', BigInteger, primary_key=True),
    Column('capability', String(16), primary_key=True),
    Column('state', String(64), unique=True, nullable=False),
    Column('browser', String(64), nullable=False),
    Column('verifier', Text, nullable=False),
    Column('expires_at', BigInteger, nullable=False),
    **mysql,
)
LABELS = {'read': 'Read Gmail on request', 'reminders': 'Email my reminders'}
YOUTUBE_CALLBACK = 'https://questlog.casual-heroes.com/alfador/youtube/callback/'
AGENDA_CALLBACK = 'https://questlog.casual-heroes.com/alfador/agenda/callback/'
CALENDAR_LABEL = 'Connect Google Calendar'
CALENDAR_CALLBACK = 'https://questlog.casual-heroes.com/alfador/calendar/callback/'
ERRORS = {
    'denied': 'Google access was not granted.',
    'expired': 'This connection attempt expired. Start again from Alfador.',
    'failed': 'Gmail could not be connected right now.',
    'account': 'Use the same Google account for both Gmail permissions.',
}


def config(capability=None):
    if capability == 'youtube':
        try:
            return ClientConfig(django_settings.YOUTUBE_CLIENT_ID,
                                django_settings.YOUTUBE_CLIENT_SECRET, YOUTUBE_CALLBACK)
        except ValueError:
            return None
    if capability == 'agenda':
        client = os.environ.get('ALFADOR_AGENDA_CLIENT_ID', '')
        if client in {os.environ.get('ALFADOR_CALENDAR_CLIENT_ID', ''),
                      os.environ.get('ALFADOR_GMAIL_CLIENT_ID', ''),
                      django_settings.YOUTUBE_CLIENT_ID}:
            return None
        try:
            return ClientConfig(client, os.environ.get('ALFADOR_AGENDA_CLIENT_SECRET', ''), AGENDA_CALLBACK)
        except ValueError:
            return None
    calendar = capability == 'calendar'
    prefix = 'ALFADOR_CALENDAR' if calendar else 'ALFADOR_GMAIL'
    callback_url = CALENDAR_CALLBACK if calendar else CALLBACK
    client_id = os.environ.get(prefix + '_CLIENT_ID', '')
    if calendar and client_id == os.environ.get('ALFADOR_GMAIL_CLIENT_ID', ''):
        return None
    try:
        return ClientConfig(client_id,
                            os.environ.get(prefix + '_CLIENT_SECRET', ''), callback_url)
    except ValueError:
        return None


def key(table, owner, capability):
    return (table.c.owner_id == owner) & (table.c.capability == capability)


def hashed(value):
    return sha256(value.encode('utf-8')).hexdigest()


def browser_binding(request):
    body = request.session.get('alfador_web_session')
    if not isinstance(body, str) or len(body) != 32:
        raise Http404
    return hashed(body)


def panel(owner):
    if config() is None:
        return None
    try:
        with session() as db:
            schema = inspect(db.connection())
            if not all(schema.has_table(table.name) for table in (grants, attempts)):
                return None
            rows = db.execute(select(grants.c.capability, grants.c.mailbox).where(
                grants.c.owner_id == owner)).all()
    except SQLAlchemyError:
        return None
    connected = dict(rows)
    return [{'id': capability, 'label': label, 'mailbox': connected.get(capability)}
            for capability, label in LABELS.items() if capability == 'read']


def returned(error=None, *, calendar=False, youtube=False, agenda=False):
    response = redirect('alfador_web_settings')
    if error:
        response['Location'] += ('?agenda=' if agenda else '?youtube=' if youtube else '?calendar=' if calendar else '?gmail=') + error
    if agenda:
        response['Location'] += '#agenda-settings'
    response['Referrer-Policy'] = 'no-referrer'
    return response


@require_POST
@owner_only
@csrf_protect
def manage(request, calendar=False, youtube=False, agenda=False):
    scopes, actions = request.POST.getlist('capability'), request.POST.getlist('action')
    allowed = {'agenda'} if agenda else {'youtube'} if youtube else {'calendar'} if calendar else LABELS
    if len(scopes) != 1 or scopes[0] not in allowed or actions not in (['connect'], ['disconnect']):
        return HttpResponseBadRequest('Invalid connection capability or action.')
    owner, capability = request.web_user.id, scopes[0]
    if capability == 'reminders' and actions == ['connect']:
        return HttpResponseBadRequest('Use Google Calendar for reminder delivery.')
    settings = config(capability)
    if settings is None:
        raise Http404
    browser = browser_binding(request)
    consent = begin(settings, capability) if actions[0] == 'connect' else None
    try:
        with session() as db:
            service.account(db, owner)
            db.execute(delete(attempts).where(key(attempts, owner, capability)))
            if consent is None:
                db.execute(delete(grants).where(key(grants, owner, capability)))
                if agenda:
                    service.audit(db, 'agenda_access', 'revoke', owner=owner)
                if calendar:
                    from .calendar_sync import targets

                    db.execute(delete(targets).where(targets.c.owner_id == owner))
            else:
                verifier = cipher().encrypt(consent.verifier.encode()).decode()
                db.execute(insert(attempts).values(owner_id=owner, capability=capability,
                    browser=browser, state=hashed(consent.state), verifier=verifier,
                    expires_at=int(time.time()) + 600))
    except (Denied, SQLAlchemyError, ValueError):
        return returned('failed', calendar=calendar, youtube=youtube, agenda=agenda)
    if consent is None:
        return returned(calendar=calendar, youtube=youtube, agenda=agenda)
    # A navigation link works with the panel's same-origin form CSP.
    response = render(request, 'alfador_ai/gmail_consent.html', {
        'google_title': 'Connect Calendar for reading' if agenda else 'Connect YouTube' if youtube else 'Connect Google Calendar' if calendar else 'Connect Gmail',
        'gmail_label': 'Read events on one selected calendar' if agenda else 'Read uploads and channel analytics, including estimated earnings' if youtube else CALENDAR_LABEL if calendar else LABELS[capability], 'google_consent_url': consent.url,
    })
    response['Referrer-Policy'] = 'no-referrer'
    return response


@require_GET
@owner_only
def callback(request, calendar=False, youtube=False, agenda=False):
    channel = 'agenda' if agenda else 'youtube' if youtube else 'calendar' if calendar else None
    if config(channel) is None:
        raise Http404
    states, codes = request.GET.getlist('state'), request.GET.getlist('code')
    if len(states) != 1 or not 32 <= len(states[0]) <= 128:
        return returned('expired', calendar=calendar, youtube=youtube, agenda=agenda)
    owner, proof = request.web_user.id, hashed(states[0])
    browser = browser_binding(request)
    try:
        with session() as db:
            service.account(db, owner)
            match = (attempts.c.owner_id == owner) & (attempts.c.state == proof)
            row = db.execute(select(attempts).where(match)).mappings().first()
            if (row is None or not compare_digest(browser, row['browser'])
                    or row['expires_at'] <= time.time() or not row['verifier']
                    or (row['capability'] if row['capability'] not in LABELS else None) != channel
                    or row['capability'] == 'reminders'):
                return returned('expired', calendar=calendar, youtube=youtube, agenda=agenda)
            if 'error' in request.GET or len(codes) != 1:
                db.execute(delete(attempts).where(match))
                return returned('denied', calendar=calendar, youtube=youtube, agenda=agenda)
            capability = row['capability']
            verifier = cipher().decrypt(row['verifier'].encode()).decode()
            # Claim once before contacting Google. A newer connect or disconnect
            # replaces the row and invalidates this claim before storage.
            db.execute(update(attempts).where(match).values(verifier=''))
        try:
            with httpx.Client() as client:
                grant = exchange(client, config(capability), capability, codes[0], verifier)
        except Unavailable:
            with session() as db:
                db.execute(delete(attempts).where(match))
            return returned('failed', calendar=calendar, youtube=youtube, agenda=agenda)
        with session() as db:
            service.account(db, owner)
            live = db.execute(select(attempts.c.expires_at).where(match)).scalar_one_or_none()
            if live is None or live <= time.time():
                return returned('expired', calendar=calendar, youtube=youtube, agenda=agenda)
            db.execute(delete(attempts).where(match))
            if calendar:
                from .calendar_sync import targets

                db.execute(delete(targets).where(targets.c.owner_id == owner))
            elif not youtube and not agenda:
                identities = db.execute(select(grants.c.subject).where(
                    grants.c.owner_id == owner, grants.c.capability.in_(tuple(LABELS)))).scalars().all()
                if any(subject != grant.subject for subject in identities):
                    return returned('account')
            db.execute(delete(grants).where(key(grants, owner, capability)))
            db.execute(insert(grants).values(owner_id=owner, capability=capability,
                subject=grant.subject, mailbox=grant.mailbox,
                credential=cipher().encrypt(grant.refresh.encode()).decode(),
                connected_at=int(time.time())))
            if agenda:
                service.audit(db, 'agenda_connection', owner=owner)
    except (Denied, InvalidToken, SQLAlchemyError, ValueError):
        return returned('failed', calendar=calendar, youtube=youtube, agenda=agenda)
    return returned('choose' if agenda else None, calendar=calendar, youtube=youtube, agenda=agenda)
