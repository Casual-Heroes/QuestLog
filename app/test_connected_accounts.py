from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase

from app.questlog_web.connected_accounts import (
    PROVIDER_DEFINITIONS,
    build_connected_account_groups,
    connected_account_summary,
)


ROOT = Path(__file__).resolve().parents[1]


class ConnectedAccountRegistryTests(TestCase):
    def setUp(self):
        self.web_user = SimpleNamespace(
            steam_id="7656119",
            steam_username="Riven",
            discord_id="123",
            discord_username="RivenDiscord",
            fluxer_id=None,
            fluxer_username=None,
            twitch_username="old_twitch_name",
            youtube_channel_id=None,
            youtube_channel_name=None,
        )
        self.creator = SimpleNamespace(
            twitch_user_id="tw-1",
            twitch_display_name="RivenLive",
            twitch_follower_count=42,
            twitch_last_synced=1786579200,
            youtube_channel_id="yt-1",
            youtube_channel_name="Riven Video",
            youtube_subscriber_count=81,
            youtube_last_synced=1786579200,
            kick_user_id=None,
            kick_display_name=None,
            kick_slug=None,
            kick_follower_count=0,
            kick_last_synced=None,
        )

    def test_inventory_has_one_definition_per_supported_provider(self):
        keys = [provider["key"] for provider in PROVIDER_DEFINITIONS]
        self.assertEqual(
            keys,
            ["steam", "discord", "fluxer", "twitch", "youtube", "kick"],
        )
        self.assertEqual(len(keys), len(set(keys)))

    def test_cards_are_grouped_by_product_role(self):
        groups = build_connected_account_groups(self.web_user, self.creator)
        self.assertEqual(
            [group["label"] for group in groups],
            ["Gaming account", "Community identity", "Creator channel"],
        )
        self.assertEqual(sum(len(group["accounts"]) for group in groups), 6)

    def test_creator_connections_come_from_oauth_creator_profile(self):
        groups = build_connected_account_groups(self.web_user, self.creator)
        cards = {card["key"]: card for group in groups for card in group["accounts"]}
        self.assertTrue(cards["twitch"]["connected"])
        self.assertTrue(cards["youtube"]["connected"])
        self.assertFalse(cards["kick"]["connected"])
        self.assertEqual(cards["twitch"]["account_label"], "RivenLive")
        self.assertEqual(cards["twitch"]["detail_label"], "42 followers")
        self.assertTrue(cards["twitch"]["last_synced_label"])

    def test_legacy_creator_username_is_not_presented_as_valid_oauth(self):
        groups = build_connected_account_groups(self.web_user, None)
        cards = {card["key"]: card for group in groups for card in group["accounts"]}
        self.assertFalse(cards["twitch"]["connected"])
        self.assertIn("Saved profile", cards["twitch"]["legacy_note"])

    def test_template_data_never_contains_credentials(self):
        self.web_user.discord_access_token_enc = "DO_NOT_EXPOSE"
        self.creator.youtube_refresh_token = "DO_NOT_EXPOSE_EITHER"
        groups = build_connected_account_groups(self.web_user, self.creator)
        serialized = repr(groups)
        self.assertNotIn("DO_NOT_EXPOSE", serialized)
        self.assertNotIn("access_token", serialized)
        self.assertNotIn("refresh_token", serialized)

    def test_summary_contains_only_valid_connected_accounts(self):
        groups = build_connected_account_groups(self.web_user, self.creator)
        self.assertEqual(
            [card["key"] for card in connected_account_summary(groups)],
            ["steam", "discord", "twitch", "youtube"],
        )


class ConnectedAccountSourceContractTests(TestCase):
    def test_profile_uses_registry_and_separates_saved_links(self):
        source = (ROOT / "app/communities_social/templates/questlog_web/profile.html").read_text()
        self.assertIn("connected_account_groups", source)
        self.assertIn("Community links", source)
        self.assertIn("They do not sign in, sync data, or connect an account", source)

    def test_card_has_permissions_storage_and_mobile_layout(self):
        card = (ROOT / "app/communities_social/templates/questlog_web/partials/connected_account_card.html").read_text()
        styles = (ROOT / "app/communities_social/templates/questlog_web/partials/connected_account_styles.html").read_text()
        self.assertIn("This connection enables", card)
        self.assertIn("QuestLog stores", card)
        self.assertIn("@media(max-width:640px)", styles)

    def test_disconnect_cleanup_removes_stored_discord_credentials(self):
        source = (ROOT / "app/questlog_web/views_auth.py").read_text()
        start = source.index("def discord_unlink")
        end = source.index("# --- Fluxer OAuth", start)
        block = source[start:end]
        self.assertIn("discord_access_token_enc = None", block)
        self.assertIn("discord_refresh_token_enc = None", block)
        self.assertIn("discord_token_expires_at = None", block)

    def test_fluxer_sso_entry_points_use_the_brand_and_keep_existing_gates(self):
        templates = ROOT / "app/questlog_web/templates/questlog_web"
        login = (templates / "login.html").read_text()
        register = (templates / "register.html").read_text()
        for source, gate in (
            (login, "{% if fluxer_sso_available %}"),
            (register, "{% if fluxer_sso_available and not registrations_disabled and not early_access_mode %}"),
        ):
            with self.subTest(gate=gate):
                sso_link = source.split(gate, 1)[1].split("</a>", 1)[0]
                self.assertIn("questlog_web_fluxer_sso", sso_link)
                self.assertIn("img/siteassets/fluxer-favicon.png", sso_link)

    def test_sso_email_merge_requires_provider_verification_and_canonical_lookup(self):
        source = (ROOT / "app/questlog_web/views_auth.py").read_text()
        self.assertNotIn("filter_by(email=discord_email)", source)
        self.assertNotIn("filter_by(email=fluxer_email)", source)
        self.assertIn("discord_data.get('verified') is True", source)
        self.assertIn("_find_web_user_by_verified_email", source)
        self.assertIn("DjangoUser.objects.filter(email__iexact=", source)
