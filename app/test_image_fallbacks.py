from pathlib import Path

from django.test import SimpleTestCase
from django.template.loader import render_to_string


class ImageFallbackTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        app_root = Path(__file__).resolve().parent / 'questlog_web'
        cls.bindings = (
            app_root / 'static' / 'questlog_web' / 'csp_event_bindings.js'
        ).read_text(encoding='utf-8')

    def test_global_image_error_handler_hides_exhausted_images(self):
        self.assertIn(
            "if (event.target instanceof HTMLImageElement) {\n"
            "        event.target.classList.add('hidden');\n"
            "      }",
            self.bindings,
        )
        self.assertLess(
            self.bindings.index('if (event.target.dataset.imageFallback'),
            self.bindings.rindex(
                'if (event.target instanceof HTMLImageElement) {'
            ),
        )

    def test_steam_artwork_fallbacks_do_not_repeat_the_same_url(self):
        self.assertIn(
            'https://shared.akamai.steamstatic.com/store_item_assets/steam/',
            self.bindings,
        )
        self.assertEqual(
            self.bindings.count(
                '`https://shared.steamstatic.com/store_item_assets/steam/apps/'
                '${appId}/library_600x900.jpg`'
            ),
            1,
        )

    def test_new_player_broken_avatar_keeps_initials_fallback(self):
        html = render_to_string(
            'questlog_web/partials/member_people_suggestions.html',
            {
                'member_people': {
                    'featured_gamers': [],
                    'self_preview': None,
                    'newcomers': [{
                        'id': 7,
                        'username': 'fade',
                        'display_name': 'fade',
                        'avatar_url': 'https://example.invalid/avatar.png',
                    }],
                },
            },
        )

        self.assertIn('>FA</span>', html)
        self.assertIn('data-hide-on-error', html)
        self.assertIn('https://example.invalid/avatar.png', html)
        self.assertNotIn('onerror=', html)

    def test_spotlight_avatar_and_banner_fail_cleanly(self):
        html = render_to_string(
            'questlog_web/partials/member_gamer_spotlight.html',
            {
                'member': {
                    'username': 'wanderer',
                    'display_name': 'Wanderer',
                    'avatar_url': 'https://example.invalid/avatar.png',
                    'banner_url': 'https://example.invalid/banner.png',
                    'is_live': False,
                    'level': 1,
                    'follower_count': 0,
                },
                'is_self_preview': True,
            },
        )

        self.assertIn('>WA</span>', html)
        self.assertEqual(html.count('data-hide-on-error'), 2)
        self.assertNotIn('onerror=', html)

    def test_feed_images_open_in_lightbox_without_cropping(self):
        post_card = (
            Path(__file__).resolve().parent
            / 'communities_social' / 'templates' / 'questlog_web'
            / 'partials' / 'post_card.html'
        ).read_text(encoding='utf-8')
        render_images = post_card.split(
            'function renderImages(images) {', 1
        )[1].split('// formatContent is defined', 1)[0]

        self.assertIn('data-lightbox-src=', render_images)
        self.assertIn(
            'data-csp-click="openLightbox(this.dataset.lightboxSrc)"',
            render_images,
        )
        self.assertIn('object-contain', render_images)
        self.assertNotIn('object-cover', render_images)
        self.assertNotIn('data-open-url=', render_images)

    def test_community_wall_images_open_in_lightbox_without_cropping(self):
        community_detail = (
            Path(__file__).resolve().parent
            / 'communities_social' / 'templates' / 'questlog_web'
            / 'community_detail.html'
        ).read_text(encoding='utf-8')
        render_wall_content = community_detail.split(
            'function renderWallContent(p) {', 1
        )[1].split('// Per-reply composer state', 1)[0]

        self.assertIn(
            'const previewSource = image.thumbnail_url || fullSource;',
            render_wall_content,
        )
        self.assertEqual(render_wall_content.count('data-lightbox-src='), 2)
        self.assertEqual(
            render_wall_content.count(
                'data-csp-click="openLightbox(this.dataset.lightboxSrc)"'
            ),
            2,
        )
        self.assertIn('object-contain', render_wall_content)
        self.assertNotIn('object-cover', render_wall_content)

    def test_lightbox_image_is_restored_after_global_image_error_handling(self):
        base_web = (
            Path(__file__).resolve().parent
            / 'questlog_web' / 'templates' / 'questlog_web'
            / 'base_web.html'
        ).read_text(encoding='utf-8')
        lightbox = base_web.split('<!-- Global lightbox -->', 1)[1].split(
            '<script nonce="{{ request.csp_nonce }}">', 2
        )[0:2]
        lightbox_source = ''.join(lightbox)

        self.assertIn('image.classList.remove(\'hidden\');', lightbox_source)
        self.assertIn("image.src = mediaUrl.href;", lightbox_source)
        self.assertIn("removeAttribute('src')", lightbox_source)
        self.assertNotIn('id="ql-lightbox-img" src=""', lightbox_source)
