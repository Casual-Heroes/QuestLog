import json
import re
from html import unescape
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit
from unittest.mock import patch

from django.test import RequestFactory, SimpleTestCase
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.urls import resolve

from app.questlog_web import views_pages
from app.questlog_web.views_pages import (
    api_member_home_interaction,
    member_people_suggestions,
    _questlog_destination_card,
    _questlog_game_destination,
    _recent_member_game_cards,
    _rotating_member_candidates,
    _member_home_time_label,
    _linked_build_url_with_journey,
    _render_member_home,
    _build_all_player_update_candidates,
    _select_diverse_member_posts,
    _rotate_player_updates,
    _steam_library_cover,
    getting_started,
    my_questlog,
)
from app.questlog_web.game_artwork import normalize_game_artwork_url
from app.questlog_web.landing_context import (
    build_landing_game_capabilities,
    build_landing_game_capabilities_json,
    build_landing_planned_games,
    build_landing_journey_showcases,
    build_member_continue_game,
    build_public_journey_showcase,
)
from app.questlog_web.views_game_library import (
    _cover_fallback_cache,
    _cover_search_names,
    api_cover_fallback,
)


class MemberHomeDestinationTests(SimpleTestCase):
    def test_linked_build_url_keeps_loader_and_adds_journey(self):
        self.assertEqual(
            _linked_build_url_with_journey(
                '/soulslike/builder/?load=build-share-token&game=err',
                'journey token',
            ),
            '/soulslike/builder/?load=build-share-token&game=err'
            '&journey=journey+token',
        )

    def test_linked_build_url_keeps_fragment_last(self):
        self.assertEqual(
            _linked_build_url_with_journey(
                '/soulslike/builder/?view=build-token#build-community',
                'journey-token',
            ),
            '/soulslike/builder/?view=build-token&journey=journey-token'
            '#build-community',
        )

    def test_returning_dashboard_sections_have_honest_labels(self):
        template = (
            Path(__file__).resolve().parent
            / 'questlog_web'
            / 'templates'
            / 'questlog_web'
            / 'partials'
            / 'member_home.html'
        ).read_text(encoding='utf-8')

        self.assertIn('Most Recent Completion', template)
        self.assertIn('Player updates', template)
        self.assertIn(
            'A fresh mix of player posts every time you refresh.',
            template,
        )
        self.assertIn('Latest community updates', template)
        self.assertEqual(template.count('data-rich-markdown'), 2)
        self.assertNotIn('truncatechars:125', template)
        self.assertIn('Read community post', template)
        self.assertIn('You are attending', template)
        self.assertIn('You may be interested', template)
        self.assertIn('They are suggestions, not confirmed plans.', template)

    @patch('app.questlog_web.views_pages.time.localtime')
    @patch('app.questlog_web.views_pages.time.strftime')
    def test_member_home_time_label_is_compact(self, strftime, localtime):
        localtime.return_value = object()
        strftime.return_value = 'Oct 03, 2026 at 07:05 PM'

        self.assertEqual(
            _member_home_time_label(123),
            'Oct 3, 2026 at 7:05 PM',
        )
        self.assertEqual(_member_home_time_label(None), '')

    def test_recent_player_updates_do_not_let_own_posts_fill_the_panel(self):
        def row(post_id, author_id):
            return (
                SimpleNamespace(id=post_id, author_id=author_id),
                SimpleNamespace(id=author_id),
            )

        relevant = [
            row(10, 1), row(9, 1), row(8, 1), row(7, 1), row(6, 2),
        ]
        discovery = [row(5, 3), row(4, 2), row(3, 4)]

        selected = _select_diverse_member_posts(
            relevant, discovery, user_id=1, limit=4,
        )

        self.assertEqual(
            [post.author_id for post, _author in selected],
            [2, 3, 4, 1],
        )
        self.assertEqual(
            [post.id for post, _author in selected],
            [6, 5, 3, 10],
        )

    def test_recent_player_updates_fall_back_to_own_posts_when_alone(self):
        own_rows = [
            (SimpleNamespace(id=3, author_id=1), SimpleNamespace(id=1)),
            (SimpleNamespace(id=2, author_id=1), SimpleNamespace(id=1)),
        ]

        selected = _select_diverse_member_posts(
            own_rows, [], user_id=1, limit=4,
        )

        self.assertEqual(
            [post.id for post, _author in selected],
            [3, 2],
        )

    def test_recent_player_updates_deduplicate_discovery_backfill(self):
        shared_post = SimpleNamespace(id=3, author_id=2)
        shared_author = SimpleNamespace(id=2)

        selected = _select_diverse_member_posts(
            [(shared_post, shared_author)],
            [(shared_post, shared_author)],
            user_id=1,
            limit=4,
        )

        self.assertEqual(len(selected), 1)

    def test_recent_player_updates_rotate_player_posts_only(self):
        feed = [{
            '_update_key': f'feed:{index}',
            '_author_id': index,
            'content': f'feed {index}',
        } for index in range(1, 7)]
        first = _rotate_player_updates(
            feed, user_id=1, limit=4, seed='same-request',
        )
        repeated = _rotate_player_updates(
            feed, user_id=1, limit=4, seed='same-request',
        )

        self.assertEqual(first, repeated)
        self.assertEqual(len(first), 4)
        self.assertTrue(all(
            item['content'].startswith('feed') for item in first
        ))
        self.assertEqual(
            len({item['content'] for item in first}),
            len(first),
        )
        self.assertTrue(all('_author_id' not in item for item in first))

    def test_recent_player_updates_change_between_request_seeds(self):
        feed = [{
            '_update_key': f'feed:{index}',
            '_author_id': index,
            'content': f'feed {index}',
        } for index in range(1, 15)]
        rotations = {
            tuple(item['content'] for item in _rotate_player_updates(
                feed, user_id=1, limit=4, seed=f'request-{request}',
            ))
            for request in range(10)
        }

        self.assertGreater(len(rotations), 1)

    @patch('app.questlog_web.views_pages.render')
    @patch('app.questlog_web.views_pages._rotate_player_updates')
    @patch('app.questlog_web.views_pages._build_all_player_update_candidates')
    @patch('app.questlog_web.views_pages._build_member_play_together_state')
    @patch('app.questlog_web.views_pages._build_member_home_state')
    @patch('app.questlog_web.views_pages.cache.get')
    def test_cached_candidates_are_reshuffled_for_every_page_render(
        self,
        cache_get,
        build_home,
        build_play_together,
        build_all_updates,
        rotate_updates,
        render,
    ):
        cached_state = {
            'recent_posts': [{'content': 'cached selection'}],
            'feed_candidates': [{
                '_update_key': 'feed:1',
                '_author_id': 2,
                'content': 'feed candidate',
            }],
        }
        cache_get.side_effect = lambda key: (
            {} if ':people:' in key else cached_state
        )
        build_home.return_value = {}
        build_play_together.return_value = {}
        build_all_updates.return_value = cached_state['feed_candidates']
        rotate_updates.side_effect = [
            [{'content': 'first request'}],
            [{'content': 'second request'}],
        ]
        render.side_effect = lambda _request, _template, context: context
        request = SimpleNamespace(web_user=SimpleNamespace(id=7))

        first_context = _render_member_home(request)
        second_context = _render_member_home(request)

        self.assertEqual(
            first_context['return_state']['recent_posts'],
            [{'content': 'first request'}],
        )
        self.assertEqual(
            second_context['return_state']['recent_posts'],
            [{'content': 'second request'}],
        )
        self.assertEqual(rotate_updates.call_count, 2)
        self.assertEqual(build_all_updates.call_count, 2)
        self.assertIn('feed_candidates', cached_state)

    @patch('django.core.cache.cache.get')
    def test_dashboard_games_use_steam_last_played_order(self, cache_get):
        cache_get.return_value = [
            {'app_id': 20, 'name': 'Old Favorite', 'last_played': 100},
            {'app_id': 10, 'name': 'Elden Ring', 'last_played': 900},
            {'app_id': 30, 'name': 'Never Played', 'last_played': 0},
        ]
        user = SimpleNamespace(
            steam_id='76561190000000000',
            current_game='Remnant II',
            current_game_appid=1282100,
        )

        games, source = _recent_member_game_cards(user)

        self.assertEqual(source, 'steam')
        self.assertEqual(
            [game['name'] for game in games],
            ['Elden Ring', 'Old Favorite'],
        )
        self.assertNotIn('Remnant II', [game['name'] for game in games])

    @patch('django.core.cache.cache.get', return_value=None)
    def test_dashboard_games_fall_back_only_to_current_game(self, _cache_get):
        user = SimpleNamespace(
            steam_id='76561190000000000',
            current_game='Elden Ring',
            current_game_appid=1245620,
        )

        games, source = _recent_member_game_cards(user)

        self.assertEqual(source, 'current_game')
        self.assertEqual([game['name'] for game in games], ['Elden Ring'])

    @patch('app.questlog_web.steam_auth.get_steam_owned_games')
    @patch('django.core.cache.cache.get', return_value=None)
    @patch('django.core.cache.cache.set')
    def test_landing_continue_uses_steam_last_played_not_library_edit_time(
        self, _cache_set, _cache_get, owned_games,
    ):
        owned_games.return_value = [
            {'name': 'ASKA', 'app_id': 1898300, 'last_played': 100},
            {'name': 'Mortal Shell II', 'app_id': 2584270, 'last_played': 300},
        ]
        member = SimpleNamespace(id=1, steam_id='steam-1')
        with patch('app.questlog_web.helpers.STEAM_API_KEY', 'test-key'):
            action = build_member_continue_game(member)
        self.assertEqual(action['game_name'], 'Mortal Shell II')
        self.assertEqual(action['steam_app_id'], 2584270)
        self.assertEqual(action['href'], '/soulslike/mortal-shell-2/')

    def test_landing_continue_prioritizes_the_featured_journey(self):
        member = SimpleNamespace(id=1, steam_id='steam-1')
        action = build_member_continue_game(member, {
            'active_run': {
                'token': 'journey-token',
                'build_name': 'Live Death Knight',
            },
            'active_run_count': 1,
        })

        self.assertEqual(action['game_name'], 'Live Death Knight')
        self.assertEqual(action['href'], '/soulslike/runs/journey-token/')
        self.assertEqual(action['action'], 'Resume Journey')

    def test_landing_gives_guests_account_creation_and_routes_members_home(self):
        templates = Path(__file__).resolve().parent / 'questlog_web' / 'templates' / 'questlog_web'
        guest_home = (templates / 'partials' / 'guest_home.html').read_text(encoding='utf-8')
        base = (templates / 'base_web.html').read_text(encoding='utf-8')
        self.assertIn('Find your game', guest_home)
        self.assertIn('How Journeys work', guest_home)
        self.assertIn("{% url 'questlog_web_getting_started' %}", guest_home)
        self.assertIn('Create QuestLog', guest_home)
        self.assertIn('Explore QuestLog', base)
        self.assertIn("{% url 'questlog_web_games' %}", base)
        self.assertIn('Find a group', guest_home)
        self.assertIn("{% elif active_page == 'home' %}", base)
        self.assertIn('>My QuestLog</a>', base)

    def test_supported_games_route_to_the_right_home_destination(self):
        cases = {
            'Elden Ring Reforged': 'soulslike',
            'Mortal Shell II': 'soulslike',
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
        })
        self.assertEqual(card['title'], 'Enshrouded')
        self.assertEqual(card['destination'], 'survival')
        self.assertEqual(card['href'], '/survival/')

    def test_mortal_shell_continue_opens_its_journey_capable_hub(self):
        card = _questlog_destination_card({
            'name': 'Mortal Shell II',
            'steam_app_id': 2584270,
        })

        self.assertEqual(card['destination'], 'soulslike')
        self.assertEqual(card['href'], '/soulslike/mortal-shell-2/')
        self.assertNotEqual(card['href'], '/lfg/')

    def test_generic_card_opens_game_discovery_instead_of_lfg(self):
        card = _questlog_destination_card({
            'name': 'Helldivers 2',
            'destination': 'generic',
        })
        self.assertEqual(card['action'], 'See QuestLog support')
        self.assertEqual(
            card['href'],
            '/discover/games/?lane=all&q=Helldivers+2',
        )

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
            '/api/game-artwork/igdb/t_cover_big/co1r7f.jpg',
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
            / 'communities_social'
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
    def test_people_rotation_changes_equal_score_order_without_lowering_relevance(self):
        members = [
            {'id': 1, 'recommendation_score': 20},
            {'id': 2, 'recommendation_score': 20},
            {'id': 3, 'recommendation_score': 0},
            {'id': 4, 'recommendation_score': 0},
        ]

        class ReverseBuckets:
            @staticmethod
            def shuffle(values):
                values.reverse()

        result = _rotating_member_candidates(
            members,
            limit=4,
            rng=ReverseBuckets(),
        )

        self.assertEqual([member['id'] for member in result], [2, 1, 4, 3])
        self.assertEqual(
            [member['recommendation_score'] for member in result],
            [20, 20, 0, 0],
        )

    def test_people_rotation_handles_broad_discovery_without_shared_signals(self):
        members = [
            {'id': 1, 'recommendation_score': 0},
            {'id': 2, 'recommendation_score': 0},
            {'id': 3, 'recommendation_score': 0},
            {'id': 4, 'recommendation_score': 0},
        ]

        class ReverseBucket:
            @staticmethod
            def shuffle(values):
                values.reverse()

        result = _rotating_member_candidates(
            members,
            limit=3,
            rng=ReverseBucket(),
        )

        self.assertEqual([member['id'] for member in result], [4, 3, 2])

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
    @patch('app.questlog_web.helpers.get_web_user', return_value=None)
    def test_my_questlog_has_a_public_generic_guest_home(self, _get_web_user):
        request = RequestFactory().get('/my-questlog/')
        request.session = {}

        with patch(
            'app.questlog_web.views_pages.render',
            return_value=HttpResponse('guest'),
        ) as render:
            response = my_questlog(request)

        self.assertEqual(response.status_code, 200)
        render.assert_called_once_with(
            request,
            'questlog_web/my_questlog_guest.html',
            {'web_user': None, 'active_page': 'my_questlog'},
        )

    def test_guest_my_questlog_is_a_personal_workspace_preview(self):
        html = render_to_string('questlog_web/my_questlog_guest.html', {
            'web_user': None,
            'active_page': 'my_questlog',
        })

        self.assertIn('Come back knowing what to do next.', html)
        self.assertIn('Your private work on this device', html)
        self.assertIn('id="guest-device-found"', html)
        self.assertIn('Workspace preview, not your data', html)
        self.assertIn('Your next useful action', html)
        self.assertIn('Your Work', html)
        self.assertIn('Since You Were Here', html)
        self.assertIn('Play Together', html)
        self.assertIn('Signing in does not upload or merge private work', html)
        self.assertIn('window.QuestLogDeviceJourneyVault', html)
        self.assertIn('window.QuestLogDeviceBuildVault', html)
        self.assertNotIn('id="my-questlog-game-search"', html)
        self.assertNotIn('What are you playing?', html)
        self.assertNotIn('QuestLog feature map', html)
        self.assertNotIn('Meet gamers, not an algorithm.', html)
        self.assertNotIn('Your games. Your builds.', html)
        self.assertNotIn('Everything has a public front door.', html)
        self.assert_csp_safe_home_markup(html)

    @patch('app.questlog_web.helpers.get_web_user', return_value=None)
    def test_getting_started_remains_public(self, _get_web_user):
        request = RequestFactory().get('/getting-started/')
        request.session = {}
        with patch(
            'app.questlog_web.views_pages.render',
            return_value=HttpResponse('getting started'),
        ) as render:
            response = getting_started(request)
        self.assertEqual(response.status_code, 200)
        render.assert_called_once()
        render_args = render.call_args.args
        self.assertEqual(render_args[0], request)
        self.assertEqual(
            render_args[1],
            'questlog_web/getting_started.html',
        )
        self.assertIsNone(render_args[2]['web_user'])
        self.assertEqual(render_args[2]['active_page'], 'getting_started')
        self.assertEqual(
            render_args[2]['fluxer_invite_url'],
            'https://fluxer.gg/zplS0MwI',
        )
        self.assertNotIn('discord_bot_invite_url', render_args[2])
        self.assertNotIn('discord_bot_invite_external', render_args[2])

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

        self.assertNotIn('Your games. One QuestLog.', html)
        self.assertIn('Your games. Your builds.', html)
        self.assertIn('What are you playing?', html)
        self.assertIn('Start with a game. Go somewhere useful.', html)
        self.assertIn('data-steam-id="1245620"', html)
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

        self.assertIn('Pick up where you left off.', html)
        self.assertIn('Your next useful action', html)
        self.assertIn('Everything you are keeping track of', html)
        self.assertIn('Discover QuestLog players', html)
        self.assertNotIn('Stream Arena loadout', html)
        self.assert_csp_safe_home_markup(html)

    def test_my_questlog_player_search_uses_journey_context(self):
        html = render_to_string('questlog_web/partials/member_home.html', {
            'member_home': {
                'active_run': None,
                'active_run_count': 0,
                'journey_count': 0,
                'build_count': 0,
                'game_count': 0,
                'recent_games': [],
                'find_players_href': '/gamers/?game=Elden%20Ring%20Reforged#by-game',
                'play_together_game': 'Elden Ring Reforged',
                'profile_ready': True,
            },
            'member_people': {'suggestion_mode': 'empty'},
            'play_together': {'matching_groups': []},
        })
        self.assertIn(
            'href="/gamers/?game=Elden%20Ring%20Reforged#by-game"', html,
        )
        self.assertIn('Find Players for Elden Ring Reforged', html)

    def test_my_questlog_renders_other_active_journey_switcher(self):
        html = render_to_string('questlog_web/partials/member_home.html', {
            'member_home': {
                'active_run': {
                    'token': 'featured-token',
                    'game_label': 'Elden Ring',
                    'cover_url': '/cover.jpg',
                    'build_name': 'Featured Journey',
                    'current_objective': 'Reach the next region',
                    'up_next': 'Review the build',
                    'deaths': 2,
                    'quest_queue_count': 1,
                    'last_activity_label': 'Oct 3, 2026',
                    'has_linked_build': False,
                    'linked_build_name': '',
                    'builder_key': 'elden_ring',
                },
                'other_active_runs': [{
                    'token': 'other-token',
                    'name': 'Challenge Run',
                    'game_label': 'Remnant II',
                    'current_objective': 'Defeat the next boss',
                }],
                'active_run_count': 2,
                'journey_count': 2,
                'build_count': 0,
                'game_count': 1,
                'recent_games': [],
                'recent_games_needs_sync': False,
                'find_players_href': '/gamers/',
                'play_together_game': '',
                'profile_ready': True,
            },
            'member_people': {'suggestion_mode': 'empty'},
            'play_together': {'matching_groups': []},
        })

        self.assertIn('Other active Journeys', html)
        self.assertIn('Challenge Run', html)
        self.assertIn('/soulslike/runs/other-token/', html)

    def test_my_questlog_opens_the_resolved_linked_build(self):
        html = render_to_string('questlog_web/partials/member_home.html', {
            'member_home': {
                'active_run': {
                    'token': 'journey-token',
                    'game_label': 'Elden Ring Reforged',
                    'cover_url': '/cover.jpg',
                    'build_name': 'Linked Journey',
                    'current_objective': '',
                    'up_next': '',
                    'deaths': 0,
                    'quest_queue_count': 0,
                    'last_activity_label': '',
                    'has_linked_build': True,
                    'linked_build_name': 'Saved ERR Build',
                    'linked_build_url': (
                        '/soulslike/builder/?load=build-share-token'
                        '&game=err&journey=journey-token'
                    ),
                    'builder_key': 'err',
                },
                'other_active_runs': [],
                'active_run_count': 1,
                'journey_count': 1,
                'build_count': 1,
                'game_count': 1,
                'recent_games': [],
                'find_players_href': '/gamers/',
                'play_together_game': '',
                'profile_ready': True,
            },
            'member_people': {'suggestion_mode': 'empty'},
            'play_together': {'matching_groups': []},
        })

        self.assertIn(
            'href="/soulslike/builder/?load=build-share-token&amp;game=err'
            '&amp;journey=journey-token"',
            html,
        )
        self.assertIn('Open Linked Build', html)

    def test_steam_hydration_uses_igdb_resolver_and_taller_cards(self):
        template = (
            Path(__file__).resolve().parent
            / 'questlog_web/templates/questlog_web/partials/member_home.html'
        ).read_text(encoding='utf-8')

        self.assertIn('/api/library/cover-fallback/?${coverParams.toString()}', template)
        self.assertIn("if (destination.pathname === '/static/questlog_web/img/game-cover-placeholder.svg')", template)
        self.assertIn('shared.steamstatic.com/store_item_assets', template)
        self.assertIn("if (!image.isConnected || image.getAttribute('src') !== source) return;", template)
        self.assertIn("link.className = 'ql-game-art group relative aspect-[3/4]", template)
        self.assertIn("image.className = 'ql-game-art-cover", template)
        self.assertNotIn('ql-game-art-backdrop', template)


