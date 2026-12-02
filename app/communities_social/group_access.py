"""QuestLog membership policy shared by Communities and Gamer Hubs."""

from hashlib import sha256
from secrets import token_urlsafe
from time import time
import unicodedata

from sqlalchemy import BigInteger, Boolean, Column, ForeignKey, Index, Integer, String, inspect, or_

from app.questlog_web.models import Base, WebCommunity, WebCommunityMember, WebNotification, WebUser, WebUserBlock


ROLE_LABELS = {'owner': 'Owner', 'officer': 'Officer', 'recruiter': 'Recruiter', 'member': 'Member'}
ASSIGNABLE_ROLES = tuple(role for role in ROLE_LABELS if role != 'owner')
INVITE_TTL = 7 * 86400
SENDER_DAILY_LIMIT = 20


class GroupPolicy(Base):
    __tablename__ = 'web_group_access_policy'

    group_id = Column(Integer, ForeignKey('web_communities.id', ondelete='CASCADE'), primary_key=True)
    owner_label = Column(String(40))
    officer_label = Column(String(40))
    recruiter_label = Column(String(40))
    member_label = Column(String(40))
    officer_invites = Column(Boolean, nullable=False, default=False)
    approval_required = Column(Boolean, nullable=True)
    invites_paused = Column(Boolean, nullable=False, default=False)


class GroupUserPolicy(Base):
    __tablename__ = 'web_group_access_user_policy'

    group_id = Column(Integer, ForeignKey('web_communities.id', ondelete='CASCADE'), primary_key=True)
    user_id = Column(Integer, ForeignKey('web_users.id', ondelete='CASCADE'), primary_key=True)
    muted = Column(Boolean, nullable=False, default=False)
    event_alerts = Column(Boolean, nullable=False, default=False)
    sender_paused = Column(Boolean, nullable=False, default=False)
    removed = Column(Boolean, nullable=False, default=False)
    managed_membership = Column(Boolean, nullable=False, default=False)


class GroupInvite(Base):
    __tablename__ = 'web_group_access_invites'

    id = Column(Integer, primary_key=True)
    group_id = Column(Integer, ForeignKey('web_communities.id', ondelete='CASCADE'), nullable=False)
    sender_id = Column(Integer, ForeignKey('web_users.id', ondelete='CASCADE'), nullable=False)
    recipient_id = Column(Integer, ForeignKey('web_users.id', ondelete='CASCADE'))
    code_digest = Column(String(64), unique=True)
    state = Column(String(20), nullable=False, default='pending')
    created_at = Column(BigInteger, nullable=False)
    expires_at = Column(BigInteger, nullable=False)

    __table_args__ = (
        Index('ix_group_invite_sender_day', 'sender_id', 'created_at'),
        Index('ix_group_invite_inbox', 'recipient_id', 'state', 'expires_at'),
        Index('ix_group_invite_pending', 'group_id', 'recipient_id', 'state', 'expires_at'),
    )


class GroupAudit(Base):
    __tablename__ = 'web_group_access_audit'

    id = Column(Integer, primary_key=True)
    group_id = Column(Integer, ForeignKey('web_communities.id', ondelete='CASCADE'), nullable=False)
    actor_id = Column(Integer, nullable=False)
    target_id = Column(Integer)
    event = Column(String(40), nullable=False)
    created_at = Column(BigInteger, nullable=False)

    __table_args__ = (Index('ix_group_access_audit_group', 'group_id', 'id'),)


class GroupReminder(Base):
    __tablename__ = 'web_group_event_reminders'

    event_id = Column(Integer, ForeignKey('web_community_events.id', ondelete='CASCADE'), primary_key=True)
    user_id = Column(Integer, ForeignKey('web_users.id', ondelete='CASCADE'), primary_key=True)
    starts_at = Column(BigInteger, nullable=False, primary_key=True)


SCHEMA = (GroupPolicy, GroupUserPolicy, GroupInvite, GroupAudit, GroupReminder)


def schema_ready(db):
    catalog = inspect(db.connection())
    return {model.__tablename__ for model in SCHEMA}.issubset(catalog.get_table_names())


