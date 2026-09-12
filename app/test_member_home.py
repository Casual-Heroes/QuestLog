import json
import re
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from django.http import HttpResponse
from django.template.loader import render_to_string

from app.questlog_web.views_pages import (
    api_member_home_interaction,
    member_people_suggestions,
    _questlog_destination_card,
    _questlog_game_destination,
    _steam_library_cover,
)
from app.questlog_web.game_artwork import normalize_game_artwork_url
from app.questlog_web.views_game_library import (
    _cover_fallback_cache,
    _cover_search_names,
    api_cover_fallback,
)


class MemberHomeDestinationTests(SimpleTestCase):
    def test_supported_games_route_to_the_right_home_destination(self):
        cases = {
            'Elden Ring Reforged': 'soulslike',
            'No Rest for the Wicked': 'soulslike',
            'Final Fantasy XIV': 'ffxiv',
            'Palworld': 'survival',
            'Helldivers 2': 'generic',
        }
        for game_name, expected in cases.items():
            with self.subTest(game_name=game_name):
                self.assertEqual(
                    _questlog_game_destination(game_name),
                    expected,
                )

    def test_personalized_cards_keep_the_member_game_name(self):
        card = _questlog_destination_card({
            'name': 'Enshrouded',
            'destination': 'survival',
            'igdb_id': 12073,
            'steam_app_id': 1203620,
            'cover_url': 'https://images.igdb.com/example.jpg',
        })
        self.assertEqual(card['title'], 'Enshrouded')
        self.assertEqual(card['destination'], 'survival')
        self.assertEqual(card['href'], '/survival/')
        self.assertEqual(card['igdb_id'], 12073)
        self.assertEqual(card['steam_app_id'], 1203620)
        self.assertEqual(card['cover_url'], 'https://images.igdb.com/example.jpg')

    def test_generic_card_prioritizes_finding_people(self):
        card = _questlog_destination_card({
            'name': 'Helldivers 2',
            'destination': 'generic',
        })
        self.assertEqual(card['action'], 'Find people to play with')
        self.assertEqual(card['href'], '/lfg/')

    def test_steam_artwork_fallback_uses_the_vertical_library_cover(self):
        self.assertEqual(
            _steam_library_cover(1245620),
            'https://shared.steamstatic.com/store_item_assets/steam/apps/'
            '1245620/library_600x900.jpg',
        )
        self.assertEqual(_steam_library_cover(None), '')

    def test_artwork_normalization_keeps_igdb_and_repairs_steam_gaps(self):
        igdb_url = (
            'http://images.igdb.com/igdb/image/upload/'
            't_cover_big/co1r7f.jpg'
        )
        self.assertEqual(
            normalize_game_artwork_url(igdb_url),
            igdb_url.replace('http://', 'https://'),
        )
        self.assertEqual(
            normalize_game_artwork_url('', 1245620),
            'https://shared.steamstatic.com/store_item_assets/steam/apps/'
            '1245620/library_600x900.jpg',
        )
        self.assertEqual(
            normalize_game_artwork_url('https://untrusted.example/game.jpg'),
            '',
        )
        self.assertEqual(
            normalize_game_artwork_url('/static/img/games/example.png'),
            '/static/img/games/example.png',
        )

    def test_profile_library_fallback_starts_hidden(self):
        template = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'public_profile.html'
        ).read_text(encoding='utf-8')
        self.assertIn(
            'class="no-cover-ph hidden w-full h-full',
            template,
        )

    def test_test_realm_names_retry_with_the_canonical_game_name(self):
        self.assertEqual(
            _cover_search_names(
                'Pantheon: Rise of the Fallen (Public Test Realm)'
            ),
            [
                'Pantheon: Rise of the Fallen (Public Test Realm)',
                'Pantheon: Rise of the Fallen',
            ],
        )

    def test_cached_cover_miss_redirects_to_a_clean_placeholder(self):
        view = api_cover_fallback
        while hasattr(view, '__wrapped__'):
            view = view.__wrapped__
        name = 'Missing Steam Test Title'
        cache_key = f'{name.casefold()}:123'
        _cover_fallback_cache[cache_key] = None
        try:
            response = view(RequestFactory().get(
                '/api/library/cover-fallback/',
                {'name': name, 'sid': '123'},
            ))
        finally:
            _cover_fallback_cache.pop(cache_key, None)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response['Location'],
            '/static/questlog_web/img/game-cover-placeholder.svg',
        )


class MemberHomeInteractionTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.view = api_member_home_interaction
        while hasattr(self.view, '__wrapped__'):
            self.view = self.view.__wrapped__

    def test_allowlisted_home_action_is_recorded_without_ip_data(self):
        request = self.factory.post(
            '/api/discover/interaction/',
            data=json.dumps({
                'event': 'destination_action',
                'context': 'soulslike',
            }),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(id=42)

        with patch('app.pageview_middleware.record_product_interaction') as record:
            response = self.view(request)

        self.assertEqual(response.status_code, 200)
        record.assert_called_once_with(
            'destination_action',
            user_id=42,
            context='soulslike',
        )

    def test_unknown_home_action_is_rejected(self):
        request = self.factory.post(
            '/api/discover/interaction/',
            data=json.dumps({
                'event': 'arbitrary_event',
                'context': 'generic',
            }),
            content_type='application/json',
        )
        request.web_user = SimpleNamespace(id=42)

        response = self.view(request)

        self.assertEqual(response.status_code, 400)


class MemberPeopleSuggestionTests(SimpleTestCase):
    def test_refresh_partial_is_not_cached(self):
        view = member_people_suggestions
        while hasattr(view, '__wrapped__'):
            view = view.__wrapped__
        request = RequestFactory().get(
            '/discover/people-suggestions/?fragment=1'
        )
        request.web_user = SimpleNamespace(id=42)
        state = {
            'featured_gamers': [],
            'newcomers': [],
            'self_preview': None,
        }

        with patch(
            'app.questlog_web.views_pages._build_member_people_state',
            return_value=state,
        ), patch(
            'app.questlog_web.views_pages.render',
            return_value=HttpResponse(
                '<div id="member-people-suggestions"></div>'
            ),
        ) as render:
            response = view(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'no-store')
        self.assertIn(
            'id="member-people-suggestions"',
            response.content.decode('utf-8'),
        )
        render.assert_called_once_with(
            request,
            'questlog_web/partials/member_people_suggestions.html',
            {'member_people': state},
        )

    def test_direct_navigation_redirects_to_full_find_players_page(self):
        view = member_people_suggestions
        while hasattr(view, '__wrapped__'):
            view = view.__wrapped__
        request = RequestFactory().get('/discover/people-suggestions/')
        request.web_user = SimpleNamespace(id=42)

        response = view(request)

        self.assertEqual(response.status_code, 302)
        self.assertEqual(response['Location'], '/gamers/')


class GuestHomeTests(SimpleTestCase):
    def assert_csp_safe_home_markup(self, html):
        inline_scripts = re.findall(r'<script(?![^>]*\bsrc=)[^>]*>', html)
        self.assertTrue(inline_scripts)
        self.assertTrue(all(' nonce=' in tag for tag in inline_scripts))
        self.assertNotRegex(html, r'\son(?:click|input|keydown|change|error)=')
        self.assertNotIn(' style=', html)

    def test_logged_out_discover_uses_the_game_first_guest_home(self):
        html = render_to_string('questlog_web/discover.html', {
            'web_user': None,
            'active_page': 'discover',
            'lfg_groups': [],
            'live_streamers': [],
            'recently_streamed': [],
            'featured_communities': [],
            'server_indie_spotlight': None,
        })

        self.assertIn('Your games. Your builds.', html)
        self.assertIn('What are you playing?', html)
        self.assertIn(
            'Pick what you are playing and we will show you where to go.',
            html,
        )
        self.assertIn('data-steam-id="1245620"', html)
        self.assertIn('data-guest-game="Palworld"', html)
        self.assertIn('data-steam-id="1623730"', html)
        self.assertIn('function coverForGame(game)', html)
        self.assertNotIn('No Algorithm', html)
        self.assert_csp_safe_home_markup(html)

    def test_logged_in_discover_uses_nonce_safe_interactions(self):
        html = render_to_string('questlog_web/discover.html', {
            'web_user': SimpleNamespace(
                id=1,
                username='tester',
                display_name='Tester',
                avatar_url='',
                is_admin=False,
                is_mod=False,
                is_live=False,
            ),
            'active_page': 'discover',
            'member_home': {
                'home_mode': 'default',
                'profile_ready': True,
                'recent_games': [],
                'personalized_destinations': [],
            },
            'member_signals': [],
            'member_lfg_groups': [],
            'member_people': {},
            'live_streamers': [],
            'recently_streamed': [],
            'server_indie_spotlight': None,
        })

        self.assertIn('QuestLog starts with your game.', html)
        self.assertIn('data-questlog-game-name="Elden Ring"', html)
        self.assertIn('data-questlog-steam-id="1245620"', html)
        self.assertIn('questlog_member_home_game_v2', html)
        self.assertIn('function coverForGame(game)', html)
        self.assertIn(
            'data-error-show-selector="#questlog-selected-cover-fallback"',
            html,
        )
        self.assertIn("cover.dataset.steamAppId = game.steam_id || '';", html)
        self.assertIn('delete cover.dataset.artworkFallbackExhausted;', html)
        self.assertIn('remembered.game.cover_url || serverDefaultGame.cover_url', html)
        self.assertNotIn("selectedCover.addEventListener('error'", html)
        self.assertIn('data-questlog-game-cover=', html)
        self.assert_csp_safe_home_markup(html)


class MarketingLandingTests(SimpleTestCase):
    def test_landing_combines_brand_product_and_community_promises(self):
        html = render_to_string('questlog_web/landing.html', {
            'web_user': None,
            'active_page': 'home',
            'landing_gamers': [],
            'landing_stats': {
                'gamers': 0,
                'groups': 0,
                'communities': 0,
            },
            'lfg_groups': [],
            'live_streamers': [],
            'recently_streamed': [],
            'featured_communities': [],
            'server_indie_spotlight': None,
        })

        self.assertIn('Your games. Your builds.', html)
        self.assertIn('Your people. One QuestLog.', html)
        self.assertIn('What are you playing?', html)
        self.assertIn('Meet gamers, not an algorithm.', html)
        self.assertIn('Bring your QuestLog to your stream.', html)
        self.assertNotIn('We live on Discord', html)
        self.assertNotIn('Aging, But Still Looting.', html)
        self.assertIn('Indie Heroes', html)
        self.assertNotIn('Early Access', html)
        self.assertNotIn('Explore the Network', html)
        self.assertNotIn('We live on Fluxer', html)
