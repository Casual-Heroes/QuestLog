from pathlib import Path

from django.conf import settings
from django.template.loader import get_template
from django.test import SimpleTestCase


class DashboardTemplateIntegrityTests(SimpleTestCase):
    def test_dashboard_templates_compile(self):
        templates = (
            "questlog/settings.html",
            "questlog/xp.html",
            "questlog/live_alerts.html",
            "questlog/templates.html",
            "questlog/rss_feeds.html",
            "questlog/discovery_network.html",
        )

        for template_name in templates:
            with self.subTest(template=template_name):
                get_template(template_name)

    def test_network_sidebar_uses_canonical_route(self):
        sidebar = (
            Path(settings.BASE_DIR)
            / "app"
            / "warden"
            / "templates"
            / "questlog"
            / "partials"
            / "guild_sidebar.html"
        ).read_text(encoding="utf-8")

        self.assertNotIn("casual-heroes.comnetwork", sidebar)
        self.assertIn("{% url 'questlog_web_network' %}", sidebar)