class AccessError(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.public_message = message
        self.status = status


def group_rows(db, community, *, lock=False):
    """Use the stable platform-group anchor. Gamer Hub parents use their own anchor."""
    group_id = community.community_group_id or community.id
    rows = db.query(WebCommunity).filter(
        or_(WebCommunity.id == group_id, WebCommunity.community_group_id == group_id),
    ).order_by(WebCommunity.id)
    if lock:
        rows = rows.with_for_update().populate_existing()
    rows = [row for row in rows.all() if row.is_active and not row.is_banned]
    if not rows or community.id not in {row.id for row in rows}:
        raise AccessError('Group unavailable.', 404)
    primary = next((row for row in rows if row.is_primary), rows[0])
    return group_id, primary, rows


def memberships(db, rows, user_id):
    return db.query(WebCommunityMember).filter(
        WebCommunityMember.community_id.in_([row.id for row in rows]),
        WebCommunityMember.user_id == user_id,
    )


def group_role(db, primary, rows, user_id, *, lock=False):
    if user_id == primary.owner_id:
        return 'owner'
    if not user_id:
        return None
    query = memberships(db, rows, user_id)
    if lock:
        query = query.with_for_update().populate_existing()
    roles = {row.role for row in query}
    return next((role for role in ('officer', 'recruiter', 'member') if role in roles), 'member' if roles else None)


def officer(db, primary, rows, user):
    return bool(eligible(user) and group_role(db, primary, rows, user.id) == 'officer')


def can_invite(role, policy, restriction):
    if restriction and restriction.removed:
        return False
    return not (policy and policy.invites_paused or restriction and restriction.sender_paused) and (
        role in ('owner', 'recruiter') or role == 'officer' and bool(policy and policy.officer_invites)
    )


def requires_approval(db, primary, policy):
    if not primary.allow_joins:
        return True
    if policy and policy.approval_required is not None:
        return policy.approval_required
    from app.communities_social.gamer_hubs import hub_for

    return hub_for(db, primary) is None

def audit(db, group_id, actor_id, event, target_id=None, *, now=None):
    db.add(GroupAudit(group_id=group_id, actor_id=actor_id, event=event,
                      target_id=target_id, created_at=int(time()) if now is None else now))


def label(value, length):
    value = value.strip()
    if not value or len(value) > length or any(unicodedata.category(ch).startswith('C') for ch in value):
        raise AccessError(f'Enter a name of 1 to {length} characters.')
    return value


def user_policy(db, group_id, user_id, *, create=False, lock=False):
    policy = db.get(GroupUserPolicy, (group_id, user_id), with_for_update=create or lock)
    if policy is None and create:
        policy = GroupUserPolicy(group_id=group_id, user_id=user_id)
        db.add(policy)
    return policy


def eligible(user):
    return bool(user and user.email_verified and not user.is_banned and not user.is_disabled)


def blocked(db, first, second):
    return db.query(WebUserBlock.id).filter(or_(
        (WebUserBlock.blocker_id == first) & (WebUserBlock.blocked_id == second),
        (WebUserBlock.blocker_id == second) & (WebUserBlock.blocked_id == first),
    )).first() is not None


def invite_recipient_allowed(db, group_id, rows, sender_id, recipient):
    if (not eligible(recipient) or recipient.id == sender_id
            or recipient.id == rows[0].owner_id or blocked(db, sender_id, recipient.id)):
        return False
    restriction = user_policy(db, group_id, recipient.id)
    return not (restriction and (restriction.muted or restriction.removed)) and not memberships(
        db, rows, recipient.id,
    ).first()


def issue(db, group_id, primary, rows, sender, policy, recipient=None, *, now):
    # Group rows are locked by the caller. The sender row serializes budgets
    # across groups. Locking reads see invites committed by a preceding request.
    current_sender = db.query(WebUser).filter_by(id=sender.id).with_for_update().populate_existing().one_or_none()
    if not eligible(current_sender):
        raise AccessError('You cannot send invitations here.', 403)
    role = group_role(db, primary, rows, sender.id, lock=True)
    if not can_invite(role, policy, user_policy(db, group_id, sender.id, lock=True)):
        raise AccessError('You cannot send invitations here.', 403)
    sent = db.query(GroupInvite.id).filter(
        GroupInvite.sender_id == sender.id, GroupInvite.created_at > now - 86400,
    ).limit(SENDER_DAILY_LIMIT).with_for_update().all()
    if len(sent) >= SENDER_DAILY_LIMIT:
        raise AccessError('Daily invitation limit reached.', 429)
    if recipient is not None:
        if not invite_recipient_allowed(db, group_id, rows, sender.id, recipient):
            raise AccessError('An invitation could not be sent to that player.', 409)
        pending = db.query(GroupInvite.id).filter(
            GroupInvite.group_id == group_id, GroupInvite.recipient_id == recipient.id,
            or_((GroupInvite.state == 'pending') & (GroupInvite.expires_at > now),
                GroupInvite.state == 'requested'),
        ).with_for_update().first()
        if pending:
            raise AccessError('An invitation or join request already exists for that player.', 409)
    code = token_urlsafe(32) if recipient is None else None
    invite = GroupInvite(group_id=group_id, sender_id=sender.id,
                        recipient_id=recipient.id if recipient else None,
                        code_digest=sha256(code.encode()).hexdigest() if code else None,
                        created_at=now, expires_at=now + INVITE_TTL)
    db.add(invite)
    if recipient is not None:
        db.add(WebNotification(user_id=recipient.id, actor_id=sender.id, notification_type='group_invite',
                               target_type='group_invite', target_id=primary.id, created_at=now,
                               message='You have a QuestLog group invitation.'))
    audit(db, group_id, sender.id, 'invite_link_created' if code else 'invite_sent',
          recipient.id if recipient else None, now=now)
    return code


def grant_membership(db, primary, rows, recipient, role, now):
    if recipient.id == primary.owner_id or not eligible(recipient):
        raise AccessError('That account cannot be changed.', 409)
    existing = memberships(db, rows, recipient.id).with_for_update().all()
    if existing:
        for member in existing:
            member.role = role
    else:
        db.add(WebCommunityMember(community_id=primary.id, user_id=recipient.id,
                                  role=role, joined_at=now))
    user_policy(db, primary.community_group_id or primary.id, recipient.id, create=True).managed_membership = True


def respond(db, invite, group_id, primary, rows, viewer, policy, action, now):
    if (invite.state != 'pending' or invite.expires_at <= now
            or invite.recipient_id not in (None, viewer.id) or invite.sender_id == viewer.id):
        raise AccessError('Invitation unavailable.', 404)
    if action == 'decline':
        if invite.recipient_id != viewer.id:
            raise AccessError('Invitation unavailable.', 404)
        invite.state = 'declined'
        audit(db, group_id, viewer.id, 'invite_declined', now=now)
        return
    sender = db.get(WebUser, invite.sender_id)
    if (not eligible(sender)
            or not can_invite(group_role(db, primary, rows, invite.sender_id, lock=True), policy,
                              user_policy(db, group_id, invite.sender_id, lock=True))
            or not invite_recipient_allowed(db, group_id, rows, invite.sender_id, viewer)):
        raise AccessError('Invitation unavailable.', 404)
    prior = db.query(GroupInvite.id).filter_by(
        group_id=group_id, recipient_id=viewer.id, state='requested',
    ).with_for_update().first()
    if prior:
        raise AccessError('A join request is already waiting for approval.', 409)
    invite.recipient_id = viewer.id
    db.query(GroupInvite).filter(
        GroupInvite.group_id == group_id, GroupInvite.recipient_id == viewer.id,
        GroupInvite.id != invite.id, GroupInvite.state == 'pending',
    ).update({'state': 'revoked'}, synchronize_session=False)
    if requires_approval(db, primary, policy):
        invite.state = 'requested'
        if primary.owner_id != viewer.id:
            db.add(WebNotification(user_id=primary.owner_id, actor_id=viewer.id,
                                   notification_type='group_join_request', target_type='group_join_request',
                                   target_id=primary.id, message='A player requested to join your group.', created_at=now))
    else:
        grant_membership(db, primary, rows, viewer, 'member', now)
        invite.state = 'accepted'
    audit(db, group_id, viewer.id, 'invite_' + invite.state, now=now)
