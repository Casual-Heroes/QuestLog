from io import BytesIO
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from PIL import Image

from app.questlog_web.game_artwork import (
    cache_igdb_artwork,
    igdb_artwork_cache_url,
    igdb_preferred_portrait_url,
    is_legacy_steam_header_url,
    normalize_game_artwork_url,
    steam_header_url,
    steam_portrait_url,
)
from app.questlog_web.views_game_library import (
    _best_igdb_cover,
    api_igdb_artwork,
)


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
            '/api/game-artwork/igdb/t_cover_big/test.jpg',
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
        expected = '/api/game-artwork/igdb/t_cover_big/cobwn8.jpg'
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
        expected = '/api/game-artwork/igdb/t_cover_big/co29t0.jpg'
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

    def test_igdb_urls_are_mapped_to_a_constrained_local_cache_route(self):
        self.assertEqual(
            igdb_artwork_cache_url(
                'https://images.igdb.com/igdb/image/upload/'
                't_screenshot_big/sc1234.jpg'
            ),
            '/api/game-artwork/igdb/t_screenshot_big/sc1234.jpg',
        )
        self.assertEqual(
            igdb_artwork_cache_url('https://example.com/image.jpg'),
            '',
        )

    def test_igdb_image_bytes_are_downloaded_once_and_reused_locally(self):
        image_bytes = BytesIO()
        Image.new('RGB', (2, 2), '#112233').save(image_bytes, format='JPEG')
        response = Mock(
            status_code=200,
            headers={
                'Content-Type': 'image/jpeg',
                'Content-Length': str(len(image_bytes.getvalue())),
            },
        )
        response.iter_content.return_value = [image_bytes.getvalue()]

        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root, MEDIA_URL='/media/'):
                with patch(
                    'app.questlog_web.game_artwork.requests.get',
                    return_value=response,
                ) as fetch:
                    first = cache_igdb_artwork(
                        't_cover_big', 'co1234', 'jpg'
                    )
                with patch(
                    'app.questlog_web.game_artwork.requests.get'
                ) as second_fetch:
                    second = cache_igdb_artwork(
                        't_cover_big', 'co1234', 'jpg'
                    )

        self.assertEqual(
            first,
            '/media/game_artwork/igdb/t_cover_big/co1234.jpg',
        )
        self.assertEqual(second, first)
        fetch.assert_called_once()
        second_fetch.assert_not_called()

    def test_igdb_cache_stays_inside_configured_media_root(self):
        with tempfile.TemporaryDirectory() as media_root, tempfile.TemporaryDirectory() as elsewhere:
            (Path(media_root) / 'game_artwork').symlink_to(elsewhere, target_is_directory=True)
            with (
                override_settings(MEDIA_ROOT=media_root, MEDIA_URL='/media/'),
                patch('app.questlog_web.game_artwork.requests.get') as fetch,
            ):
                self.assertEqual(cache_igdb_artwork('t_cover_big', 'co1234', 'jpg'), '')
            fetch.assert_not_called()
            self.assertEqual(list(Path(elsewhere).iterdir()), [])

    def test_igdb_cache_route_redirects_to_local_media_immutably(self):
        view = api_igdb_artwork
        while hasattr(view, '__wrapped__'):
            view = view.__wrapped__
        with patch(
            'app.questlog_web.views_game_library.cache_igdb_artwork',
            return_value='/media/game_artwork/igdb/t_cover_big/co1234.jpg',
        ):
            response = view(
                RequestFactory().get(
                    '/api/game-artwork/igdb/t_cover_big/co1234.jpg'
                ),
                't_cover_big',
                'co1234',
                'jpg',
            )

        self.assertEqual(response.status_code, 302)
        self.assertEqual(
            response['Location'],
            '/media/game_artwork/igdb/t_cover_big/co1234.jpg',
        )
        self.assertIn('immutable', response['Cache-Control'])

    def test_failed_igdb_download_uses_a_short_lived_placeholder(self):
        view = api_igdb_artwork
        while hasattr(view, '__wrapped__'):
            view = view.__wrapped__
        with patch(
            'app.questlog_web.views_game_library.cache_igdb_artwork',
            return_value='',
        ):
            response = view(
                RequestFactory().get(
                    '/api/game-artwork/igdb/t_cover_big/missing.jpg'
                ),
                't_cover_big',
                'missing',
                'jpg',
            )

        self.assertIn('game-cover-placeholder.svg', response['Location'])
        self.assertEqual(response['Cache-Control'], 'public, max-age=300')
        self.assertNotIn('immutable', response['Cache-Control'])

    @patch('app.questlog_web.game_artwork.requests.get')
    def test_invalid_igdb_cache_components_never_make_a_request(self, fetch):
        self.assertEqual(
            cache_igdb_artwork('../original', 'co1234', 'svg'),
            '',
        )
        fetch.assert_not_called()

    def test_games_with_a_hub_use_their_local_cover_without_a_search(self):
        for name in ('Elden Ring', 'Elden Ring Vins', 'Elden Ring The Convergence'):
            with self.subTest(name=name):
                cover = igdb_preferred_portrait_url(name)
                self.assertTrue(cover.startswith('/static/questlog_web/hub-covers/'))
                response = self.client.get(
                    '/api/library/cover-fallback/', {'name': name}, secure=True,
                )
                self.assertEqual(response['Location'], cover)
        self.assertIn(
            '/api/library/cover-fallback/',
            igdb_preferred_portrait_url('World of Warcraft'),
        )

    def test_every_hub_cover_is_a_portrait(self):
        from pathlib import Path

        from PIL import Image

        from app.questlog_web.landing_context import build_landing_game_capabilities

        for key, game in build_landing_game_capabilities().items():
            with self.subTest(game=key):
                path = Path(__file__).parent / 'questlog_web' / game['cover_url'].lstrip('/')
                with Image.open(path) as image:
                    self.assertLess(image.width / image.height, 0.76)
