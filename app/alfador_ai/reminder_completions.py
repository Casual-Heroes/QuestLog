"""Due playback receipts and active-list visibility."""
import re

from sqlalchemy import BigInteger, Column, MetaData, String, Table, and_, insert, inspect, or_, select

from . import calendar_sync, gmail_views, service
from .gmail_delivery import delivery as email_receipts
from .reminder_announcements import DUE_WINDOW, due_delivery

metadata = MetaData()
played = Table('web_alfador_reminder_voice_completions', metadata,
    Column('reminder_id', String(32), primary_key=True),
    Column('completed_at', BigInteger, nullable=False),
    **gmail_views.mysql)


def available(db):
    return inspect(db.connection()).has_table(played.name)


def complete(db, owner, args, now):
    from .reminders import fail, fields, records

    fields(args, ('id',))
    identity = args['id']
    if type(identity) is not str or not re.fullmatch(r'[a-f0-9]{32}', identity):
        fail()
    if not available(db):
        fail('completion_unavailable', 503)
    service.account(db, owner)
    receipt = db.execute(select(due_delivery.c.claimed_at).select_from(
        due_delivery.join(records, records.c.id == due_delivery.c.reminder_id)).where(
        records.c.id == identity, records.c.owner_id == owner, records.c.cancelled_at.is_(None),
        records.c.due_at <= now, due_delivery.c.claimed_at <= now,
        due_delivery.c.claimed_at > now - 180,
    )).scalar_one_or_none()
    if receipt is None:
        return {'completed': False}
    earlier = db.execute(select(played.c.reminder_id).where(played.c.reminder_id == identity)).scalar_one_or_none()
    if earlier is None:
        db.execute(insert(played).values(reminder_id=identity, completed_at=now))
    return {'completed': True}


def active_filter(db, owner, now, records):
    # A previous deployment can read reminders while this additive table is
    # being installed. Nothing moves or deletes the underlying records.
    if not available(db):
        return True
    horizons = [
        records.c.due_at > now,
        and_(records.c.due_at > now - DUE_WINDOW, ~select(played.c.reminder_id).where(
            played.c.reminder_id == records.c.id).exists()),
    ]
    if gmail_views.config('reminders') is not None:
        grants = gmail_views.grants
        email_enabled = select(grants.c.owner_id).where(
            grants.c.owner_id == owner, grants.c.capability == 'reminders',
            grants.c.connected_at <= records.c.due_at,
        ).exists()
        terminal = select(email_receipts.c.reminder_id).where(
            email_receipts.c.reminder_id == records.c.id, email_receipts.c.status != 'claimed',
        ).exists()
        horizons.append(and_(records.c.due_at >= now - 3600, email_enabled, ~terminal))
    if gmail_views.config('calendar') is not None:
        target = calendar_sync.selection(db, owner)
        credential = calendar_sync.credential(db, owner) if target else None
        if credential and gmail_views.hashed(credential) == target['grant_key']:
            pending = calendar_sync.queue
            horizon = select(pending.c.reminder_id).where(
                pending.c.reminder_id == records.c.id, pending.c.owner_id == owner,
                pending.c.grant_key == target['grant_key'],
                pending.c.calendar_id == target['calendar_id'],
                pending.c.status == 'pending', pending.c.attempts < 5,
            ).exists()
            horizons.append(and_(records.c.due_at > now - 600, horizon))
    return or_(*horizons)
