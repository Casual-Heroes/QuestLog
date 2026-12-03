"""Owner inbox and decisions on the existing QuestLog handoff ledger."""
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.alfador_tracker.database import session
from questlog_handoff_reviews import bridge, context, execution, store, supporting
from questlog_handoff_reviews.views import apply_decision
from .web_body import owner_only

TARGETS = {
    'server_a': 'Server A · QuestLog',
    'server_b': 'Server B · Core',
    'desktop': 'Mythic · Desktop',
    'addon': 'Mythic · Add-on',
}
DECIDED = ('approved', 'acknowledged', 'rejected', 'revoked')
LABELS = {
    'pending_review': 'Needs review',
    'ready': 'Ready for decision',
    'needs_info': 'Waiting for details',
    'approved': 'Approved',
    'expired': 'Approval expired',
    'acknowledged': 'Acknowledged',
    'rejected': 'Rejected',
    'revoked': 'Revoked',
}
WORK_LABELS = {
    'queued': 'Queued',
    'claimed': 'Accepted by worker',
    'dispatched_to_chat': 'Delivered to worker',
    'running': 'In progress',
    'blocked': 'Blocked',
    'failed': 'Failed',
    'reconcile_required': 'Needs reconciliation',
    'completion_unverified': 'Waiting for verified receipt',
}


def reviewer(request: HttpRequest) -> bool:
    user = getattr(request, 'user', None)
    return bool(user and user.is_authenticated and user.is_superuser and request.web_user.is_admin
                and not getattr(request.web_user, 'is_disabled', False))


def card(row: dict) -> dict:
    packet = row.get('context') or {}
    description = packet.get('description') or {}
    plan = row.get('plan') or {}
    progress = row.get('execution') or {}
    owner_action = execution.owner_action(row)
    status = 'Device update'
    tone = 'information'
    if owner_action:
        status, tone = 'Needs your approval', 'pending'
    elif progress.get('verified_receipt'):
        status, tone = 'Verified completion', 'completed'
    elif row['status'] in DECIDED or row['status'] == 'expired':
        status = LABELS[row['status']]
        if row['status'] == 'approved':
            status = WORK_LABELS.get(progress.get('state'), status)
            tone = {'failed': 'failed', 'running': 'in_progress'}.get(progress.get('state'), 'approved')
    elif packet.get('kind') == 'action_request':
        status = 'Waiting for device preparation'
    return {
        'title': description.get('title') or packet.get('document_title') or row['path'].rsplit('/', 1)[-1],
        'publisher': description.get('publisher') or packet.get('declared_publisher') or TARGETS.get(row['source'], row['source']),
        'target': TARGETS.get(description.get('target') or plan.get('target')),
        'summary': description.get('summary') or packet.get('summary'),
        'status': status,
        'tone': tone,
        'action': owner_action,
        'execution': progress.get('label'),
        'url': reverse('alfador_web_handoff_review', kwargs={'identity': row['id']}),
    }


def mailbox(request: HttpRequest) -> dict | None:
    if not reviewer(request):
        return None
    table = store.reviews
    try:
        with session() as db:
            store.authorized(db, request.web_user.id)
            pending = execution.pending_owner_reviews(db, owner=request.web_user.id)
            query = select(table).where(supporting.visible()).order_by(table.c.created_at.desc(), table.c.id)
            decisions = db.execute(query.where(table.c.status.in_(('approved', 'rejected', 'revoked'))).limit(8)).mappings().all()
            updates = db.execute(query.where(table.c.status.in_(('pending_review', 'ready', 'needs_info', 'acknowledged')),
                                             table.c.id.not_in([row['id'] for row in pending])).limit(8)).mappings().all()
            outgoing = execution.attach(db, context.attach(db, [store.public(row) for row in decisions]))
            information = context.attach(db, [store.public(row) for row in updates])
    except (SQLAlchemyError, store.Rejected):
        return None
    return {
        'inbox': [card(row) for row in pending],
        'outbox': [card(row) for row in outgoing],
        'updates': [card(row) for row in information],
        'folder': 'outbox' if request.GET.get('mail') == 'outbox' else 'inbox',
    }


def selected_review(db, identity: str) -> dict:
    table = store.reviews
    row = db.execute(select(table).where(table.c.id == identity, supporting.visible())).mappings().first()
    store.require(row is not None, 'not_found', 404)
    prepared = context.attach(db, [store.public(row)])
    return execution.attach(db, bridge.attach(db, prepared))[0]


def decision_input(request: HttpRequest, row: dict) -> dict:
    action = execution.owner_action(row)
    packet = row['context'] or {}
    continued = (row['execution'].get('continuation') or {}).get('candidate_digest') or ''
    expected = {
        'revision': str(row['revision']), 'sha256': row['sha256'],
        'context_digest': packet.get('context_digest') or '',
        'plan_digest': row['plan_digest'] or '', 'continuation_digest': continued,
    }
    store.require(action and all(request.POST.getlist(key) == [value] for key, value in expected.items()),
                  'review_changed_reload_required', 409)
    decision = request.POST.getlist('decision')
    base = {'expected_revision': row['revision'], 'sha256': row['sha256']}
    if decision == ['reject']:
        reason = request.POST.get('reason', '').strip()
        store.require(bool(reason), 'rejection_reason_required')
        return {**base, 'action': 'reject', 'plan_digest': row['plan_digest'], 'reason': reason}
    store.require(decision == ['approve'], 'invalid_decision')
    data = {**base, 'action': action, 'context_digest': packet['context_digest']}
    if continued:
        data['continuation_digest'] = continued
    return data


@require_http_methods(['GET', 'POST'])
@csrf_protect
@owner_only(sign_in='alfador_web_handoff_review')
def review(request: HttpRequest, identity) -> HttpResponse:
    if not reviewer(request):
        raise Http404
    identity = str(identity)
    if request.method == 'POST' and (request.content_type != 'application/x-www-form-urlencoded'
                                    or len(request.body) > 4096):
        return HttpResponse(status=400)
    try:
        with session() as db:
            store.authorized(db, request.web_user.id)
            row = selected_review(db, identity)
            if request.method == 'POST':
                apply_decision(db, request.web_user.id, identity, decision_input(request, row))
                return redirect(reverse('alfador_web') + '?mail=outbox#handoff-messages')
    except store.Rejected as exc:
        if exc.status in (403, 404):
            raise Http404 from None
        if exc.code == 'rejection_reason_required':
            return HttpResponse('Enter a reason before rejecting the request.', status=400,
                                content_type='text/plain; charset=utf-8')
        status = 409 if exc.status < 500 else 503
        message = 'This review changed. Reopen it to check the current request.' if status == 409 else 'Handoff reviews are temporarily unavailable.'
        return HttpResponse(message, status=status, content_type='text/plain; charset=utf-8')
    except SQLAlchemyError:
        return HttpResponse('Handoff reviews are temporarily unavailable.', status=503,
                            content_type='text/plain; charset=utf-8')
    from .dashboard_preview import ANIMATED_ASSETS, protect_dashboard
    return protect_dashboard(render(request, 'alfador_ai/dashboard_handoff_review.html', {
        'handoff': card(row), 'record': row, 'dashboard_style': ANIMATED_ASSETS[0],
    }), owner_forms=True)
