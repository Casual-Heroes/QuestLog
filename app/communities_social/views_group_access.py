"""Browser endpoints for QuestLog group membership and invitations."""

from hashlib import sha256
import re
from datetime import datetime, timezone
from time import time

from django.contrib import messages
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters, sensitive_variables
from django.views.decorators.http import require_http_methods

from app.db import get_db_session
from app.questlog_web.helpers import get_web_user, web_admin_required, web_verified_required
from app.questlog_web.models import WebCommunity, WebCommunityMember, WebUser
from . import group_access as access
from .gamer_hubs import hub_for, hub_url_for


def group_url(db, group):
    if hub_for(db, group):
        return hub_url_for(db, group.id)
    from app.discovery_library.views_discovery import _community_slug
    return f'/communities/{_community_slug(group.name)}/'


def available_group(db, group_id):
    group = db.query(WebCommunity).filter_by(id=group_id, is_active=True, is_banned=False).first()
    if not group:
        raise Http404
    return group


def player(db, username, *, require_active=True):
    if not username or len(username) > 100:
        raise access.AccessError('Enter a QuestLog username.')
    matches = db.query(WebUser).filter_by(username=username).limit(2).all()
    if len(matches) != 1 or require_active and not access.eligible(matches[0]):
        raise access.AccessError('That QuestLog account is unavailable.', 404)
    return matches[0]


def edit_settings(db, group_id, primary, rows, actor, policy, data, *, is_admin, now):
    values = {f'{role}_label': access.label(data.get(f'{role}_label', ''), 40)
              for role in access.ROLE_LABELS}
    if len({value.casefold() for value in values.values()}) != len(values):
        raise access.AccessError('Choose a different label for each role.')
    name = access.label(data.get('name', ''), 200)
    if hub_for(db, primary) is None and name != primary.name:
        from .gamer_hubs import GamerHub, hub_table_available
        from app.discovery_library.views_discovery import _community_slug

        slug = _community_slug(name)
        if not slug or slug in {'invite', 'register'}:
            raise access.AccessError('Choose a group name that can be used in its QuestLog link.')
        candidates = db.query(WebCommunity.name).filter(
            WebCommunity.is_active.is_(True), WebCommunity.id.not_in([row.id for row in rows]),
        )
        if hub_table_available(db):
            candidates = candidates.filter(~WebCommunity.id.in_(db.query(GamerHub.community_id)))
        if any(_community_slug(existing) == slug for (existing,) in candidates):
            raise access.AccessError('That community address is already in use.', 409)
    join_rule = data.get('join_rule', '')
    if join_rule not in ('default', 'open', 'approval'):
        raise access.AccessError('Choose a join rule.')
    if policy is None:
        policy = access.GroupPolicy(group_id=group_id)
        db.add(policy)
    for field, value in values.items():
        setattr(policy, field, value)
    policy.officer_invites = data.get('officer_invites') == 'yes'
    policy.approval_required = {'default': None, 'open': False, 'approval': True}[join_rule]
    for row in rows:
        row.name = name
        row.updated_at = now
    access.audit(db, group_id, actor, 'admin_settings' if is_admin else 'owner_settings', now=now)


def manage_member(db, group_id, primary, rows, actor, action, data, *, is_admin, now):
    target = player(db, data.get('username', '').strip(), require_active=action == 'set_member')
    sender_action = action in ('pause_sender', 'resume_sender')
    if target.id == primary.owner_id and not sender_action:
        raise access.AccessError('The group owner role is fixed.', 409)
    if sender_action:
        if not is_admin:
            raise access.AccessError('Site admin required.', 403)
        policy = access.user_policy(db, group_id, target.id, create=True)
        policy.sender_paused = action == 'pause_sender'
        event = 'sender_paused' if policy.sender_paused else 'sender_resumed'
        if policy.sender_paused:
            db.query(access.GroupInvite).filter_by(group_id=group_id, sender_id=target.id, state='pending').update(
                {'state': 'revoked'}, synchronize_session=False,
            )
    elif action == 'remove_member':
        restriction = access.user_policy(db, group_id, target.id, create=True)
        restriction.removed = True
        restriction.managed_membership = False
        for membership in access.memberships(db, rows, target.id).with_for_update():
            db.delete(membership)
        db.query(access.GroupInvite).filter(
            access.GroupInvite.group_id == group_id, access.GroupInvite.recipient_id == target.id,
            access.GroupInvite.state.in_(('pending', 'requested')),
        ).update({'state': 'revoked'}, synchronize_session=False)
        event = 'member_removed'
    else:
        role = data.get('role')
        if role not in access.ASSIGNABLE_ROLES:
            raise access.AccessError('Choose an assignable role.')
        access.grant_membership(db, primary, rows, target, role, now)
        restriction = access.user_policy(db, group_id, target.id)
        if restriction:
            restriction.removed = False
        event = f'member_set_{role}'
    access.audit(db, group_id, actor, event, target.id, now=now)


