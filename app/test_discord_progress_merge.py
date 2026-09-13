import inspect

from django.test import SimpleTestCase

from app.questlog_web.views_auth import (
    _discord_progress_totals,
    discord_link_callback,
    discord_sso_callback,
)


class DiscordProgressMergeTests(SimpleTestCase):
    def test_level_23_discord_balance_is_preserved_without_double_counting_xp(self):
        guild_rows = [
            (248806476150210571, 8017.65, 540, 5812, 10434, 6, 1247, 1_786_733_130),
        ]

        self.assertEqual(
            _discord_progress_totals(10, 0, guild_rows),
            (8017, 540),
        )

    def test_unspent_discord_tokens_are_preserved_when_questlog_xp_is_higher(self):
        guild_rows = [
            (248806476150210571, 8017.65, 540, 0, 0, 0, 0, 1_786_733_130),
        ]

        self.assertEqual(
            _discord_progress_totals(9000, 25, guild_rows),
            (9000, 565),
        )

    def test_already_migrated_guild_cannot_import_the_same_tokens_twice(self):
        guild_rows = [
            (248806476150210571, 2, 10, 1, 0, 0, 0, 1_786_733_130),
        ]

        self.assertEqual(
            _discord_progress_totals(
                8025,
                540,
                guild_rows,
                migrated_guild_ids={'248806476150210571'},
            ),
            (8025, 540),
        )

    def test_discord_sso_finalizes_every_account_resolution_path(self):
        source = inspect.getsource(discord_sso_callback)

        self.assertIn("'discord_sso_existing'", source)
        self.assertIn("'discord_sso_email_match'", source)
        self.assertIn("'discord_sso_new_account'", source)
        self.assertEqual(source.count('_finalize_discord_connection('), 3)

    def test_manual_discord_link_uses_the_same_merge_service(self):
        source = inspect.getsource(discord_link_callback)

        self.assertIn(
            "_finalize_discord_connection(web_user_id, discord_id, 'discord_link')",
            source,
        )
