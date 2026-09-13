"""Discord identity checks used by QuestLog authentication and audits."""

import json
import time
from dataclasses import dataclass

from django.conf import settings
from sqlalchemy import text


DISCORD_EPOCH_MS = 1420070400000
STATUS_APPROVED = 'approved'
STATUS_RESTRICTED = 'restricted'
STATUS_APPEAL_PENDING = 'appeal_pending'
STATUS_EXEMPT = 'exempt'
STATUS_GRANDFATHERED = 'grandfathered'
BLOCKED_STATUSES = {STATUS_RESTRICTED, STATUS_APPEAL_PENDING}
PRESERVED_STATUSES = {STATUS_EXEMPT, STATUS_GRANDFATHERED}

REASON_MESSAGES = {
    'email_unverified': 'The email address on this Discord account is not verified.',
    'account_too_new': 'This Discord account is new and has been flagged for staff review.',
    'invalid_discord_id': 'The Discord account creation date could not be verified.',
    'bot_account': 'Bot and system accounts cannot use member services.',
    'moderation_quarantine': 'This Discord identity has an active moderation restriction.',
    'reauth_required': 'Discord must be re-authorized so the account can be checked.',
}


@dataclass(frozen=True)
class DiscordAssessment:
    approved: bool
    reasons: tuple[str, ...]
    email_verified: bool | None
    account_created_at: int | None
    checked_at: int

    def reason_messages(self):
        return [REASON_MESSAGES.get(reason, reason) for reason in self.reasons]


def minimum_account_age_days():
    return max(1, int(getattr(settings, 'DISCORD_MIN_ACCOUNT_AGE_DAYS', 60)))


def discord_account_created_at(discord_id):
    """Derive a Discord account creation timestamp from its snowflake ID."""
    try:
        snowflake = int(str(discord_id))
        if snowflake <= 0:
            return None
        return ((snowflake >> 22) + DISCORD_EPOCH_MS) // 1000
    except (TypeError, ValueError, OverflowError):
        return None


def moderation_reasons_for(db, discord_id):
    """Return active QuestLog-managed Discord moderation failures."""
    try:
        rows = db.execute(text("""
            SELECT COALESCE(is_bot, 0), COALESCE(is_quarantined, 0)
            FROM guild_members
            WHERE user_id=:discord_id AND left_at IS NULL
              AND (COALESCE(is_bot, 0)=1 OR COALESCE(is_quarantined, 0)=1)
        """), {'discord_id': int(discord_id)}).fetchall()
    except (TypeError, ValueError):
        return ('invalid_discord_id',)

    reasons = set()
    for is_bot, is_quarantined in rows:
        if is_bot:
            reasons.add('bot_account')
        if is_quarantined:
            reasons.add('moderation_quarantine')
    return tuple(sorted(reasons))


def assess_discord_identity(discord_data, *, now=None, moderation_reasons=(),
                            require_live_email_check=True):
    """Evaluate the server-authoritative Discord access policy."""
    now = int(now or time.time())
    reasons = set(moderation_reasons or ())
    discord_id = str((discord_data or {}).get('id') or '')
    created_at = discord_account_created_at(discord_id)
    verified_value = (discord_data or {}).get('verified')
    email_verified = verified_value if isinstance(verified_value, bool) else None

    if require_live_email_check:
        if email_verified is not True:
            reasons.add('email_unverified' if email_verified is False else 'reauth_required')

    if not created_at or created_at > now:
        reasons.add('invalid_discord_id')
    elif now - created_at < minimum_account_age_days() * 86400:
        reasons.add('account_too_new')

    if (discord_data or {}).get('bot') or (discord_data or {}).get('system'):
        reasons.add('bot_account')

    ordered = tuple(sorted(reasons))
    # Account age is useful context for staff abuse review, but it is not an
    # access requirement. Preserve the signal without restricting the member.
    blocking_reasons = reasons - {'account_too_new'}
    return DiscordAssessment(
        approved=not blocking_reasons,
        reasons=ordered,
        email_verified=email_verified,
        account_created_at=created_at,
        checked_at=now,
    )


def apply_discord_assessment(user, assessment, *, preserve_exemption=True):
    """Persist an assessment on a WebUser without committing the session."""
    if preserve_exemption and user.discord_protection_status in PRESERVED_STATUSES:
        return
    user.discord_email_verified = assessment.email_verified
    user.discord_account_created_at = assessment.account_created_at
    user.discord_protection_status = (
        STATUS_APPROVED if assessment.approved else STATUS_RESTRICTED
    )
    user.discord_protection_reasons = json.dumps(list(assessment.reasons))
    user.discord_protection_checked_at = assessment.checked_at
    if assessment.approved:
        user.discord_appeal_message = None
        user.discord_appealed_at = None
    else:
        # Revoke desktop credentials immediately; browser sessions are blocked
        # centrally by middleware and can still reach the appeal/re-check flow.
        user.listener_api_key = None
        user.listener_auth_code = None
        user.listener_auth_code_exp = None


def grandfather_discord_user(user, assessment=None):
    """Keep a pre-policy QuestLog member unrestricted without claiming a pass."""
    user.discord_protection_status = STATUS_GRANDFATHERED
    user.discord_protection_reasons = '[]'
    user.discord_appeal_message = None
    user.discord_appealed_at = None
    if assessment:
        user.discord_email_verified = assessment.email_verified
        user.discord_account_created_at = assessment.account_created_at
        user.discord_protection_checked_at = assessment.checked_at


def protection_reason_codes(user):
    try:
        reasons = json.loads(user.discord_protection_reasons or '[]')
    except (TypeError, ValueError, json.JSONDecodeError):
        reasons = []
    return [reason for reason in reasons if isinstance(reason, str)]


def protection_reason_messages(user):
    return [REASON_MESSAGES.get(reason, reason) for reason in protection_reason_codes(user)]


def is_discord_restricted(user):
    return bool(
        user
        and getattr(user, 'discord_id', None)
        and getattr(user, 'discord_protection_status', None) in BLOCKED_STATUSES
        and not getattr(user, 'is_admin', False)
        and not getattr(user, 'is_mod', False)
    )
