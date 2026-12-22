"""Persistent recurrence for Community and Player Hub events."""
import calendar
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import BigInteger, Boolean, Column, ForeignKey, Integer, String, Text, inspect, or_

from app.public_errors import PublicInputError
from app.questlog_web.models import Base, WebCommunityEvent, WebCommunityEventRSVP


CADENCES = ('weekly', 'biweekly', 'monthly')
WINDOW = 90 * 86400
DETAILS = ('title', 'description', 'game_tag_name', 'game_tag_steam_id', 'game_cover_url',
           'activity_type', 'location', 'duration_mins', 'max_attendees')


class EventSeries(Base):
    __tablename__ = 'web_community_event_series'

    root_id = Column(Integer, ForeignKey('web_community_events.id', ondelete='CASCADE'), primary_key=True)
    cadence = Column(String(10), nullable=False)
    zone = Column(String(64), nullable=False)
    anchor = Column(BigInteger, nullable=False)
    next_index = Column(Integer, nullable=False, default=0)
    ends_at = Column(BigInteger)
    cancelled = Column(Boolean, nullable=False, default=False)
    details = Column(Text, nullable=False)


class SeriesError(PublicInputError):
    def __init__(self, message, *, status=400, confirmation=None):
        super().__init__(message)
        self.status = status
        self.confirmation = confirmation


def schema_ready(db):
    return inspect(db.connection()).has_table(EventSeries.__tablename__)


def parse_zone(name):
    if not isinstance(name, str) or len(name) > 64:
        raise SeriesError('Choose a valid time zone.')
    try:
        return ZoneInfo(name)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise SeriesError('Choose a valid time zone.') from exc


def occurrence_at(anchor, cadence, zone, index):
    local = datetime.fromtimestamp(anchor, timezone.utc).astimezone(zone)
    if cadence == 'monthly':
        year, month = divmod(local.year * 12 + local.month - 1 + index, 12)
        month += 1
        day = min(local.day, calendar.monthrange(year, month)[1])
        return int(local.replace(year=year, month=month, day=day).timestamp())
    weeks = index if cadence == 'weekly' else index * 2
    return int((local + timedelta(weeks=weeks)).timestamp())


def upcoming(anchor, cadence, zone, start_index, now, until):
    """Yield calendar positions in the window, excluding elapsed dates."""
    start = datetime.fromtimestamp(anchor, timezone.utc).astimezone(zone)
    current = datetime.fromtimestamp(now, timezone.utc).astimezone(zone)
    if cadence == 'monthly':
        elapsed = (current.year - start.year) * 12 + current.month - start.month
    else:
        period = 7 if cadence == 'weekly' else 14
        elapsed = (current.date() - start.date()).days // period
    index = max(start_index, elapsed - 1, 0)
    while (starts := occurrence_at(anchor, cadence, zone, index)) <= until:
        if starts >= now:
            yield index, starts
        index += 1


def lock_root(db, event):
    return db.query(WebCommunityEvent).filter_by(
        id=event.recurrence_parent_id or event.id, community_id=event.community_id, recurrence_parent_id=None,
    ).with_for_update().populate_existing().one_or_none()


def locked_policy(db, root_id):
    return db.query(EventSeries).filter_by(root_id=root_id).with_for_update().populate_existing().one_or_none()


def members(db, root):
    return db.query(WebCommunityEvent).filter(
        WebCommunityEvent.community_id == root.community_id,
        or_(WebCommunityEvent.id == root.id, WebCommunityEvent.recurrence_parent_id == root.id),
    ).order_by(WebCommunityEvent.starts_at, WebCommunityEvent.id)


def details_from(event):
    return {key: getattr(event, key) for key in DETAILS}


def create_occurrence(root, cadence, starts, details, now):
    return WebCommunityEvent(
        community_id=root.community_id, created_by=root.created_by,
        recurrence_parent_id=root.id, recurrence=cadence, starts_at=starts,
        create_discord_event=bool(root.create_discord_event and cadence == 'monthly'),
        rsvp_going=0, rsvp_maybe=0, is_cancelled=False, webhook_sent=False,
        created_at=now, updated_at=now, **details,
    )


def replenish(db, root, policy, now):
    if policy.cancelled or policy.ends_at is not None:
        return []
    zone = parse_zone(policy.zone)
    details = json.loads(policy.details)
    occupied = {starts for (starts,) in members(db, root).with_entities(
        WebCommunityEvent.starts_at,
    ).filter(WebCommunityEvent.starts_at >= now).all()}
    created = []
    for index, starts in upcoming(policy.anchor, policy.cadence, zone, policy.next_index, now, now + WINDOW):
        policy.next_index = index + 1
        if starts not in occupied:
            created.append(create_occurrence(root, policy.cadence, starts, details, now))
    db.add_all(created)
    db.flush()
    return created


