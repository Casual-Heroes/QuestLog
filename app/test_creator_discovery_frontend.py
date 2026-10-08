from pathlib import Path

from django.test import SimpleTestCase


CREATORS_TEMPLATE = (
    Path(__file__).resolve().parent
    / "questlog_web"
    / "templates"
    / "questlog_web"
    / "creators.html"
)
DISCOVERY_VIEW = (
    Path(__file__).resolve().parent / "questlog_web" / "views_discovery.py"
)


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
        self.assertIn("creator.display_name || creator.username", self.source)

    def test_creator_template_has_no_inline_style_or_event_attributes(self):
        self.assertNotRegex(self.source, r"\sstyle\s*=")
        self.assertNotRegex(self.source, r"\son[a-z]+\s*=")

    def test_hotlink_blocked_fluxer_banners_are_not_sent_to_browsers(self):
        view_source = DISCOVERY_VIEW.read_text(encoding="utf-8")
        self.assertIn("def _resolve_banner(banner_url):", view_source)
        self.assertIn("host == 'fluxerusercontent.com'", view_source)
        self.assertIn("'banner_url': _resolve_banner(c.banner_url)", view_source)
