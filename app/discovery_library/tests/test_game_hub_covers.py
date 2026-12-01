from html.parser import HTMLParser
from pathlib import Path
from unittest.mock import patch
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.staticfiles import finders
from django.test import SimpleTestCase
from django.urls import reverse
from PIL import Image
from app.questlog_web.hub_access import _default_policy


class HubCovers(HTMLParser):
    def __init__(self):
        super().__init__()
        self.images = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == 'img' and 'data-hub-cover' in attrs:
            self.images.append(attrs)


class GameHubCoverTests(SimpleTestCase):
    def test_every_curated_and_planned_card_uses_packaged_art(self):
        crimson = None
        for sort in ('az', 'za'):
            with patch('app.questlog_web.hub_access.load_hub_access_policy', side_effect=_default_policy):
                response = self.client.get(reverse('questlog_web_game_hubs'), {'sort': sort}, secure=True)
            self.assertEqual(response.status_code, 200)
            parser = HubCovers()
            parser.feed(response.content.decode())
            hubs = response.context['game_hubs'] + list(response.context['planned_game_hubs'])
            self.assertEqual(len(parser.images), len(hubs))
            self.assertCountEqual([image['src'] for image in parser.images],
                                  [hub['cover_url'] for hub in hubs])
            for attrs in parser.images:
                relative = self.local_static_asset(attrs['src'])
                self.local_static_asset(attrs['data-image-fallback'])
                with Image.open(relative) as image:
                    image.verify()
                if attrs.get('alt') == 'Crimson Desert cover':
                    crimson = relative
        self.assertIsNotNone(crimson)
        self.assertTrue(Path(crimson).name.startswith('crimson-desert.'))

    def local_static_asset(self, url):
        parts = urlsplit(url)
        self.assertFalse(parts.scheme or parts.netloc or parts.query)
        self.assertTrue(parts.path.startswith(settings.STATIC_URL))
        path = finders.find(parts.path.removeprefix(settings.STATIC_URL))
        self.assertIsNotNone(path, url)
        return path
