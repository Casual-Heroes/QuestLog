from pathlib import Path

from django.test import SimpleTestCase


class GameDiscoveryRegressionTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        app_root = Path(__file__).resolve().parent / 'questlog_web'
        cls.library_views = (
            app_root / 'views_game_library.py'
        ).read_text(encoding='utf-8')
        cls.discovery_views = (
            app_root / 'views_discovery.py'
        ).read_text(encoding='utf-8')
        cls.games_template = (
            app_root / 'templates' / 'questlog_web' / 'games.html'
        ).read_text(encoding='utf-8')

    def test_play_together_api_has_user_context(self):
        marker = (
            '@add_web_user_context\n'
            '@require_http_methods(["GET"])\n'
            'def api_play_together(request):'
        )
        self.assertIn(marker, self.library_views)

    def test_platform_rows_are_deduplicated_as_one_community(self):
        self.assertIn(
            "f'group:{community.community_group_id}'",
            self.discovery_views,
        )
        self.assertIn(
            "else f'name:{normalized_name(community.name)}'",
            self.discovery_views,
        )
        self.assertIn(
            'bool(community.is_primary) and not bool(existing.is_primary)',
            self.discovery_views,
        )

    def test_member_popup_does_not_parse_html_as_json(self):
        self.assertIn(
            "if (!responseType.includes('application/json'))",
            self.games_template,
        )
        self.assertIn(
            'Could not load members. Please try again.',
            self.games_template,
        )
