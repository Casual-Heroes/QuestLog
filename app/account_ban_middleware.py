"""Enforce QuestLog account restrictions across every session identity."""

from django.http import HttpResponseForbidden, JsonResponse
from sqlalchemy import or_

from app.db import get_db_session
from app.questlog_web.models import WebUser


def _session_identity_filters(request):
    """Return WebUser predicates for every identity carried by this session."""
    session = request.session
    filters = []

    web_user_id = session.get('web_user_id')
    if web_user_id:
        try:
            filters.append(WebUser.id == int(web_user_id))
        except (TypeError, ValueError):
            # A malformed canonical identity is never safe to keep using.
            return None

    pending_2fa_user_id = session.get('web_2fa_pending_user_id')
    if pending_2fa_user_id:
        try:
            filters.append(WebUser.id == int(pending_2fa_user_id))
        except (TypeError, ValueError):
            return None

    discord_ids = {
        str(value)
        for value in (
            session.get('discord_session_id'),
            (session.get('discord_user') or {}).get('id')
            if isinstance(session.get('discord_user'), dict) else None,
        )
        if value
    }
    if discord_ids:
        filters.append(WebUser.discord_id.in_(discord_ids))

    fluxer_id = session.get('fluxer_session_id')
    if fluxer_id:
        filters.append(WebUser.fluxer_id == str(fluxer_id))

    django_user = getattr(request, 'user', None)
    if (
        django_user is not None
        and getattr(django_user, 'is_authenticated', False)
        and getattr(django_user, 'username', '')
    ):
        filters.append(WebUser.username == django_user.username)

    return filters


def session_has_restricted_account(request):
    """Return true when any known identity maps to a banned/disabled account."""
    filters = _session_identity_filters(request)
    if filters is None:
        return True
    if not filters:
        return False

    with get_db_session() as db:
        return db.query(WebUser.id).filter(
            or_(*filters),
            or_(WebUser.is_banned == True, WebUser.is_disabled == True),  # noqa: E712
        ).first() is not None


class AccountBanMiddleware:
    """Make the canonical ban follow all known aliases in a shared session."""

    STATIC_PREFIXES = ('/static/', '/media/')

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if (
            not request.path.startswith(self.STATIC_PREFIXES)
            and session_has_restricted_account(request)
        ):
            request.session.flush()
            if (
                request.path.startswith('/api/')
                or 'application/json' in request.headers.get('Accept', '')
            ):
                response = JsonResponse({
                    'error': 'account_suspended',
                    'message': 'This account has been suspended.',
                }, status=403)
            else:
                response = HttpResponseForbidden('This account has been suspended.')
            response['Cache-Control'] = 'no-store'
            return response

        return self.get_response(request)