def invite_action(db, group_id, primary, rows, viewer, policy, data, action, manager, now):
    raw_id = data.get('invite_id', '')
    if not re.fullmatch(r'[0-9]{1,10}', raw_id):
        raise access.AccessError('Invitation unavailable.', 404)
    invite = db.query(access.GroupInvite).filter_by(id=int(raw_id), group_id=group_id).with_for_update().first()
    if not invite:
        raise access.AccessError('Invitation unavailable.', 404)
    if action in ('accept', 'decline'):
        if invite.recipient_id != viewer.id:
            raise access.AccessError('Invitation unavailable.', 404)
        access.respond(db, invite, group_id, primary, rows, viewer, policy, action, now)
        return {'requested': 'Join request sent.', 'accepted': 'You joined the group.',
                'declined': 'Invitation declined.'}[invite.state]
    if action == 'revoke':
        own_pending = invite.sender_id == viewer.id and invite.state == 'pending'
        if not (manager or own_pending) or invite.state not in ('pending', 'requested'):
            raise access.AccessError('Invitation unavailable.', 404)
        invite.state = 'revoked'
    else:
        if not manager or invite.state != 'requested':
            raise access.AccessError('Join request unavailable.', 404)
        if action == 'approve':
            recipient = db.get(WebUser, invite.recipient_id)
            if not access.eligible(recipient):
                raise access.AccessError('That account cannot join.', 409)
            restriction = access.user_policy(db, group_id, recipient.id)
            if restriction and restriction.removed:
                raise access.AccessError('That account cannot join.', 409)
            if not access.memberships(db, rows, recipient.id).first():
                access.grant_membership(db, primary, rows, recipient, 'member', now)
        invite.state = 'accepted' if action == 'approve' else 'denied'
        if invite.recipient_id != viewer.id:
            from .group_alerts import notify
            notify(db, invite.recipient_id, viewer.id, 'group_join_result', primary.id,
                   'Your request to join was approved.' if action == 'approve' else 'Your request to join was declined.', now)
    access.audit(db, group_id, viewer.id, 'invite_' + invite.state, invite.recipient_id, now=now)


def group_context(db, group_id, primary, rows, viewer, role, policy, restriction, manager, is_admin, now):
    base = db.query(access.GroupInvite).filter_by(group_id=group_id)
    incoming = base.filter_by(recipient_id=viewer.id, state='pending').filter(
        access.GroupInvite.expires_at > now,
    ).order_by(access.GroupInvite.id.desc()).limit(50).all()
    outgoing = base if manager else base.filter_by(sender_id=viewer.id)
    outgoing = outgoing.order_by(
        access.GroupInvite.state.in_(('pending', 'requested')).desc(),
        access.GroupInvite.id.desc(),
    ).limit(50).all()
    requests = base.filter_by(state='requested').order_by(access.GroupInvite.id).limit(50).all() if manager else []
    audit = db.query(access.GroupAudit).filter_by(group_id=group_id).order_by(
        access.GroupAudit.id.desc(),
    ).limit(100).all() if is_admin else []
    ids = {row.sender_id for row in incoming + outgoing + requests} | {
        row.recipient_id for row in outgoing + requests if row.recipient_id
    }
    ids.update(entry.actor_id for entry in audit)
    ids.update(entry.target_id for entry in audit if entry.target_id is not None)
    names = dict(db.query(WebUser.id, WebUser.username).filter(WebUser.id.in_(ids)).all()) if ids else {}
    def show(invite):
        state = 'expired' if invite.state == 'pending' and invite.expires_at <= now else invite.state
        return {'id': invite.id, 'state': state, 'sender': names.get(invite.sender_id, 'Unavailable'),
                'recipient': names.get(invite.recipient_id, 'Unavailable') if invite.recipient_id else 'Invite link'}

    labels = {role_id: getattr(policy, f'{role_id}_label', None) or default
              for role_id, default in access.ROLE_LABELS.items()}
    audit_entries = [
        {
            'event': entry.event,
            'actor': names.get(entry.actor_id) or f'Unavailable account (ID {entry.actor_id})',
            'target': (
                names.get(entry.target_id) or f'Unavailable account (ID {entry.target_id})'
            ) if entry.target_id is not None else None,
            'timestamp': datetime.fromtimestamp(entry.created_at, timezone.utc),
        }
        for entry in audit
    ]
    paused = db.query(WebUser.username).join(
        access.GroupUserPolicy, access.GroupUserPolicy.user_id == WebUser.id,
    ).filter(access.GroupUserPolicy.group_id == group_id,
             access.GroupUserPolicy.sender_paused.is_(True)).order_by(WebUser.username).limit(100).all() if is_admin else []
    roster = []
    if manager:
        entries = db.query(WebUser.username, WebCommunityMember.role).join(
            WebCommunityMember, WebCommunityMember.user_id == WebUser.id,
        ).filter(WebCommunityMember.community_id.in_([row.id for row in rows])).distinct().order_by(
            WebUser.username, WebCommunityMember.role,
        ).limit(100).all()
        roster = [{'name': name, 'label': labels.get(role_id, role_id)} for name, role_id in entries]
    return {'web_user': viewer, 'group_name': primary.name, 'group_url': group_url(db, primary),
            'approval': access.requires_approval(db, primary, policy),
            'join_rule': 'default' if not policy or policy.approval_required is None
                else ('approval' if policy.approval_required else 'open'),
            'policy': policy, 'restriction': restriction, 'labels': labels, 'roles': access.ASSIGNABLE_ROLES,
            'member': bool(role), 'manager': manager, 'is_site_admin': is_admin,
            'can_invite': access.can_invite(role, policy, restriction),
            'incoming': [show(invite) for invite in incoming],
            'outgoing': [show(invite) for invite in outgoing],
            'requests': [show(invite) for invite in requests], 'audit': audit_entries, 'roster': roster,
            'paused_senders': [name for (name,) in paused]}


