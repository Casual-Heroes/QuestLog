from pathlib import Path

from django.test import SimpleTestCase


APP_ROOT = Path(__file__).resolve().parents[2]

CREATORS_TEMPLATE = (
    APP_ROOT
    / "communities_social"
    / "templates"
    / "questlog_web"
    / "creators.html"
)
PUBLIC_PROFILE_TEMPLATE = (
    APP_ROOT
    / "communities_social"
    / "templates"
    / "questlog_web"
    / "public_profile.html"
)
DISCOVERY_VIEW = APP_ROOT / "discovery_library" / "views_discovery.py"


class CreatorDiscoveryFrontendTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.source = CREATORS_TEMPLATE.read_text(encoding="utf-8")

    def test_creator_avatar_renderer_is_defined_before_it_is_used(self):
        definition = self.source.index("function avatarHtml(")
        first_call = self.source.index("${avatarHtml(")
        self.assertLess(definition, first_call)

    def test_remote_creator_images_have_safe_error_fallbacks(self):
        self.assertIn("data-fallback-on-error", self.source)
        self.assertIn("data-hide-on-error", self.source)
        self.assertIn("avatarHtml(creator.username, creator.avatar_url", self.source)

    def test_creator_cards_open_accessible_full_creator_pages(self):
        self.assertIn("function creatorProfileOverlay(username, displayName)", self.source)
        self.assertEqual(
            self.source.count("${creatorProfileOverlay(creator.username, creator.display_name)}"),
            2,
        )
        self.assertIn('class="ql-creator-overlay absolute inset-0 z-10 rounded-xl"', self.source)
        self.assertIn('aria-label="View ${escapeHtml(displayName)} creator profile"', self.source)
        self.assertIn('.ql-creator-overlay:focus-visible{outline:3px solid #c084fc', self.source)
        overlay = self.source.split("function creatorProfileOverlay", 1)[1].split("function activateLiveFilter", 1)[0]
        self.assertNotIn('focus:outline-none', overlay)
        self.assertIn('class="relative z-20 flex gap-2 mt-2"', self.source)
        self.assertIn('class="relative z-20 px-3 py-2.5', self.source)
        self.assertNotIn('role="link"', self.source)
        self.assertNotIn("function openCreatorPageWithKeyboard(event)", self.source)
        self.assertNotIn('id="creatorModal"', self.source)

    def test_member_profile_links_to_the_creator_page(self):
        profile_source = PUBLIC_PROFILE_TEMPLATE.read_text(encoding="utf-8")
        self.assertIn(
            "{% url 'questlog_web_creator_profile' profile_user.username %}",
            profile_source,
        )

    def test_creator_template_has_no_inline_style_or_event_attributes(self):
        self.assertNotRegex(self.source, r"\sstyle\s*=")
        self.assertNotRegex(self.source, r"\son[a-z]+\s*=")

    def test_hotlink_blocked_fluxer_banners_are_not_sent_to_browsers(self):
        view_source = DISCOVERY_VIEW.read_text(encoding="utf-8")
        self.assertIn("def _resolve_banner(banner_url):", view_source)
        self.assertIn("host == 'fluxerusercontent.com'", view_source)
        self.assertIn("'banner_url': _resolve_banner(c.banner_url)", view_source)

    def test_creator_avatar_prefers_local_media_with_provider_fallbacks(self):
        view_source = DISCOVERY_VIEW.read_text(encoding="utf-8")
        local_priority = view_source.index(
            "for candidate in (creator_avatar, user_avatar):"
        )
        remote_fallbacks = view_source.index(
            "for candidate in (creator_avatar, twitch_avatar, youtube_avatar):"
        )

        self.assertLess(local_priority, remote_fallbacks)
        self.assertIn("c.twitch_avatar_url", view_source)
        self.assertIn("c.youtube_avatar_url", view_source)
