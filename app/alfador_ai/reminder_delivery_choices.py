"""Explicit email and Calendar choices for an individual reminder."""
from sqlalchemy import Boolean, Column, MetaData, String, Table, inspect, insert, select

from . import calendar_sync, gmail_views

metadata = MetaData()
choices = Table('web_alfador_reminder_delivery_choices', metadata,
    Column('reminder_id', String(32), primary_key=True),
    Column('email', Boolean, nullable=False),
    Column('calendar', Boolean, nullable=False),
    **gmail_views.mysql)


def available(db, owner):
    gmail = gmail_views.grants
    inspect_db = inspect(db.connection())
    has_grants = inspect_db.has_table(gmail.name)
    email = (has_grants and gmail_views.config('reminders') is not None and
        db.execute(select(gmail.c.owner_id).where(
            gmail_views.key(gmail, owner, 'reminders'))).scalar_one_or_none() is not None)
    selected = (calendar_sync.selection(db, owner)
                if has_grants and gmail_views.config('calendar') is not None
                and inspect_db.has_table(calendar_sync.targets.name) else None)
    credential = calendar_sync.credential(db, owner) if selected else None
    calendar = bool(credential and gmail_views.hashed(credential) == selected['grant_key'])
    return {'email': email, 'calendar': calendar}


def active(db):
    return inspect(db.connection()).has_table(choices.name)


def saved(db, reminder_id):
    if not active(db):
        return None
    row = db.execute(select(choices.c.email, choices.c.calendar).where(
        choices.c.reminder_id == reminder_id)).mappings().first()
    return dict(row) if row is not None else None


def record(db, reminder_id, selection, now):
    db.execute(insert(choices).values(reminder_id=reminder_id, **selection))
    if not selection['email']:
        from .gmail_delivery import delivery as gmail_receipts

        # Older releases also skip a reminder with an existing Gmail receipt.
        db.execute(insert(gmail_receipts).values(
            reminder_id=reminder_id, claimed_at=now, status='skipped'))
