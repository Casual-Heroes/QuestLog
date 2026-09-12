from pathlib import Path
import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase
from django.test.client import RequestFactory

from app.views import ql_legacy_redirect
from app.questlog_web.views_discovery import (
    _discovery_game_name_matches,
    _discovery_lfg_catalog_key,
)
from app.questlog_web.views_game_library import api_library_sync_steam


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
        cls.gamers_template = (
            app_root / 'templates' / 'questlog_web' / 'gamers.html'
        ).read_text(encoding='utf-8')
        cls.library_content_template = (
            app_root / 'templates' / 'questlog_web' / 'partials'
            / 'library_content.html'
        ).read_text(encoding='utf-8')
        cls.member_home_template = (
            app_root / 'templates' / 'questlog_web' / 'partials'
            / 'member_home.html'
        ).read_text(encoding='utf-8')
        cls.guest_home_template = (
            app_root / 'templates' / 'questlog_web' / 'partials'
            / 'guest_home.html'
        ).read_text(encoding='utf-8')
        cls.registration_template = (
            app_root / 'templates' / 'questlog_web' / 'register.html'
        ).read_text(encoding='utf-8')
        cls.lfg_browse_template = (
            app_root / 'templates' / 'questlog_web' / 'lfg_browse.html'
        ).read_text(encoding='utf-8')

    def test_play_together_api_has_user_context(self):
        marker = (
            '@add_web_user_context\n'
            '@require_http_methods(["GET"])\n'
            'def api_play_together(request):'
        )
        self.assertIn(marker, self.library_views)

    def test_play_together_api_uses_real_following_column(self):
        """Logged-in member lookup must use WebFollow.following_id."""
        start = self.library_views.index('def api_play_together(request):')
        end = self.library_views.index('def api_game_community_stats(request):', start)
        endpoint = self.library_views[start:end]
        self.assertIn('WebFollow.following_id', endpoint)
        self.assertNotIn('WebFollow.followee_id', endpoint)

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

    def test_discovery_lane_and_filters_are_stored_in_the_url(self):
        for query_key in ('q', 'genre', 'platform', 'price', 'sort'):
            self.assertIn(
                f"url.searchParams.set('{query_key}'",
                self.games_template,
            )
        self.assertIn("play_together: 'playtogether'", self.games_template)
        self.assertIn("url.searchParams.delete('lane')", self.games_template)
        self.assertIn("url.hash = discoveryModeHashes[discoveryMode]", self.games_template)
        self.assertIn("writeDiscoveryUrl('push')", self.games_template)
        self.assertIn(
            "window.addEventListener('popstate', restoreDiscoveryUrlState)",
            self.games_template,
        )
        self.assertIn(
            "window.addEventListener('hashchange', restoreDiscoveryUrlState)",
            self.games_template,
        )

    def test_shared_discovery_url_restores_all_controls(self):
        self.assertIn(
            "const initialState = readDiscoveryUrlState();",
            self.games_template,
        )
        self.assertIn(
            "document.getElementById('searchFilter').value = initialState.q;",
            self.games_template,
        )
        self.assertIn("selected: initialState.platform", self.games_template)
        self.assertIn("selected: initialState.price", self.games_template)
        self.assertIn("selected: initialState.sort", self.games_template)
        self.assertIn(
            "buildGenreSelect(allGames, initialState ? initialState.genre : '')",
            self.games_template,
        )

    def test_explicit_play_together_url_is_not_replaced_by_fallback(self):
        self.assertIn(
            "!(initialState && initialState.hasExplicitLane)",
            self.games_template,
        )

    def test_visible_stale_steam_artwork_is_refreshed_lazily(self):
        self.assertIn("'artwork_needs_refresh':", self.discovery_views)
        self.assertIn('steam_artwork_records = {', self.discovery_views)
        self.assertIn('data-refresh-steam-artwork=', self.games_template)
        self.assertIn('/api/steam/app-details/?appid=', self.games_template)
        self.assertIn('IntersectionObserver', self.games_template)

    def test_soulslike_registry_tools_are_exposed_on_discover_cards(self):
        self.assertIn(
            "'soulslike_profiles': _discovery_soulslike_profiles(",
            self.discovery_views,
        )
        self.assertIn('game.soulslike_profiles || []', self.games_template)
        self.assertIn('${soulslikeProfiles}', self.games_template)
        self.assertIn('profile.tools || []', self.games_template)

    def test_gamers_by_game_uses_live_lfg_endpoint_and_current_fields(self):
        self.assertIn('{% url "questlog_web_api_lfg" %}?game=', self.gamers_template)
        self.assertNotIn('/api/lfg/browse/', self.gamers_template)
        self.assertIn('grp.current_size', self.gamers_template)
        self.assertIn('grp.group_size', self.gamers_template)
        self.assertIn('grp.share_token || grp.id', self.gamers_template)

    def test_gamers_selected_game_restores_igdb_cover_next_to_title(self):
        self.assertIn('id="cp-cover-fallback"', self.gamers_template)
        self.assertIn('coverEl.classList.remove(\'hidden\')', self.gamers_template)
        self.assertIn('coverEl.src = cover', self.gamers_template)
        self.assertIn('`${g.name} cover art`', self.gamers_template)
        self.assertNotIn('id="cp-cover" src=""', self.gamers_template)

    def test_gamers_game_switch_clears_and_rejects_stale_panel_data(self):
        self.assertIn('let communityPanelRequestId = 0;', self.gamers_template)
        self.assertIn('const requestId = ++communityPanelRequestId;', self.gamers_template)
        self.assertGreaterEqual(
            self.gamers_template.count('if (!isCurrentPanelRequest()) return;'),
            5,
        )
        self.assertIn("getElementById('cp-posts-section').classList.add('hidden')", self.gamers_template)
        self.assertIn("getElementById('cp-communities-list').innerHTML = ''", self.gamers_template)
        self.assertIn("getElementById('cp-lfg-list').innerHTML = ''", self.gamers_template)

    def test_find_players_uses_all_library_states_and_canonical_identity(self):
        start = self.library_views.index('def api_find_players(request):')
        end = self.library_views.index('def api_nudge_opportunities(request):', start)
        endpoint = self.library_views[start:end]
        self.assertIn('_filter_game_identity(', endpoint)
        self.assertIn('WebUserGame.status.in_(VALID_STATUSES)', endpoint)
        self.assertIn("'played': 2", endpoint)
        self.assertIn("'backlog': 3", endpoint)
        self.assertNotIn("['playing', 'play_together']", endpoint)

    def test_member_home_player_badge_comes_from_find_players_data(self):
        self.assertIn("fetch('/api/library/find-players/?'", self.member_home_template)
        self.assertIn('var gameSignalRequestId = 0;', self.member_home_template)
        self.assertIn('data.count == null ? players.length : data.count', self.member_home_template)

    def test_remnant_two_uses_soulslike_tools_throughout_onboarding(self):
        for template in (
            self.member_home_template,
            self.guest_home_template,
            self.registration_template,
        ):
            self.assertIn("'remnant ii'", template)
            self.assertIn("'remnant 2'", template)

    def test_game_player_queries_share_discoverability_rules(self):
        helper_start = self.library_views.index('def _filter_public_players(query):')
        helper_end = self.library_views.index('def _steam_cover(', helper_start)
        helper = self.library_views[helper_start:helper_end]
        self.assertIn('WebUser.email_verified == True', helper)
        self.assertIn('WebUser.allow_discovery == True', helper)
        self.assertIn('~WebUser.id.in_(EXCLUDED_USER_IDS)', helper)

    def test_library_shelves_use_the_same_cover_fallback_as_cards(self):
        self.assertGreaterEqual(
            self.library_content_template.count('data-image-fallback='),
            5,
        )
        self.assertIn('function libraryCoverFallback(g)', self.library_content_template)

    def test_steam_sync_refreshes_the_complete_library_snapshot(self):
        self.assertIn("switchTab('');", self.library_content_template)
        self.assertIn('merged with existing entries', self.library_content_template)

    def test_manual_add_claims_compatible_providerless_row(self):
        start = self.library_views.index('def api_library_add(request):')
        end = self.library_views.index('def api_library_update(request, game_id):', start)
        endpoint = self.library_views[start:end]
        self.assertIn('name_candidates = db.query(WebUserGame)', endpoint)
        self.assertIn('candidate.steam_app_id is None', endpoint)
        self.assertIn('dup.steam_app_id = steam_app_id', endpoint)

    def test_library_player_badge_carries_clicked_game_without_legacy_redirect(self):
        self.assertIn(
            "{% url 'questlog_web_gamers' %}?game=${encodeURIComponent(g.name)}#by-game",
            self.library_content_template,
        )
        self.assertNotIn('/ql/gamers/?game=', self.library_content_template)

    def test_legacy_questlog_redirect_preserves_query_string(self):
        request = RequestFactory().get('/ql/gamers/?game=Path+of+Exile')

        response = ql_legacy_redirect(request, 'gamers/')

        self.assertEqual(
            response['Location'],
            '/gamers/?game=Path+of+Exile',
        )

    def test_by_game_tab_keeps_selected_game_in_url(self):
        self.assertIn(
            '`${location.pathname}${location.search}#by-game`',
            self.gamers_template,
        )

    def test_lfg_api_honors_selected_game_filter(self):
        start = self.discovery_views.index('def api_lfg_list(request):')
        end = self.discovery_views.index('def api_lfg_detail(request, group_id):', start)
        endpoint = self.discovery_views[start:end]
        self.assertIn("request.GET.get('game')", endpoint)
        self.assertIn("normalized_group_name.like(f'{escaped_filter}:%'", endpoint)
        self.assertIn('_discovery_game_name_matches(', endpoint)

    def test_expansion_lfg_rolls_up_to_existing_base_game(self):
        key = _discovery_lfg_catalog_key(
            'World of Warcraft: Midnight',
            '275177',
            {123: 'igdb:123'},
            {'world of warcraft': 'igdb:123'},
        )
        self.assertEqual(key, 'igdb:123')

    def test_exact_igdb_game_wins_over_title_rollup(self):
        key = _discovery_lfg_catalog_key(
            'World of Warcraft: Midnight',
            '275177',
            {123: 'igdb:123', 275177: 'igdb:275177'},
            {
                'world of warcraft': 'igdb:123',
                'world of warcraft: midnight': 'igdb:275177',
            },
        )
        self.assertEqual(key, 'igdb:275177')

    def test_lfg_only_game_is_added_to_discovery_catalog(self):
        self.assertIn("'id': f'lfg-{group.id}'", self.discovery_views)
        self.assertIn("'is_lfg_only': True", self.discovery_views)
        self.assertIn('lfg_by_key.setdefault(key, []).append(group)', self.discovery_views)

    def test_base_game_filter_includes_expansion_group(self):
        self.assertTrue(_discovery_game_name_matches(
            'World of Warcraft',
            'World of Warcraft: Midnight',
        ))
        self.assertFalse(_discovery_game_name_matches(
            'World of Warcraft: Midnight',
            'World of Warcraft',
        ))

    def test_lfg_browser_uses_canonical_game_family_fallback(self):
        self.assertIn('function gameNamesShareCatalog(', self.lfg_browse_template)
        self.assertIn(
            'return gameNamesShareCatalog(selectedGameFilter.name, g.game_name);',
            self.lfg_browse_template,
        )

    def test_currently_playing_shelf_has_a_quick_remove_control(self):
        self.assertIn(
            'data-csp-click="removeFromCurrentlyPlaying(event, ${g.id})"',
            self.library_content_template,
        )
        self.assertIn('function removeFromCurrentlyPlaying(e, gameId)', self.library_content_template)
        self.assertIn("body:JSON.stringify({status:'backlog'})", self.library_content_template)
        self.assertIn('title="Remove from Currently Playing"', self.library_content_template)


class SteamLibrarySyncRegressionTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.view = api_library_sync_steam
        while hasattr(self.view, '__wrapped__'):
            self.view = self.view.__wrapped__

    def test_sync_claims_manual_row_without_resetting_user_state_or_order(self):
        manual = SimpleNamespace(
            steam_app_id=None,
            name='Example Game',
            cover_url='https://images.igdb.com/igdb/image/upload/t_cover_big/example.jpg',
            playtime_hours=None,
            platform=None,
            status='played',
            is_favorite=True,
            updated_at=123,
        )
        existing = SimpleNamespace(
            steam_app_id=22,
            name='Existing Game',
            cover_url='https://images.igdb.com/igdb/image/upload/t_cover_big/existing.jpg',
            playtime_hours=1.0,
            platform='PC',
            status='playing',
            is_favorite=False,
            updated_at=456,
        )
        db = MagicMock()
        db.query.return_value.filter.return_value.all.return_value = [manual, existing]
        context = MagicMock()
        context.__enter__.return_value = db
        request = self.factory.post('/api/library/sync-steam/')
        request.web_user = SimpleNamespace(id=1, steam_id='76561198000000000')
        steam_games = [
            {'app_id': 11, 'name': 'Example Game', 'playtime_hours': 4.5},
            {'app_id': 22, 'name': 'Existing Game', 'playtime_hours': 8.0},
        ]

        with patch(
            'app.questlog_web.views_game_library.get_db_session',
            return_value=context,
        ), patch(
            'app.questlog_web.steam_auth.get_steam_owned_games',
            return_value=steam_games,
        ):
            response = self.view(request)

        payload = json.loads(response.content)
        self.assertEqual(payload['merged'], 1)
        self.assertEqual(payload['added'], 0)
        self.assertEqual(manual.steam_app_id, 11)
        self.assertEqual(manual.status, 'played')
        self.assertTrue(manual.is_favorite)
        self.assertEqual(manual.updated_at, 123)
        self.assertTrue(manual.cover_url.startswith('https://images.igdb.com/'))
        self.assertEqual(existing.updated_at, 456)
        self.assertEqual(existing.playtime_hours, 8.0)