def new_policy(db, root, zone):
    policy = EventSeries(
        root_id=root.id, cadence=root.recurrence, zone=zone.key, anchor=root.starts_at,
        next_index=1, details=json.dumps(details_from(root)),
    )
    db.add(policy)
    return policy


def edit(db, root, selected, policy, *, cadence, zone, starts, forever, details, now, confirmation):
    rows = members(db, root).with_for_update().populate_existing().all()
    future = [row for row in rows if row.starts_at >= now and not row.is_cancelled]
    if selected not in future or (policy and policy.cancelled):
        raise SeriesError('Choose an upcoming date in an active series.', status=409)

    previous_cadence = policy.cadence if policy else root.recurrence
    previous_zone = policy.zone if policy else 'UTC'
    moved = starts is not None and starts != selected.starts_at
    shift_only = moved and cadence == previous_cadence and zone.key == previous_zone
    reschedule = moved or cadence != previous_cadence or zone.key != previous_zone
    linked = [row for row in rows if row.create_discord_event or row.discord_scheduled_event_id]
    if reschedule and linked and (
        cadence != previous_cadence or root.starts_at < now or any(row.is_cancelled for row in linked)
    ):
        raise SeriesError('The linked Discord series cannot be rescheduled through this editor.', status=409)

    last_scheduled = max(row.starts_at for row in rows)
    if reschedule:
        shift = timedelta()
        if moved:
            original, replacement = (
                datetime.fromtimestamp(value, zone).replace(tzinfo=None)
                for value in (selected.starts_at, starts)
            )
            shift = replacement - original

        def shifted(value):
            return int((datetime.fromtimestamp(value, zone) + shift).timestamp())

        first = shifted(future[0].starts_at)
        if first < now:
            raise SeriesError('The first upcoming date must remain in the future.')
        until = max(first, now + WINDOW if forever else shifted(last_scheduled))
        cancelled = {row.starts_at for row in rows if row.is_cancelled}
        if shift_only:
            assigned = [(row, shifted(row.starts_at)) for row in future]
            if any(stamp in cancelled for _, stamp in assigned):
                raise SeriesError('A shifted date overlaps a cancelled occurrence.', status=409)
        else:
            slots = [(index, stamp) for index, stamp in upcoming(first, cadence, zone, 0, now, until)
                     if stamp not in cancelled]
            existing = {shifted(row.starts_at): row for row in future}
            assigned = [(existing.get(stamp), stamp) for _, stamp in slots]
        retained = {row.id for row, _ in assigned if row is not None}
        removed = [row for row in future if row.id not in retained]
        if any(row in linked for row in removed):
            raise SeriesError('This change would remove dates linked to Discord.', status=409)
        if removed:
            affected = db.query(WebCommunityEventRSVP.event_id, WebCommunityEventRSVP.id).filter(
                WebCommunityEventRSVP.event_id.in_([row.id for row in removed]),
            ).order_by(WebCommunityEventRSVP.event_id, WebCommunityEventRSVP.id).with_for_update().all()
            if affected:
                fingerprint = json.dumps([root.id, cadence, zone.key, slots, [list(row) for row in affected]])
                expected = sha256(fingerprint.encode()).hexdigest()
                if confirmation != expected:
                    raise SeriesError('This change would cancel dates with RSVPs. Apply it anyway?',
                                      status=409, confirmation=expected)
    else:
        removed = []

    if policy is None:
        policy = new_policy(db, root, zone)
        # Existing finite dates have already been created. Continue after them.
        for index, _ in upcoming(root.starts_at, cadence, zone, 0, now, last_scheduled):
            policy.next_index = index + 1
    policy.cadence = cadence
    policy.zone = zone.key
    policy.details = json.dumps(details)
    policy.ends_at = None if forever else (until if reschedule else last_scheduled)
    created = []
    if reschedule:
        if shift_only:
            policy.anchor = shifted(policy.anchor)
        else:
            policy.anchor = first
            policy.next_index = slots[-1][0] + 1 if slots else 0
        for row, stamp in assigned:
            if row is not None:
                row.starts_at = stamp
        created = [create_occurrence(root, cadence, stamp, details, now)
                   for row, stamp in assigned if row is None]
        db.add_all(created)

    changed = [row for row in future if row not in removed]
    for row in changed:
        for key, value in details.items():
            setattr(row, key, value)
        row.recurrence = cadence
        row.updated_at = now
    for row in removed:
        row.is_cancelled = True
        row.updated_at = now
    db.flush()
    created.extend(replenish(db, root, policy, now))
    return changed, created, removed
