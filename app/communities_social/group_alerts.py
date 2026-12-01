"""In-site notifications for RSVP activity and opted-in group members."""

from sqlalchemy import and_, or_

from app.questlog_web.models import (
    WebCommunity, WebCommunityEvent, WebCommunityEventRSVP, WebCommunityMember, WebNotification, WebUser,
)
from .group_access import GroupReminder, GroupUserPolicy, blocked


EVENT_TARGET = 'group_event'


def notify(db, recipient, actor, kind, target, message, now, *, target_type=None):
    if recipient != actor:
        db.add(WebNotification(user_id=recipient, actor_id=actor, notification_type=kind,
                               target_type=target_type or kind, target_id=target, message=message, created_at=now))


def schedule_notice(db, group, rows, event, actor, now):
    group_id = group.community_group_id or group.id
    members = db.query(GroupUserPolicy.user_id).join(
        WebUser, WebUser.id == GroupUserPolicy.user_id,
    ).outerjoin(WebCommunityMember, and_(
        WebCommunityMember.user_id == GroupUserPolicy.user_id,
        WebCommunityMember.community_id.in_([row.id for row in rows]),
    )).filter(
        GroupUserPolicy.group_id == group_id, GroupUserPolicy.event_alerts.is_(True),
        GroupUserPolicy.removed.is_(False),
        or_(WebCommunityMember.id.isnot(None), GroupUserPolicy.user_id == group.owner_id),
        WebUser.is_disabled.is_(False), WebUser.is_banned.is_(False),
    ).distinct()
    for (recipient,) in members:
        if not blocked(db, actor, recipient):
            notify(db, recipient, actor, 'group_event_new', event.community_id,
                   'A group you follow scheduled an event.', now, target_type=EVENT_TARGET)


def rsvp_notice(db, event, actor, now, *, cancelled=False):
    recipients = db.query(WebCommunityEventRSVP.user_id).join(
        WebUser, WebUser.id == WebCommunityEventRSVP.user_id,
    ).filter(WebCommunityEventRSVP.event_id == event.id,
             WebCommunityEventRSVP.status.in_(('going', 'maybe')),
             WebUser.is_disabled.is_(False), WebUser.is_banned.is_(False))
    for (recipient,) in recipients:
        if not blocked(db, actor, recipient):
            notify(db, recipient, actor, 'group_event_update', event.community_id,
                   'An event you signed up for was cancelled.' if cancelled
                   else 'An event you signed up for changed.', now, target_type=EVENT_TARGET)


def queue_due_reminders(db, now, *, event_limit=100, recipient_limit=500):
    events = db.query(WebCommunityEvent).join(
        WebCommunity, WebCommunity.id == WebCommunityEvent.community_id,
    ).filter(WebCommunity.is_active.is_(True), WebCommunity.is_banned.is_(False),
             WebCommunityEvent.is_cancelled.is_(False), WebCommunityEvent.starts_at > now,
             WebCommunityEvent.starts_at <= now + 3600).order_by(WebCommunityEvent.starts_at, WebCommunityEvent.id)
    due = events.filter(db.query(WebCommunityEventRSVP.event_id).join(
        WebUser, WebUser.id == WebCommunityEventRSVP.user_id,
    ).filter(
        WebCommunityEventRSVP.event_id == WebCommunityEvent.id,
        WebCommunityEventRSVP.status.in_(('going', 'maybe')),
        WebUser.is_disabled.is_(False), WebUser.is_banned.is_(False),
        WebCommunityEventRSVP.user_id != WebCommunityEvent.created_by,
        ~db.query(GroupReminder.event_id).filter(
            GroupReminder.event_id == WebCommunityEventRSVP.event_id,
            GroupReminder.user_id == WebCommunityEventRSVP.user_id,
            GroupReminder.starts_at == WebCommunityEvent.starts_at,
        ).exists(),
    ).exists()).limit(event_limit).with_for_update().all()
    count = 0
    for event in due:
        recipients = db.query(WebCommunityEventRSVP.user_id).join(
            WebUser, WebUser.id == WebCommunityEventRSVP.user_id,
        ).filter(WebCommunityEventRSVP.event_id == event.id,
                 WebCommunityEventRSVP.status.in_(('going', 'maybe')),
                 WebUser.is_disabled.is_(False), WebUser.is_banned.is_(False),
                 WebCommunityEventRSVP.user_id != event.created_by,
                 ~db.query(GroupReminder.event_id).filter(
                     GroupReminder.event_id == event.id,
                     GroupReminder.user_id == WebCommunityEventRSVP.user_id,
                     GroupReminder.starts_at == event.starts_at,
                 ).exists()).order_by(WebCommunityEventRSVP.user_id).limit(recipient_limit).with_for_update()
        for (recipient,) in recipients:
            db.add(GroupReminder(event_id=event.id, user_id=recipient, starts_at=event.starts_at))
            if not blocked(db, event.created_by, recipient):
                notify(db, recipient, event.created_by, 'group_event_remind', event.community_id,
                       'An event you signed up for starts within an hour.', now, target_type=EVENT_TARGET)
                count += 1
    return count
