import inspect
from pathlib import Path

from django.test import SimpleTestCase

from app.questlog_web.views_pages import api_sl_builds_browse


class SoulsLikeBuildBrowseFilterTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.view_source = inspect.getsource(api_sl_builds_browse)
        cls.template = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'soulslike_builds_browse.html'
        ).read_text(encoding='utf-8')
        cls.filter_template = (
            Path(__file__).resolve().parent
            / 'questlog_web/templates/questlog_web/partials/'
            / 'sl_community_game_filters.html'
        ).read_text(encoding='utf-8')

    def test_all_games_is_the_api_default(self):
        self.assertIn("request.GET.get('game', 'all')", self.view_source)
        self.assertIn("supported_games = {", self.view_source)
        self.assertIn("if game not in {'all', *supported_games}", self.view_source)
        self.assertIn("('elden_ring', 'sl_er_builds')", self.view_source)

    def test_all_games_is_the_page_default(self):
        self.assertIn('data-game="all">All games</button>', self.filter_template)
        self.assertIn("currentGame='{{ selected_game|escapejs }}'", self.template)

    def test_build_links_use_the_builds_actual_game(self):
        self.assertIn('href="${esc(build.detail_url)}"', self.template)

    def test_game_filters_use_plain_text_labels(self):
        self.assertIn('data-game="{{ game.key }}"', self.filter_template)
        self.assertIn('{{ game.short_name }}', self.filter_template)
