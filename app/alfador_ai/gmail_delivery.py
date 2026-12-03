"""Owner Gmail access through QuestLog. Only reminder delivery can send."""
import base64
from email.message import EmailMessage
import re
import time

import httpx
from cryptography.fernet import InvalidToken
from sqlalchemy import BigInteger, Column, String, Table, insert, select, update

from app.alfador_tracker.database import session
from . import gmail_views, reminders, service
from .gmail_oauth import GOOGLE_TOKEN_ENDPOINT, Unavailable, bounded_token, google_json, verify_scope

API = 'https://gmail.googleapis.com/gmail/v1/users/me'
MESSAGE_ID = re.compile('[A-Za-z0-9_-]{1,128}')
delivery = Table('web_alfador_gmail_deliveries', gmail_views.metadata,
    Column('reminder_id', String(32), primary_key=True),
    Column('claimed_at', BigInteger, nullable=False),
    Column('status', String(16), nullable=False),
    **gmail_views.mysql)


def access(client, db, owner, capability):
    config = gmail_views.config(capability)
    if config is None:
        return None, None
    row = db.execute(select(gmail_views.grants).where(
        gmail_views.key(gmail_views.grants, owner, capability))).mappings().first()
    if row is None:
        return None, None
    return row, refresh_headers(client, config, capability, row['credential'])


def refresh_headers(client, config, capability, credential, *, request_timeout=8):
    refresh = gmail_views.cipher().decrypt(credential.encode()).decode()
    response = google_json(client, 'POST', GOOGLE_TOKEN_ENDPOINT, request_timeout=request_timeout,
                           data={'grant_type': 'refresh_token',
        'refresh_token': refresh, 'client_id': config.client_id,
        'client_secret': config.client_secret})
    # A refresh may omit scope and inherit it from the previously verified grant.
    if 'scope' in response:
        verify_scope(response['scope'], capability)
    return {'Authorization': 'Bearer ' + bounded_token(response.get('access_token'))}


def find(db, owner, args):
    reminders.fields(args, ('query',))
    query = args['query']
    if (type(query) is not str or not 1 <= len(query.strip()) <= 180
            or any(ord(char) < 32 or ord(char) == 127 for char in query)):
        reminders.fail()
    with httpx.Client() as client:
        row, headers = access(client, db, owner, 'read')
        if row is None:
            return {'gmail_status': 'disconnected'}
        messages = google_json(client, 'GET', API + '/messages', headers=headers,
                               params={'q': query.strip(), 'maxResults': 3}).get('messages', [])
        if not isinstance(messages, list):
            raise Unavailable('Invalid Gmail search response')
        results = []
        for message in messages[:3]:
            identity = message.get('id') if isinstance(message, dict) else None
            if not isinstance(identity, str) or not MESSAGE_ID.fullmatch(identity):
                raise Unavailable('Invalid Gmail message reference')
            item = google_json(client, 'GET', API + '/messages/' + identity,
                               headers=headers, params={'format': 'full',
                                   'fields': 'id,snippet,payload(headers(name,value))'})
            if item.get('id') != identity:
                raise Unavailable('Unexpected Gmail message identity')
            raw = item.get('payload', {}).get('headers', [])
            fields = {}
            for header in raw[:64]:
                name, value = header.get('name', '').lower(), header.get('value')
                if name in {'from', 'subject', 'date'} and isinstance(value, str):
                    fields.setdefault(name, value[:240])
            snippet = item.get('snippet')
            results.append({**fields, 'snippet': snippet[:1100] if isinstance(snippet, str) else ''})
        table = gmail_views.grants
        current = db.execute(select(table.c.credential).where(
            gmail_views.key(table, owner, 'read'))).scalar_one_or_none()
        if current != row['credential']:
            return {'gmail_status': 'disconnected'}
        return {'gmail_status': 'ok', 'messages': results}


def send_due(owner, now=None):
    """Send one due reminder to the verified mailbox, even with all clients closed."""
    now = int(time.time()) if now is None else now
    if gmail_views.config() is None:
        return False
    with session() as db:
        service.account(db, owner)
        grant_table = gmail_views.grants
        grant = db.execute(select(grant_table).where(
            gmail_views.key(grant_table, owner, 'reminders'))).mappings().first()
        if grant is None:
            return False
        record = reminders.records
        row = db.execute(select(record).where(
            record.c.owner_id == owner, record.c.cancelled_at.is_(None),
            record.c.due_at <= now, record.c.due_at >= max(grant['connected_at'], now - 3600),
            ~select(delivery.c.reminder_id).where(delivery.c.reminder_id == record.c.id).exists(),
        ).order_by(record.c.due_at, record.c.id).limit(1)).mappings().first()
        if row is None:
            return False
        db.execute(insert(delivery).values(reminder_id=row['id'], claimed_at=now, status='claimed'))

    status = 'missed'
    try:
        with session() as db, httpx.Client() as client:
            active, headers = access(client, db, owner, 'reminders')
            if active and active['credential'] == grant['credential']:
                current = db.execute(select(record.c.cancelled_at).where(
                    record.c.id == row['id'], record.c.owner_id == owner)).one_or_none()
                if current is not None and current[0] is None:
                    message = EmailMessage()
                    message['From'] = active['mailbox']
                    message['To'] = active['mailbox']
                    message['Subject'] = 'Alfador reminder'
                    message.set_content(row['label'])
                    raw = base64.urlsafe_b64encode(message.as_bytes()).decode('ascii')
                    result = google_json(client, 'POST', API + '/messages/send',
                                         headers=headers, json={'raw': raw})
                    identity = result.get('id')
                    status = 'sent' if isinstance(identity, str) and MESSAGE_ID.fullmatch(identity) else 'unknown'
    except (Unavailable, InvalidToken, ValueError):
        # A transport error can occur after Gmail accepted the email.
        status = 'unknown'
    with session() as db:
        db.execute(update(delivery).where(delivery.c.reminder_id == row['id']).values(status=status))
    return status == 'sent'
