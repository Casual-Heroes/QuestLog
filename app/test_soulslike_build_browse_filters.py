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

    def test_all_games_is_the_api_default(self):
        self.assertIn("request.GET.get('game', 'all')", self.view_source)
        for game in ('elden_ring', 'err', 'nrftw', 'mortal_shell_2', 'remnant_2'):
            self.assertIn(game, self.view_source)
        self.assertIn('evidence_filter', self.view_source)

    def test_all_games_is_the_page_default(self):
        self.assertIn('sl_community_game_filters.html', self.template)
        self.assertIn("currentGame='{{ selected_game|escapejs }}'", self.template)

    def test_build_links_use_the_builds_actual_game(self):
        self.assertIn('build.detail_url', self.template)

    def test_builds_expose_play_evidence_instead_of_meta_claims(self):
        for label in (
            'Theorycrafted', 'Currently Testing', 'Boss Cleared',
            'Completed Journey',
        ):
            self.assertIn(label, self.template)
