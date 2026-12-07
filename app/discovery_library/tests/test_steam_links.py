from django.test import SimpleTestCase

from app.utils.steam_links import canonical_steam_store_url


class DiscoverySteamLinkTests(SimpleTestCase):
    def test_saved_store_url_keeps_the_app_id_and_drops_metadata(self):
        self.assertEqual(
            canonical_steam_store_url("https://store.steampowered.com/app/123/Game/?l=english#detail"),
            "https://store.steampowered.com/app/123/",
        )

    def test_unknown_destinations_and_missing_app_ids_are_omitted(self):
        for value in (None, "https://example.com/app/123/",
                      "https://store.steampowered.com/", "https://store.steampowered.com/app/0/"):
            with self.subTest(value=value):
                self.assertIsNone(canonical_steam_store_url(value))
