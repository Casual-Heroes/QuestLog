from pathlib import Path

from django.test import SimpleTestCase


APP_ROOT = Path(__file__).resolve().parent
QUESTLOG_ROOT = APP_ROOT / 'questlog_web'


class ContextualGameActivityTests(SimpleTestCase):
    def test_shared_activity_component_is_used_by_hubs_and_game_pages(self):
        expected_templates = (
            APP_ROOT / 'questlog_web/templates/questlog_web/soulslike_hub.html',
            APP_ROOT / 'survival_hub/templates/questlog_web/survival_hub.html',
            APP_ROOT / 'questlog_web/templates/questlog_web/soulslike_database.html',
            APP_ROOT / 'questlog_web/templates/questlog_web/soulslike_game_home.html',
            APP_ROOT / 'game_servers/templates/questlog_web/survival_palworld.html',
        )
        for template_path in expected_templates:
            source = template_path.read_text(encoding='utf-8')
            self.assertIn('partials/contextual_activity.html', source)

    def test_contextual_posts_use_the_existing_global_composer(self):
        source = (QUESTLOG_ROOT / 'static/questlog_web/global_create.js').read_text(
            encoding='utf-8'
        )
        self.assertIn('window.openQuestlogPostForGame', source)
        self.assertIn("window.openQuestlogCreate('post', options)", source)

        activity_source = (
            QUESTLOG_ROOT / 'static/questlog_web/contextual_activity.js'
        ).read_text(encoding='utf-8')
        self.assertIn('window.openQuestlogPostForGame', activity_source)
        self.assertIn("params.append('game', game)", activity_source)

    def test_api_supports_registry_games_without_an_igdb_row_and_multi_game_feeds(self):
        source = (APP_ROOT / 'communities_social/views_social.py').read_text(encoding='utf-8')
        self.assertIn('elif game_tag_name_input:', source)
        self.assertIn("request.GET.getlist('game')", source)
        self.assertIn('func.lower(WebPost.game_tag_name).in_', source)

    def test_tool_surfaces_offer_contextual_posting(self):
        expected = {
            APP_ROOT / 'questlog_web/templates/questlog_web/soulslike_builder.html': 'data-context-post-game',
            APP_ROOT / 'remnant_2/templates/questlog_web/r2_builder.html': 'data-context-post-game="Remnant 2"',
            APP_ROOT / 'crimson_desert/templates/questlog_web/crimson_desert_builder.html': 'data-context-post-game="Crimson Desert"',
            APP_ROOT / 'questlog_web/templates/questlog_web/sl_run_detail.html': 'Post journey update',
        }
        for template_path, marker in expected.items():
            source = template_path.read_text(encoding='utf-8')
            self.assertIn(marker, source)

    def test_survival_hub_keeps_remote_status_out_of_initial_render(self):
        source = (APP_ROOT / 'survival_hub/hub_views.py').read_text(encoding='utf-8')
        function = source.split('def survival_hub(request):', 1)[1].split(
            'def _palworld_display_name', 1
        )[0]
        self.assertIn('get_cached_instance_data', function)
        self.assertNotIn('fetch_instance_data', function)
        self.assertNotIn('run_until_complete', function)

    def test_survival_hub_prioritizes_responsive_hero_and_defers_thumbnails(self):
        source = (
            APP_ROOT / 'survival_hub/templates/questlog_web/survival_hub.html'
        ).read_text(encoding='utf-8')
        self.assertIn('survival-hub-1280.webp', source)
        self.assertIn('survival-hub-1920.webp', source)
        self.assertIn('fetchpriority="high"', source)
        self.assertIn('loading="lazy" decoding="async"', source)
        self.assertIn('data-survival-server', source)
        self.assertIn('api_gameservers_status', source)
