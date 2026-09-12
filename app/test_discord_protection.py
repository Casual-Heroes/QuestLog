import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from django.http import HttpResponse

from app.discord_protection_middleware import DiscordProtectionMiddleware
from app.questlog_web.discord_protection import (
    DISCORD_EPOCH_MS,
    DiscordAssessment,
    apply_discord_assessment,
    assess_discord_identity,
    discord_account_created_at,
    grandfather_discord_user,
)


def _snowflake_for(timestamp):
    return str(((int(timestamp) * 1000 - DISCORD_EPOCH_MS) << 22))


@override_settings(DISCORD_MIN_ACCOUNT_AGE_DAYS=60)
class DiscordProtectionPolicyTests(SimpleTestCase):
    now = 2_000_000_000

    def test_verified_established_human_account_is_approved(self):
        discord_id = _snowflake_for(self.now - (61 * 86400))
        result = assess_discord_identity({
            'id': discord_id,
            'verified': True,
            'bot': False,
        }, now=self.now)

        self.assertTrue(result.approved)
        self.assertEqual(result.reasons, ())
        self.assertEqual(discord_account_created_at(discord_id), self.now - (61 * 86400))

    def test_unverified_email_is_restricted(self):
        result = assess_discord_identity({
            'id': _snowflake_for(self.now - (365 * 86400)),
            'verified': False,
        }, now=self.now)

        self.assertFalse(result.approved)
        self.assertIn('email_unverified', result.reasons)

    def test_account_younger_than_minimum_is_flagged_without_auto_restriction(self):
        result = assess_discord_identity({
            'id': _snowflake_for(self.now - (30 * 86400)),
            'verified': True,
        }, now=self.now)

        self.assertTrue(result.approved)
        self.assertIn('account_too_new', result.reasons)

    def test_bot_and_moderation_quarantine_are_restricted(self):
        result = assess_discord_identity({
            'id': _snowflake_for(self.now - (365 * 86400)),
            'verified': True,
            'bot': True,
        }, now=self.now, moderation_reasons=('moderation_quarantine',))

        self.assertEqual(
            result.reasons,
            ('bot_account', 'moderation_quarantine'),
        )

    def test_missing_live_email_claim_requires_reauthorization(self):
        result = assess_discord_identity({
            'id': _snowflake_for(self.now - (365 * 86400)),
        }, now=self.now)

        self.assertIn('reauth_required', result.reasons)

    def test_assessment_persists_separate_discord_fields(self):
        user = SimpleNamespace(
            discord_protection_status=None,
            discord_appeal_message='old',
            discord_appealed_at=123,
            listener_api_key='ql_existing',
            listener_auth_code='one-time-code',
            listener_auth_code_exp=999,
        )
        assessment = DiscordAssessment(
            approved=False,
            reasons=('account_too_new',),
            email_verified=True,
            account_created_at=111,
            checked_at=222,
        )

        apply_discord_assessment(user, assessment)

        self.assertEqual(user.discord_protection_status, 'restricted')
        self.assertEqual(json.loads(user.discord_protection_reasons), ['account_too_new'])
        self.assertTrue(user.discord_email_verified)
        self.assertIsNone(user.listener_api_key)
        self.assertIsNone(user.listener_auth_code)

    def test_admin_approved_exemption_is_preserved_by_future_audits(self):
        user = SimpleNamespace(
            discord_protection_status='exempt',
            discord_email_verified=None,
            discord_account_created_at=None,
            discord_protection_reasons=None,
            discord_protection_checked_at=None,
            discord_appeal_message=None,
            discord_appealed_at=None,
        )
        assessment = DiscordAssessment(
            approved=False,
            reasons=('email_unverified',),
            email_verified=False,
            account_created_at=111,
            checked_at=222,
        )

        apply_discord_assessment(user, assessment)

        self.assertEqual(user.discord_protection_status, 'exempt')
        self.assertIsNone(user.discord_protection_reasons)

    def test_existing_member_can_be_grandfathered_without_claiming_verification(self):
        user = SimpleNamespace(
            discord_protection_status='restricted',
            discord_protection_reasons='["reauth_required"]',
            discord_email_verified=None,
            discord_account_created_at=111,
            discord_protection_checked_at=222,
            discord_appeal_message='pending appeal',
            discord_appealed_at=333,
        )

        grandfather_discord_user(user)

        self.assertEqual(user.discord_protection_status, 'grandfathered')
        self.assertEqual(user.discord_protection_reasons, '[]')
        self.assertIsNone(user.discord_appeal_message)


class DiscordProtectionMiddlewareTests(SimpleTestCase):
    def test_restricted_api_request_receives_403(self):
        request = RequestFactory().get('/api/posts/', HTTP_ACCEPT='application/json')
        request.session = {'web_user_id': 7}
        user = SimpleNamespace(
            discord_id='123',
            discord_protection_status='restricted',
            is_admin=False,
            is_mod=False,
        )
        db = SimpleNamespace()
        db.query = lambda model: SimpleNamespace(
            filter_by=lambda **kwargs: SimpleNamespace(first=lambda: user)
        )
        context = MagicMock()
        context.__enter__.return_value = db

        with patch(
            'app.discord_protection_middleware.get_db_session',
            return_value=context,
        ):
            response = DiscordProtectionMiddleware(lambda req: HttpResponse('ok'))(request)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(json.loads(response.content)['error'], 'discord_account_restricted')

    def test_appeal_page_remains_available(self):
        request = RequestFactory().get('/account-protection/')
        request.session = {'web_user_id': 7}
        response = DiscordProtectionMiddleware(lambda req: HttpResponse('ok'))(request)
        self.assertEqual(response.status_code, 200)
