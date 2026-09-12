"""Audit existing QuestLog accounts linked to Discord."""

import json
import time

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from app.db import get_db_session
from app.questlog_web.discord_protection import (
    BLOCKED_STATUSES,
    apply_discord_assessment,
    assess_discord_identity,
    moderation_reasons_for,
)
from app.questlog_web.models import WebUser
from app.utils.encryption import decrypt_token, encrypt_token


class Command(BaseCommand):
    help = (
        'Check linked Discord accounts for verified email, minimum age, and '
        'active QuestLog-managed moderation restrictions.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--enforce', action='store_true',
            help='Update accounts already denied at creation; never restrict an existing allowed member.',
        )
        parser.add_argument('--limit', type=int, default=0)
        parser.add_argument('--json', action='store_true', dest='as_json')

    def _refresh_access_token(self, user):
        if not user.discord_refresh_token_enc:
            return None
        refresh_token = decrypt_token(user.discord_refresh_token_enc)
        response = requests.post(
            'https://discord.com/api/oauth2/token',
            data={
                'grant_type': 'refresh_token',
                'refresh_token': refresh_token,
                'client_id': settings.DISCORD_CLIENT_ID,
                'client_secret': settings.DISCORD_CLIENT_SECRET,
            },
            headers={'Content-Type': 'application/x-www-form-urlencoded'},
            timeout=10,
        )
        if response.status_code >= 500:
            raise requests.RequestException(
                f'Discord token endpoint returned HTTP {response.status_code}'
            )
        if response.status_code != 200:
            return None
        token_data = response.json()
        access_token = token_data.get('access_token')
        if not access_token:
            return None
        user.discord_access_token_enc = encrypt_token(access_token)
        if token_data.get('refresh_token'):
            user.discord_refresh_token_enc = encrypt_token(token_data['refresh_token'])
        expires_in = int(token_data.get('expires_in') or 0)
        user.discord_token_expires_at = int(time.time()) + expires_in if expires_in else None
        return access_token

    def _discord_data(self, user):
        if not user.discord_access_token_enc:
            return {'id': user.discord_id}, 'reauth_required'
        try:
            access_token = decrypt_token(user.discord_access_token_enc)
            response = requests.get(
                'https://discord.com/api/v10/users/@me',
                headers={'Authorization': f'Bearer {access_token}'},
                timeout=10,
            )
            if response.status_code == 401:
                access_token = self._refresh_access_token(user)
                if not access_token:
                    return {'id': user.discord_id}, 'reauth_required'
                response = requests.get(
                    'https://discord.com/api/v10/users/@me',
                    headers={'Authorization': f'Bearer {access_token}'},
                    timeout=10,
                )
            if response.status_code != 200:
                return {'id': user.discord_id}, 'audit_unavailable'
            data = response.json()
            if str(data.get('id') or '') != str(user.discord_id):
                return {'id': user.discord_id}, 'reauth_required'
            return data, None
        except requests.RequestException:
            return {'id': user.discord_id}, 'audit_unavailable'
        except Exception:
            return {'id': user.discord_id}, 'reauth_required'

    def handle(self, *args, **options):
        enforce = options['enforce']
        results = []
        counts = {
            'approved': 0, 'restricted': 0, 'exempt': 0, 'grandfathered': 0,
            'reauth_required': 0, 'unavailable': 0,
        }

        try:
            with get_db_session() as db:
                query = db.query(WebUser).filter(WebUser.discord_id.isnot(None)).order_by(WebUser.id)
                if options['limit'] > 0:
                    query = query.limit(options['limit'])

                for user in query.all():
                    discord_data, fetch_reason = self._discord_data(user)
                    if fetch_reason == 'audit_unavailable':
                        counts['unavailable'] += 1
                        results.append({
                            'web_user_id': user.id,
                            'username': user.username,
                            'discord_id': str(user.discord_id),
                            'status': 'not_checked',
                            'reasons': ['audit_unavailable'],
                            'account_created_at': None,
                        })
                        continue
                    moderation = set(moderation_reasons_for(db, user.discord_id))
                    if fetch_reason:
                        moderation.add(fetch_reason)
                    assessment = assess_discord_identity(
                        discord_data,
                        moderation_reasons=moderation,
                    )
                    status = (
                        user.discord_protection_status
                        if user.discord_protection_status in {'exempt', 'grandfathered'}
                        else ('approved' if assessment.approved else 'restricted')
                    )
                    counts[status] += 1
                    if 'reauth_required' in assessment.reasons:
                        counts['reauth_required'] += 1
                    results.append({
                        'web_user_id': user.id,
                        'username': user.username,
                        'discord_id': str(user.discord_id),
                        'status': status,
                        'reasons': list(assessment.reasons),
                        'account_created_at': assessment.account_created_at,
                    })
                    if enforce and user.discord_protection_status in BLOCKED_STATUSES:
                        apply_discord_assessment(user, assessment)

                if enforce:
                    db.commit()
                else:
                    db.rollback()
        except Exception as error:
            raise CommandError(
                'Discord audit failed. Run ensure_discord_protection first if the schema is not current: '
                f'{error}'
            ) from error

        report = {
            'mode': 'enforced' if enforce else 'dry_run',
            'minimum_account_age_days': getattr(settings, 'DISCORD_MIN_ACCOUNT_AGE_DAYS', 60),
            'counts': counts,
            'accounts': results,
        }
        if options['as_json']:
            self.stdout.write(json.dumps(report, indent=2, sort_keys=True))
            return

        self.stdout.write(
            f"Discord audit ({report['mode']}): {counts['approved']} approved, "
            f"{counts['restricted']} restricted, {counts['exempt']} exempt, "
            f"{counts['grandfathered']} grandfathered, "
            f"{counts['reauth_required']} require re-authorization, "
            f"{counts['unavailable']} not checked due to API availability"
        )
        for row in results:
            if row['status'] != 'approved':
                self.stdout.write(
                    f"- web_user={row['web_user_id']} username={row['username']} "
                    f"discord_id={row['discord_id']} reasons={','.join(row['reasons'])}"
                )
