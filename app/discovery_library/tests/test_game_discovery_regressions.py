from pathlib import Path

from django.test import SimpleTestCase

from app.questlog_web.views_discovery import _discovery_rating
from app.questlog_web.soulslike_games import get_discovery_soulslike_games


class GameDiscoveryRegressionTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        app_root = Path(__file__).resolve().parents[2]
        discovery_root = app_root / 'discovery_library'
        shared_root = app_root / 'questlog_web'
        cls.library_views = (
            discovery_root / 'views_game_library.py'
        ).read_text(encoding='utf-8')
        cls.discovery_views = (
            discovery_root / 'views_discovery.py'
        ).read_text(encoding='utf-8')
        cls.games_template = (
            shared_root / 'templates' / 'questlog_web' / 'games.html'
        ).read_text(encoding='utf-8')
        cls.base_template = (
            shared_root / 'templates' / 'questlog_web' / 'base_web.html'
        ).read_text(encoding='utf-8')
        cls.hubs_template = (
            shared_root / 'templates' / 'questlog_web' / 'game_hubs.html'
        ).read_text(encoding='utf-8')
        cls.hub_card_template = (
            shared_root / 'templates' / 'questlog_web' / 'partials' / 'game_hub_card.html'
        ).read_text(encoding='utf-8')
        cls.indie_template = (
            shared_root / 'templates' / 'questlog_web' / 'indie_heroes.html'
        ).read_text(encoding='utf-8')
        cls.hosted_template = (
            app_root / 'game_servers' / 'templates'
            / 'questlog_web' / 'gameservers.html'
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
            'logical_community_key,',
            self.discovery_views,
        )
        self.assertIn(
            'community_key = logical_community_key(community)',
            self.discovery_views,
        )
        self.assertIn(
            'communities = dedupe_community_rows(communities)[:50]',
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

    def test_external_rating_is_used_when_available(self):
        rating = _discovery_rating(86, 12450, member_count=4)
        self.assertEqual(rating, {
            'rating_score': 86,
            'rating_source': 'External rating',
            'rating_count': 12450,
            'rating_method': 'external',
        })

    def test_every_game_gets_a_clearly_sourced_fallback_rating(self):
        empty = _discovery_rating()
        active = _discovery_rating(
            member_count=2,
            playing_count=1,
            play_together_count=1,
            lfg_count=1,
        )
        self.assertEqual(empty['rating_score'], 50)
        self.assertEqual(empty['rating_source'], 'QuestLog activity')
        self.assertEqual(empty['rating_method'], 'questlog')
        self.assertGreater(active['rating_score'], empty['rating_score'])

    def test_cards_render_normalized_rating_and_lazy_steam_enrichment(self):
        self.assertIn('const ratingBadge = _ratingBadge(game);', self.games_template)
        self.assertIn('data-game-rating-app-id=', self.games_template)
        self.assertIn('data-refresh-steam-metadata=', self.games_template)
        self.assertIn("game.rating_source = data.rating_source || 'Steam reviews'", self.games_template)
        self.assertIn('data.header_url && !game.cover_url', self.games_template)
        self.assertIn('const img = game.cover_url || game.header_url;', self.games_template)
        self.assertNotIn('_reviewBadge(game.review_score)', self.games_template)

    def test_primary_game_art_uses_source_aware_taller_frames(self):
        self.assertIn('.ql-game-art-cover {', self.base_template)
        self.assertIn('object-fit: cover;', self.base_template)
        self.assertIn('aspect-[3/4]', self.games_template)
        self.assertNotIn('aspect-[16/7]', self.games_template)
        self.assertNotIn('ql-game-art-backdrop', self.games_template)
        self.assertIn('partials/game_hub_card.html', self.hubs_template)
        self.assertIn('ql-game-art-cover', self.hub_card_template)
        self.assertIn('aspect-ratio: 3 / 4;', self.indie_template)
        self.assertNotIn('ih-cover-backdrop', self.indie_template)
        self.assertIn('aspect-[16/9]', self.hosted_template)

    def test_vanilla_and_reforged_discovery_tools_stay_separate(self):
        vanilla = get_discovery_soulslike_games(1245620, 'Elden Ring')
        reforged = get_discovery_soulslike_games(
            1245620, 'Elden Ring Reforged',
        )
        steam_only = get_discovery_soulslike_games(1245620, '')

        self.assertEqual([profile.key for profile in vanilla], ['elden_ring'])
        self.assertEqual([profile.key for profile in reforged], ['err'])
        self.assertEqual([profile.key for profile in steam_only], ['elden_ring'])