class MarketingLandingTests(SimpleTestCase):
    def test_elden_ring_cards_share_tool_labels_with_live_tracking_only_where_available(self):
        registry = build_landing_game_capabilities()
        common_labels = ['Bosses', 'Weapons', 'Builds', 'Journeys', 'Database']
        for key in ('elden_ring', 'elden_ring_reforged', 'elden_ring_convergence', 'elden_ring_vins'):
            with self.subTest(game=key):
                live = key in ('elden_ring', 'elden_ring_reforged')
                self.assertEqual(
                    registry[key]['capabilities'],
                    common_labels + (['LIVE Tracking'] if live else []),
                )

    def test_promoted_games_use_audited_game_specific_actions(self):
        registry = build_landing_game_capabilities()

        self.assertEqual(set(registry), {
            'elden_ring', 'elden_ring_reforged', 'elden_ring_vins',
            'elden_ring_convergence', 'mortal_shell_2',
            'remnant_2', 'nrftw', 'enshrouded', 'ffxiv', 'wow_forever',
            'crimson_desert', 'dragons_dogma_2', 'helldivers_2',
        })
        self.assertEqual(registry['remnant_2']['destination'], 'soulslike')
        self.assertEqual(
            [action['title'] for action in registry['remnant_2']['actions']],
            ['Start a Journey', 'Plan a Build', 'Explore Journeys'],
        )
        self.assertEqual(
            registry['remnant_2']['actions'][0]['href'],
            '/soulslike/runs/?game=remnant_2',
        )
        self.assertEqual(
            registry['ffxiv']['actions'][0]['href'], '/ffxiv/tools/fc/',
        )
        self.assertEqual(
            registry['enshrouded']['actions'][0]['href'],
            '/survival/enshrouded/',
        )
        self.assertEqual(
            registry['crimson_desert']['actions'][0]['href'],
            '/soulslike/runs/?game=crimson_desert',
        )
        self.assertEqual(
            registry['elden_ring_reforged']['cover_url'],
            '/static/questlog_web/hub-covers/elden-ring-reforged.625ba6992461.webp',
        )
        self.assertEqual(
            registry['mortal_shell_2']['cover_url'],
            '/static/questlog_web/hub-covers/mortal-shell-ii.875a3702a2e8.webp',
        )
        self.assertEqual(registry['elden_ring']['badge'], 'Live Tracking')
        self.assertEqual(
            registry['elden_ring_reforged']['badge'], 'Live Tracking',
        )
        for game_key in ('elden_ring_vins', 'elden_ring_convergence', 'mortal_shell_2',
                         'remnant_2', 'nrftw', 'crimson_desert', 'dragons_dogma_2', 'enshrouded'):
            self.assertEqual(registry[game_key]['badge'], 'Journey + Build')
        self.assertEqual(registry['helldivers_2']['badge'], 'Operations Hub')
        self.assertEqual(
            registry['dragons_dogma_2']['hub_href'],
            '/soulslike/database/dragons-dogma-2/',
        )
        self.assertEqual(
            registry['dragons_dogma_2']['actions'][1]['href'],
            '/soulslike/builder/?game=dragons_dogma_2',
        )
        self.assertEqual(registry['ffxiv']['badge'], 'Utility Suite')
        self.assertEqual(registry['wow_forever']['badge'], 'Utility Suite')
        self.assertEqual(registry['wow_forever']['hub_href'], '/mmo/wow-forever/')
        keys = list(registry)
        self.assertEqual(keys[keys.index('ffxiv') + 1], 'wow_forever')
        self.assertEqual(
            registry['enshrouded']['actions'][1]['href'],
            '/gamers/?game=Enshrouded#by-game',
        )
        self.assertEqual(
            registry['ffxiv']['actions'][1]['href'],
            '/gamers/?game=Final%20Fantasy%20XIV#by-game',
        )
        for capability in registry.values():
            with self.subTest(hub=capability['hub_href']):
                self.assertIsNotNone(resolve(capability['hub_href']).func)
            self.assertTrue(capability['cover_url'])
            self.assertTrue(capability['badge'])
            self.assertGreaterEqual(len(capability['capabilities']), 2)
            for action in capability['actions']:
                self.assertNotIn('{game}', action['href'])
                route = urlsplit(action['href']).path
                with self.subTest(route=route):
                    self.assertIsNotNone(resolve(route).func)

        for game_key in (
            'elden_ring', 'elden_ring_reforged', 'mortal_shell_2',
            'remnant_2', 'nrftw', 'crimson_desert',
            'dragons_dogma_2',
        ):
            with self.subTest(guest_journey_game=game_key):
                journey_action = next(
                    action for action in registry[game_key]['actions']
                    if action['title'] == 'Start a Journey'
                )
                self.assertNotIn('requires_account', journey_action)
                self.assertIn('?game=', journey_action['href'])

    def test_promoted_capability_registry_is_rendered_as_safe_json(self):
        html = render_to_string('questlog_web/landing.html', {
            'web_user': None,
            'active_page': 'home',
            'landing_game_capabilities': build_landing_game_capabilities(),
            'landing_game_capabilities_json': (
                build_landing_game_capabilities_json()
            ),
        })

        self.assertIn('id="landing-game-capabilities"', html)
        self.assertIn('type="application/json"', html)
        self.assertNotIn('<div id="landing-game-capabilities"', html)
        self.assertIn('data-nosnippet aria-hidden="true"', html)
        self.assertIn('remnant_2', html)
        self.assertIn('/soulslike/builder/?game=remnant_2', html)
        self.assertIn('aria-label="Open WoW Forever Hub"', html)
        grid = html.split('id="supported-games"', 1)[1].split('</section>', 1)[0]
        self.assertNotIn('Live tracking coming soon.', grid)
        self.assertIn('Reference tools', grid)
        self.assertIn('alt="" class="ql-game-art-banner"', grid)
        self.assertIn('alt="" class="ql-convergence-cover-title z-10"', grid)
        self.assertEqual(
            [unescape(name) for name in re.findall(r'aria-label="Open ([^"]+) Hub"', grid)],
            sorted(game['name'] for game in build_landing_game_capabilities().values() if not game.get('hub_cta')),
        )
        self.assertIn('Open Operations Hub', grid)
        self.assertEqual(grid.count('href="/helldivers-2/"'), 1
        )

        payload_match = re.search(
            r'<script[^>]+id="landing-game-capabilities"[^>]*>(.*?)</script>',
            html,
            re.DOTALL,
        )
        self.assertIsNotNone(payload_match)
        payload = json.loads(payload_match.group(1))
        self.assertEqual(payload, build_landing_game_capabilities())

        self.assertIn(
            '<title>QuestLog by Casual Heroes | Game Journey &amp; Build Tracker</title>',
            html,
        )
        self.assertIn(
            '<link rel="canonical" href="https://questlog.casual-heroes.com/">',
            html,
        )
        website_match = re.search(
            r'<script[^>]+type="application/ld\+json"[^>]*>(.*?)</script>',
            html,
            re.DOTALL,
        )
        self.assertIsNotNone(website_match)
        website = json.loads(website_match.group(1))
        self.assertEqual(website['@type'], 'WebSite')
        self.assertEqual(website['name'], 'QuestLog by Casual Heroes')
        self.assertEqual(
            website['url'],
            'https://questlog.casual-heroes.com/',
        )

    @patch('app.questlog_web.landing_context.get_db_session')
    @patch.dict('os.environ', {'QUESTLOG_LANDING_PUBLIC_JOURNEY_ID': '../private'})
    def test_public_showcase_rejects_an_invalid_configured_id(
        self, get_db_session,
    ):
        self.assertIsNone(build_public_journey_showcase())
        get_db_session.assert_not_called()

    @patch('app.questlog_web.views_pages.render')
    @patch('app.questlog_web.landing_context.build_landing_journey_showcases')
    def test_authenticated_product_root_renders_home(
        self, build_showcases, render,
    ):
        request = RequestFactory().get('/')
        request.web_user = SimpleNamespace(id=7, username='owner')
        featured = {'name': 'Owner-approved public Journey'}
        build_showcases.return_value = {'elden_ring_reforged': featured}
        render.return_value = HttpResponse('home')

        response = views_pages.home.__wrapped__.__wrapped__(request)

        self.assertEqual(response.status_code, 200)
        render.assert_called_once()
        self.assertEqual(render.call_args.args[1], 'questlog_web/landing.html')
        self.assertIs(render.call_args.args[2]['web_user'], request.web_user)
        self.assertEqual(
            render.call_args.args[2]['landing_journey_showcase'], featured,
        )

    def test_landing_leads_with_the_journey_product_and_connected_system(self):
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
            'landing_game_capabilities': build_landing_game_capabilities(),
            'landing_planned_games': build_landing_planned_games(),
        })

        self.assertIn('Pick up where you left off.', html)
        self.assertIn('Find your game', html)
        self.assertIn('Browse without an account.', html)
        self.assertIn('Find a group', html)
        self.assertIn('All games', html)
        self.assertIn(
            'Track the Journey. Keep the build. Find the right group.', html,
        )
        self.assertIn('Current Objective and Up Next', html)
        self.assertIn('The Windows tracker for ER and ERR', html)
        self.assertIn('Plan it first or attach it as your playstyle changes.', html)
        self.assertIn('Find players for the game and goal you are working on.', html)
        self.assertIn('QuestLog can preselect the game', html)
        self.assertIn('id="supported-games"', html)
        self.assertIn('Create QuestLog', html)
        self.assertNotIn('Create free QuestLog', html)
        self.assertIn(build_landing_game_capabilities()['elden_ring_reforged']['cover_url'], html)
        self.assertIn('Open Game Hub', html)
        self.assertIn('>Coming next<', html)
        self.assertIn('Soulframe', html)
        self.assertIn('Helldivers 2', html)
        self.assertNotIn('Different games need different tools.', html)
        self.assertNotIn('Remember the run', html)
        self.assertNotIn('Everything for this playthrough stays connected.', html)
        self.assertNotIn('Your Journey can help you find the right players.', html)
        self.assertNotIn('Build on QuestLog, or bring QuestLog', html)
        self.assertNotIn('Build a gamer profile from what you actually do.', html)
        self.assertNotIn('Start tracking the game you are playing.', html)
        self.assertNotIn('World progress, hosted servers', html)
        self.assertNotIn('Choose your game. QuestLog will show you what works today.', html)
        self.assertNotIn('Start with a game. Go somewhere useful.', html)
        self.assertNotIn('Go somewhere useful right now.', html)
        self.assertNotIn('Stream panel tools', html)
        self.assertNotIn('Explore connected communities', html)
        self.assertNotIn('See Supported Games', html)
        self.assertNotIn('data-guest-game="Palworld"', html)
        self.assertNotIn('data-guest-game="Soulframe"', html)
        self.assertNotIn('Meet an Indie Hero', html)
        self.assertNotIn('Meet gamers, not an algorithm.', html)
        self.assertNotIn('See who is already here.', html)
        self.assertNotIn('Early Access', html)
        self.assertNotIn('Explore the Network', html)
        self.assertNotIn('We live on Fluxer', html)

    def test_landing_does_not_render_people_or_community_inventory(self):
        html = render_to_string('questlog_web/landing.html', {
            'web_user': None,
            'active_page': 'home',
            'landing_gamers': [{
                'username': 'hidden-from-landing',
                'display_name': 'Hidden Gamer',
            }],
            'lfg_groups': [{
                'share_token': 'group-token',
                'title': 'Hidden Group',
                'game_name': 'Elden Ring',
            }],
            'live_streamers': [{
                'username': 'hidden-creator',
                'display_name': 'Hidden Creator',
            }],
            'featured_communities': [{
                'slug': 'hidden-community',
                'name': 'Hidden Community',
            }],
        })

        self.assertNotIn('Hidden Gamer', html)
        self.assertNotIn('Hidden Group', html)
        self.assertNotIn('Hidden Creator', html)
        self.assertNotIn('Hidden Community', html)

    def test_landing_renders_only_the_supplied_public_showcase_facts(self):
        html = render_to_string('questlog_web/landing.html', {
            'web_user': None,
            'active_page': 'home',
            'landing_journey_showcase': {
                'name': 'Flamelost Radahn - STR/ARC',
                'game_label': 'Elden Ring Reforged',
                'deaths': 1831,
                'is_active': True,
                'owner_username': 'owner',
                'journey_url': '/soulslike/runs/live-journey/',
                'current_goal': 'Reach the next expedition boss',
                'next_action': 'Review the route from the last checkpoint',
                'items_collected': 52,
                'items_total': 80,
                'items_remaining': 28,
                'bosses_defeated': 9,
                'bosses_total': 14,
                'last_boss': 'The expedition guardian',
                'build': {
                    'name': 'Death Knight - STR/FAI',
                    'level': 60,
                    'url': '/soulslike/builder/?view=live-build&game=err',
                },
            },
        })

        self.assertIn('View public Journey', html)
        self.assertNotIn('A real Journey, live on QuestLog', html)
        self.assertNotIn('>Public<', html)
        self.assertNotIn('>Ongoing<', html)
        self.assertIn('Flamelost Radahn - STR/ARC', html)
        self.assertIn('1831 deaths', html)
        self.assertIn('View level 60 STR/FAI build', html)
        self.assertIn('Reach the next expedition boss', html)
        self.assertIn('Review the route from the last checkpoint', html)
        self.assertIn('52 of 80 build items', html)
        self.assertIn('9 of 14 bosses', html)
        self.assertIn('The expedition guardian', html)
        self.assertIn('/soulslike/runs/live-journey/', html)
        self.assertIn(
            '/soulslike/builder/?view=live-build&amp;game=err',
            html,
        )
        self.assertNotIn('Defeated the Black Knife Assassin', html)
        self.assertNotIn('has not shared an objective yet', html)

    @patch('app.questlog_web.landing_context.get_db_session')
    def test_each_promoted_game_has_an_honestly_labelled_journey_fallback(
        self, get_db_session,
    ):
        get_db_session.side_effect = RuntimeError('database unavailable')

        showcases = build_landing_journey_showcases()

        self.assertLessEqual(set(showcases), set(build_landing_game_capabilities()))
        for key, showcase in showcases.items():
            with self.subTest(game=key):
                self.assertTrue(showcase['is_example'])
                self.assertIn('items_remaining', showcase)
                self.assertIn('bosses_defeated', showcase)
                self.assertTrue(showcase['action_url'].startswith('/'))
        self.assertTrue(showcases['ffxiv']['concept_only'])
        self.assertFalse(showcases['elden_ring'].get('concept_only', False))
        self.assertEqual(showcases['nrftw']['name'], 'Wicked Journey')
        self.assertNotIn('Example', showcases['nrftw']['name'])

    def test_landing_keeps_journey_proof_separate_from_game_search(self):
        showcases = {
            'elden_ring': {
                'name': 'Public ER Journey',
                'game_label': 'Elden Ring',
                'is_example': False,
            },
        }
        html = render_to_string('questlog_web/landing.html', {
            'web_user': None,
            'active_page': 'home',
            'landing_journey_showcase': showcases['elden_ring'],
        })

        self.assertIn('Public ER Journey', html)
        self.assertNotIn('id="landing-journey-showcases"', html)
        self.assertNotIn('function renderJourneyProof(', html)
        self.assertNotIn('Example Journey · not live data', html)
