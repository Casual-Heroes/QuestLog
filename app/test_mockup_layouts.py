from pathlib import Path

from django.test import SimpleTestCase

from app.questlog_web.game_artwork import normalize_game_artwork_url

ROOT = Path(__file__).resolve().parent


class EmptyCoverFallbackTests(SimpleTestCase):
    def test_game_without_a_stored_cover_uses_the_local_one(self):
        url = normalize_game_artwork_url(None, name='World of Warcraft: Forever')
        self.assertIn('wow-forever', url)

    def test_stored_cover_is_kept(self):
        stored = 'https://images.igdb.com/igdb/image/upload/t_cover_big/co29t0.jpg'
        url = normalize_game_artwork_url(stored, name='World of Warcraft: Forever')
        self.assertIn('co29t0', url)

    def test_unknown_game_without_a_cover_stays_empty(self):
        self.assertFalse(normalize_game_artwork_url(None, name='A Game Nobody Made'))


class ProfileLayoutTests(SimpleTestCase):
    def test_every_profile_color_lives_in_the_blue_window(self):
        source = (ROOT / 'communities_social/templates/questlog_web/profile.html').read_text()
        window = source[source.index('ql-profile-colors'):source.index('<!-- /edit -->')]
        for key in ('accent', 'secondary', 'page_background', 'surface', 'text', 'muted',
                    'avatar_border', 'avatar_glow', 'avatar_background'):
            self.assertEqual(source.count(f'data-profile-style="{key}"'), 1)
            self.assertIn(f'data-profile-style="{key}"', window)