@sensitive_variables('code', 'context')
def manage(request, community_id, *, is_admin=False):
    viewer = request.web_user
    redirect_view = 'admin_group_access' if is_admin else 'group_access'
    page_context = {'web_user': viewer, 'active_page': 'admin' if is_admin else 'communities'}
    now = int(time())
    try:
        with get_db_session() as db:
            if not access.schema_ready(db):
                return render(request, 'questlog_web/group_access.html',
                              {**page_context, 'unavailable': True}, status=503)
            group = available_group(db, community_id)
            lock = request.method == 'POST'
            group_id, primary, rows = access.group_rows(db, group, lock=lock)
            policy = db.get(access.GroupPolicy, group_id, with_for_update=lock)
            restriction = access.user_policy(db, group_id, viewer.id, lock=lock)
            role = access.group_role(db, primary, rows, viewer.id, lock=lock)
            manager = role == 'owner' or is_admin
            own_invitation = db.query(access.GroupInvite.id).filter_by(group_id=group_id, recipient_id=viewer.id).first()
            if not (manager or role or own_invitation or (restriction and restriction.muted)
                    or primary.allow_discovery):
                raise Http404
            data = request.POST
            action = data.get('action', '')
            code = None
            notice = 'Saved.'
            if request.method == 'POST':
                if action in ('send', 'link'):
                    if not access.can_invite(role, policy, restriction):
                        raise access.AccessError('You cannot send invitations here.', 403)
                    recipient = player(db, data.get('username', '').strip()) if action == 'send' else None
                    code = access.issue(db, group_id, primary, rows, viewer, policy, recipient, now=now)
                    notice = 'Invitation sent.'
                elif action in ('accept', 'decline', 'revoke', 'approve', 'deny'):
                    notice = invite_action(db, group_id, primary, rows, viewer, policy, data, action, manager, now) or notice
                elif action in ('mute', 'unmute'):
                    preference = access.user_policy(db, group_id, viewer.id, create=True)
                    preference.muted = action == 'mute'
                    if preference.muted:
                        db.query(access.GroupInvite).filter_by(
                            group_id=group_id, recipient_id=viewer.id, state='pending',
                        ).update({'state': 'declined'}, synchronize_session=False)
                elif action == 'alerts' and role:
                    access.user_policy(db, group_id, viewer.id, create=True).event_alerts = data.get('event_alerts') == 'yes'
                elif action == 'settings' and manager:
                    edit_settings(db, group_id, primary, rows, viewer.id, policy, data, is_admin=is_admin, now=now)
                elif action in ('set_member', 'remove_member', 'pause_sender', 'resume_sender') and manager:
                    manage_member(db, group_id, primary, rows, viewer.id, action, data, is_admin=is_admin, now=now)
                elif action in ('pause_group', 'resume_group') and is_admin:
                    if policy is None:
                        policy = access.GroupPolicy(group_id=group_id)
                        db.add(policy)
                    policy.invites_paused = action == 'pause_group'
                    if policy.invites_paused:
                        db.query(access.GroupInvite).filter_by(group_id=group_id, state='pending').update(
                            {'state': 'revoked'}, synchronize_session=False,
                        )
                    access.audit(db, group_id, viewer.id, 'group_paused' if policy.invites_paused else 'group_resumed', now=now)
                else:
                    raise access.AccessError('Action unavailable.', 403)
                if not code:
                    messages.success(request, notice)
                    return redirect(redirect_view, community_id=community_id)

            if not is_admin and hub_for(db, primary):
                page_context['active_page'] = 'gamer_hubs'
            context = {**page_context, **group_context(
                db, group_id, primary, rows, viewer, role, policy, restriction, manager, is_admin, now,
            )}
            if code:
                context['invite_link'] = request.build_absolute_uri(reverse('group_invite_redeem')) + '#' + code
            return render(request, 'questlog_web/group_access.html', context)
    except access.AccessError as exc:
        if exc.status == 404:
            raise Http404 from exc
        messages.error(request, str(exc))
        return redirect(redirect_view, community_id=community_id)


