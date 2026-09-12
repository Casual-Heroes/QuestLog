from unittest import TestCase, mock

from app.questlog_web.discord_protection import (
    DISCORD_EPOCH_MS,
    assess_discord_identity,
)


def _discord_snowflake(created_at_seconds):
    timestamp_ms = int(created_at_seconds) * 1000
    return str((timestamp_ms - DISCORD_EPOCH_MS) << 22)


class DiscordProtectionPolicyTests(TestCase):
    def test_new_account_age_is_review_only(self):
        now = 2_000_000_000
        discord_data = {
            'id': _discord_snowflake(now - 86400),
            'verified': True,
        }
        with mock.patch(
            'app.questlog_web.discord_protection.minimum_account_age_days',
            return_value=60,
        ):
            assessment = assess_discord_identity(discord_data, now=now)

        self.assertTrue(assessment.approved)
        self.assertIn('account_too_new', assessment.reasons)

    def test_actual_discord_safety_failures_still_block(self):
        now = 2_000_000_000
        discord_data = {
            'id': _discord_snowflake(now - (365 * 86400)),
            'verified': False,
            'bot': True,
        }
        assessment = assess_discord_identity(discord_data, now=now)

        self.assertFalse(assessment.approved)
        self.assertIn('email_unverified', assessment.reasons)
        self.assertIn('bot_account', assessment.reasons)
