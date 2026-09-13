"""Centrally restrict QuestLog services for failed Discord identity checks."""

from django.http import JsonResponse
from django.shortcuts import redirect

from app.db import get_db_session
from app.questlog_web.discord_protection import is_discord_restricted
from app.questlog_web.models import WebUser


class DiscordProtectionMiddleware:
    """Keep restricted users out of authenticated services while preserving appeal."""

    ALLOWED_PREFIXES = (
        '/account-protection/',
        '/auth/discord/sso/',
        '/logout/',
        '/static/',
        '/media/',
    )

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user_id = request.session.get('web_user_id')
        if user_id and not request.path.startswith(self.ALLOWED_PREFIXES):
            with get_db_session() as db:
                user = db.query(WebUser).filter_by(id=user_id).first()
                restricted = is_discord_restricted(user)

            if restricted:
                accepts_json = (
                    request.path.startswith('/api/')
                    or 'application/json' in request.headers.get('Accept', '')
                )
                if accepts_json:
                    return JsonResponse({
                        'error': 'discord_account_restricted',
                        'message': 'This Discord identity does not meet the account protection requirements.',
                        'appeal_url': '/account-protection/',
                    }, status=403)
                return redirect('questlog_web_discord_protection')

        return self.get_response(request)