@require_http_methods(['GET', 'POST'])
@csrf_protect
@never_cache
@web_verified_required
def group_access(request, community_id):
    return manage(request, community_id)


@require_http_methods(['GET', 'POST'])
@csrf_protect
@never_cache
@web_admin_required
def admin_group_access(request, community_id):
    return manage(request, community_id, is_admin=True)


@require_http_methods(['GET', 'POST'])
@csrf_protect
@never_cache
def redeem(request):
    if request.method == 'GET':
        response = render(request, 'questlog_web/group_invite_redeem.html', {'web_user': get_web_user(request)})
    else:
        response = redeem_post(request)
    response['Referrer-Policy'] = 'same-origin'
    return response


@web_verified_required
@sensitive_post_parameters('code')
@sensitive_variables('code', 'context')
def redeem_post(request):
    context = {'web_user': request.web_user}
    code = request.POST.get('code', '').strip()
    action = request.POST.get('action')
    try:
        with get_db_session() as db:
            if not access.schema_ready(db):
                raise access.AccessError('Invitations are temporarily unavailable.', 503)
            if not re.fullmatch(r'[A-Za-z0-9_-]{43}', code) or action not in ('preview', 'accept'):
                raise access.AccessError('Invitation unavailable.', 404)
            digest = sha256(code.encode()).hexdigest()
            invite = db.query(access.GroupInvite).filter_by(code_digest=digest).first()
            if not invite:
                raise access.AccessError('Invitation unavailable.', 404)
            anchor = db.get(WebCommunity, invite.group_id)
            if not anchor:
                raise access.AccessError('Invitation unavailable.', 404)
            # A linked platform can change primary while retaining the original anchor.
            group = db.query(WebCommunity).filter(
                (WebCommunity.id == anchor.id) | (WebCommunity.community_group_id == anchor.id),
                WebCommunity.is_active.is_(True), WebCommunity.is_banned.is_(False),
            ).order_by(WebCommunity.id).first()
            if not group:
                raise access.AccessError('Invitation unavailable.', 404)
            group_id, primary, rows = access.group_rows(db, group, lock=action == 'accept')
            if group_id != invite.group_id:
                raise access.AccessError('Invitation unavailable.', 404)
            if action == 'accept':
                invite = db.query(access.GroupInvite).filter_by(id=invite.id).with_for_update().populate_existing().one_or_none()
            now = int(time())
            policy = db.get(access.GroupPolicy, group_id, with_for_update=action == 'accept')
            sender = db.get(WebUser, invite.sender_id) if invite else None
            if (not invite or invite.state != 'pending' or invite.expires_at <= now or invite.recipient_id is not None
                    or not access.eligible(sender) or not access.can_invite(
                        access.group_role(db, primary, rows, sender.id), policy,
                        access.user_policy(db, group_id, sender.id),
                    ) or not access.invite_recipient_allowed(db, group_id, rows, sender.id, request.web_user)):
                raise access.AccessError('Invitation unavailable.', 404)
            if action == 'accept':
                access.respond(db, invite, group_id, primary, rows, request.web_user, policy, action, now)
                messages.success(request, 'Join request sent.' if invite.state == 'requested' else 'You joined the group.')
                return redirect('group_access', community_id=primary.id)
            hub = hub_for(db, primary)
            parent = db.get(WebCommunity, hub.parent_id) if hub and hub.parent_id else None
            context.update(code=code, group_name=primary.name, sender=sender.username,
                           parent_name=parent.name if parent and parent.is_active and not parent.is_banned else None,
                           approval=access.requires_approval(db, primary, policy))
    except access.AccessError as exc:
        return render(request, 'questlog_web/group_invite_redeem.html', {**context, 'error': str(exc)}, status=exc.status)
    return render(request, 'questlog_web/group_invite_redeem.html', context)
