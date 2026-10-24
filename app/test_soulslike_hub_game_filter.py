import json
from unittest.mock import patch

from django.template.loader import get_template
from django.test import RequestFactory, SimpleTestCase
from django.utils.html import escape

from app.questlog_web.soulslike_games import get_soulslike_community_games
from app.questlog_web.views_pages import api_sl_hub_stats


class SoulslikeHubGameFilterTests(SimpleTestCase):

    def setUp(self):
        self.factory = RequestFactory()

    def test_hub_filter_lists_every_supported_game(self):
        request = self.factory.get('/soulslike/')
        request.csp_nonce = 'test-nonce'
        games = get_soulslike_community_games()
        content = get_template(
            'questlog_web/partials/soulslike_community_stats.html'
        ).render({
            'request': request,
            'show_stats_filter': True,
            'stats_scope': 'all',
            'community_games': games,
            'stats': {
                'total_runs': 0, 'active_runs': 0, 'total_deaths': 0,
                'bosses_killed': 0, 'items_collected': 0,
                'total_builds': 0, 'leaderboard': 0,
            },
        })

        self.assertIn('All supported games', content)
        for game in games:
            with self.subTest(game=game['key']):
                self.assertIn(f'value="{game["key"]}"', content)
                self.assertIn(escape(game['name']), content)

    @patch('app.questlog_web.views_pages._load_soulslike_stats')
    def test_stats_api_accepts_every_supported_game(self, load_stats):
        load_stats.return_value = {'total_runs': 0}
        for game in get_soulslike_community_games():
            with self.subTest(game=game['key']):
                request = self.factory.get(
                    '/api/soulslike/hub-stats/', {'game': game['key']}
                )
                request.session = {}
                response = api_sl_hub_stats(request)
                self.assertEqual(response.status_code, 200)
                self.assertEqual(json.loads(response.content), {'total_runs': 0})
                load_stats.assert_called_with(game['key'])

    def test_registry_covers_every_hub_game_profile(self):
        community_keys = {
            game['key'] for game in get_soulslike_community_games()
        }
        self.assertEqual(community_keys, {
            'elden_ring', 'err', 'nrftw', 'mortal_shell_2',
            'remnant_2', 'crimson_desert', 'dragons_dogma_2',
        })
