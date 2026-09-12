from types import SimpleNamespace

from django.test import SimpleTestCase

from app.questlog_web.game_artwork import (
    igdb_preferred_portrait_url,
    is_legacy_steam_header_url,
    normalize_game_artwork_url,
    steam_header_url,
    steam_portrait_url,
)
from app.questlog_web.views_game_library import _best_igdb_cover


class GameArtworkTests(SimpleTestCase):
    def test_exact_igdb_title_wins_over_a_similarly_named_edition(self):
        results = [
            SimpleNamespace(
                name='Darksiders II Deathinitive Edition',
                cover_url='https://images.igdb.com/wrong.jpg',
                steam_id=388410,
            ),
            SimpleNamespace(
                name='Darksiders',
                cover_url='https://images.igdb.com/right.jpg',
                steam_id=50620,
            ),
        ]

        self.assertEqual(
            _best_igdb_cover(results, 'Darksiders', 50620).cover_url,
            'https://images.igdb.com/right.jpg',
        )

    def test_discover_prefers_igdb_and_resolves_steam_art_by_game_name(self):
        igdb = 'https://images.igdb.com/igdb/image/upload/t_cover_big/test.jpg'
        self.assertEqual(
            igdb_preferred_portrait_url('Remnant II', igdb, 1282100),
            igdb,
        )
        self.assertEqual(
            igdb_preferred_portrait_url(
                'Darksiders',
                'https://shared.steamstatic.com/store_item_assets/steam/apps/1/library_600x900.jpg',
                1,
            ),
            '/api/library/cover-fallback/?name=Darksiders&sid=1',
        )

    def test_windrose_uses_current_igdb_art_instead_of_stale_crosswind_art(self):
        expected = (
            'https://images.igdb.com/igdb/image/upload/'
            't_cover_big/cobwn8.jpg'
        )
        stale_steam_cover = (
            'https://shared.steamstatic.com/store_item_assets/steam/apps/'
            '3041230/library_600x900.jpg'
        )
        self.assertEqual(steam_portrait_url(3041230), expected)
        self.assertEqual(
            normalize_game_artwork_url(stale_steam_cover, 3041230),
            expected,
        )

    def test_darksiders_replaces_the_old_darkside_detective_igdb_cover(self):
        expected = (
            'https://images.igdb.com/igdb/image/upload/'
            't_cover_big/co29t0.jpg'
        )
        wrong_backfill = (
            'https://images.igdb.com/igdb/image/upload/'
            't_cover_big/co5pao.jpg'
        )
        self.assertEqual(steam_portrait_url(50620), expected)
        self.assertEqual(
            normalize_game_artwork_url(wrong_backfill, 50620),
            expected,
        )

    def test_windrose_override_does_not_replace_landscape_art(self):
        current_header = (
            'https://shared.akamai.steamstatic.com/store_item_assets/steam/'
            'apps/3041230/current-content-version/header.jpg?t=123'
        )
        self.assertEqual(
            normalize_game_artwork_url(
                current_header,
                3041230,
                landscape=True,
            ),
            current_header,
        )

    def test_steam_header_fallback_uses_current_asset_namespace(self):
        self.assertEqual(
            steam_header_url(1623730),
            'https://shared.steamstatic.com/store_item_assets/steam/apps/'
            '1623730/header.jpg',
        )

    def test_legacy_unversioned_header_is_replaced(self):
        legacy = (
            'https://cdn.cloudflare.steamstatic.com/steam/apps/'
            '1623730/header.jpg'
        )
        self.assertTrue(is_legacy_steam_header_url(legacy))
        self.assertEqual(
            normalize_game_artwork_url(
                legacy,
                1623730,
                landscape=True,
            ),
            steam_header_url(1623730),
        )

    def test_content_versioned_store_header_is_preserved(self):
        current = (
            'https://shared.akamai.steamstatic.com/store_item_assets/steam/'
            'apps/1623730/current-content-version/header.jpg?t=123'
        )
        self.assertFalse(is_legacy_steam_header_url(current))
        self.assertEqual(
            normalize_game_artwork_url(
                current,
                1623730,
                landscape=True,
            ),
            current,
        )
