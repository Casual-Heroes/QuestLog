from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from django.test import Client, SimpleTestCase
from django.urls import reverse

from app.utils.igdb import (
    IGDBGame,
    escape_igdb_string,
    normalize_igdb_search_query,
)


class IGDBSearchSafetyTests(SimpleTestCase):
    def test_steam_id_comes_from_the_provider_hostname(self):
        game = IGDBGame({'external_games': [
            {'url': 'https://other.example/steampowered.com', 'uid': '1'},
            {'url': 'https://not-steampowered.com/app/2', 'uid': '2'},
            {'url': 'https://store.steampowered.com/app/123', 'uid': '123'},
        ]})
        self.assertEqual(game.steam_id, 123)

    def test_game_prefers_landscape_screenshot_for_banner(self):
        game = IGDBGame({
            'id': 417650,
            'name': 'World of Warcraft: Forever',
            'cover': {'image_id': 'cover-id'},
            'screenshots': [{'image_id': 'landscape-id'}],
            'artworks': [{'image_id': 'artwork-id'}],
        })

        self.assertEqual(
            game.banner_url,
            'https://images.igdb.com/igdb/image/upload/'
            't_screenshot_big/landscape-id.jpg',
        )

    def test_query_is_single_line_bounded_and_whitespace_normalized(self):
        value = "  WoW:\n\tForever  " + ("x" * 150)
        normalized = normalize_igdb_search_query(value)

        self.assertEqual(len(normalized), 100)
        self.assertTrue(normalized.startswith("WoW: Forever"))
        self.assertNotIn("\n", normalized)
        self.assertNotIn("\t", normalized)

    def test_apicalypse_quotes_and_backslashes_are_escaped(self):
        escaped = escape_igdb_string('game"; limit 500; \\ title')

        self.assertIn('\\"', escaped)
        self.assertIn('\\\\', escaped)
        self.assertNotIn('game"; limit', escaped)

    def test_header_search_uses_wiki_endpoint_and_accessible_listbox(self):
        source = Path("app/questlog_web/templates/questlog_web/base_web.html").read_text()

        # The header now searches the QuestLog wikis; IGDB game discovery
        # lives on the Games page (see the next test) and keeps its endpoint.
        self.assertIn('/api/wiki/search/?', source)
        self.assertNotIn('/api/igdb/search/?q=', source)
        self.assertIn('id="ql-global-wiki-results" role="listbox"', source)
        self.assertIn('aria-autocomplete="list"', source)
        self.assertNotIn('onclick=', source[source.index('ql-global-wiki-results'):])

    def test_games_discovery_merges_external_igdb_results(self):
        source = Path("app/questlog_web/templates/questlog_web/games.html").read_text()

        self.assertIn('loadIgdbSearchResults(initialState.q)', source)
        self.assertIn('is_igdb_result: true', source)
        self.assertIn('Current IGDB result', source)

    @patch.dict('os.environ', {'IGDB_CLIENT_ID': 'configured', 'IGDB_CLIENT_SECRET': 'configured'})
    @patch('app.utils.igdb.search_games', new_callable=AsyncMock)
    def test_public_endpoint_normalizes_and_bounds_query(self, mocked_search):
        mocked_search.return_value = [SimpleNamespace(
            id=417650,
            name='World of Warcraft: Forever',
            slug='world-of-warcraft-forever',
            cover_url=(
                'https://images.igdb.com/igdb/image/upload/'
                't_cover_big/cover-id.jpg'
            ),
            banner_url=(
                'https://images.igdb.com/igdb/image/upload/'
                't_screenshot_big/banner-id.jpg'
            ),
            platforms=['PC'],
            release_year=2026,
            steam_id=1234,
            game_modes=['Multiplayer'],
        )]
        raw_query = '  WoW:\n\tForever  ' + ('x' * 150)

        response = Client().get(
            reverse('questlog_web_api_igdb_search'),
            {'q': raw_query, 'limit': '99'},
            secure=True,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()['games'][0]['id'], 417650)
        self.assertEqual(
            response.json()['games'][0]['banner_url'],
            '/api/game-artwork/igdb/t_screenshot_big/banner-id.jpg',
        )
        called_query = mocked_search.await_args.args[0]
        self.assertEqual(len(called_query), 100)
        self.assertTrue(called_query.startswith('WoW: Forever'))
        self.assertEqual(mocked_search.await_args.kwargs['limit'], 10)
