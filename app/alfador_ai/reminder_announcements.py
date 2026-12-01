"""Per-owner reminder timing and at-most-once spoken notices."""
import re

from sqlalchemy import BigInteger, Column, MetaData, String, Table, insert, select, update

from . import service

metadata = MetaData()
options = {'mysql_engine': 'InnoDB', 'mysql_charset': 'utf8mb4', 'mysql_collate': 'utf8mb4_bin'}
settings = Table('web_alfador_reminder_settings', metadata,
    Column('owner_id', BigInteger, primary_key=True),
    Column('lead_minutes', BigInteger, nullable=False), **options)
delivery = Table('web_alfador_reminder_announcements', metadata,
    Column('reminder_id', String(32), primary_key=True),
    Column('claimed_at', BigInteger, nullable=False), **options)

due_delivery = Table('web_alfador_reminder_due_notices', metadata,
    Column('reminder_id', String(32), primary_key=True),
    Column('claimed_at', BigInteger, nullable=False), **options)

DUE_WINDOW = 90
DEFAULT_LEAD = 15
MAX_LEAD = 120


def lead_minutes(db, owner):
    saved = db.execute(select(settings.c.lead_minutes).where(settings.c.owner_id == owner)).scalar_one_or_none()
    return DEFAULT_LEAD if saved is None else saved


def save(db, owner, minutes):
    if type(minutes) is not int or not 0 <= minutes <= MAX_LEAD:
        raise ValueError('invalid reminder lead time')
    service.account(db, owner)
    present = db.execute(select(settings.c.owner_id).where(settings.c.owner_id == owner)).scalar_one_or_none()
    if present is None:
        db.execute(insert(settings).values(owner_id=owner, lead_minutes=minutes))
    else:
        db.execute(update(settings).where(settings.c.owner_id == owner).values(lead_minutes=minutes))


def operation(db, owner, name, args, now):
    from .reminders import records, fields, fail, project

    if name == 'announcement_valid':
        fields(args, ('id',))
        identity = args['id']
        if type(identity) is not str or not re.fullmatch('[a-f0-9]{32}', identity):
            fail()
        receipt = db.execute(select(records.c.id).select_from(
            records.join(due_delivery, due_delivery.c.reminder_id == records.c.id)).where(
            records.c.id == identity, records.c.owner_id == owner, records.c.cancelled_at.is_(None),
            records.c.due_at > now - DUE_WINDOW, records.c.due_at <= now,
        )).scalar_one_or_none()
        return {'valid': receipt is not None and 1 <= lead_minutes(db, owner) <= MAX_LEAD}
    if name == 'announcement_claim':
        phase = args.get('phase', 'advance') if type(args) is dict else None
        if phase not in ('advance', 'due'):
            fail()
        fields(args, ('id', 'phase') if 'phase' in args else ('id',))
        identity = args['id']
        if type(identity) is not str or not re.fullmatch('[a-f0-9]{32}', identity):
            fail()
        # Same lock as cancelling a reminder or editing lead time.
        service.account(db, owner)
        phases = (phase,)
    else:
        if type(args) is not dict or args not in ({}, {'include_due': True}) or type(args.get('include_due', True)) is not bool:
            fail()
        identity = None
        phases = ('due', 'advance') if args.get('include_due') else ('advance',)
    lead = lead_minutes(db, owner)
    if not 1 <= lead <= MAX_LEAD:
        return {'announcement': None}

    for phase in phases:
        receipts = due_delivery if phase == 'due' else delivery
        earliest, latest = (now - DUE_WINDOW + 1, now) if phase == 'due' else (now + 1, now + lead * 60)
        query = select(records).where(
            records.c.owner_id == owner, records.c.cancelled_at.is_(None),
            records.c.due_at >= earliest, records.c.due_at <= latest,
            ~select(receipts.c.reminder_id).where(receipts.c.reminder_id == records.c.id).exists(),
        )
        if identity is not None:
            query = query.where(records.c.id == identity).with_for_update()
        row = db.execute(query.order_by(records.c.due_at, records.c.id).limit(1)).mappings().first()
        if row is None:
            continue
        if identity is not None:
            db.execute(insert(receipts).values(reminder_id=row['id'], claimed_at=now))
        value = project(row, now)
        if phase == 'due':
            value['phase'] = phase
        return {'announcement': value}
    return {'announcement': None}
