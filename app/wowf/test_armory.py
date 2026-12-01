import json
from unittest.mock import MagicMock, patch

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from . import armory


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
class ArmoryTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)

    @staticmethod
    def response(payload, status=200):
        response = MagicMock()
        response.__enter__.return_value = response
        response.status_code = status
        response.iter_content.return_value = [json.dumps(payload).encode()]
        return response

    @patch.object(armory, "client_credentials", return_value=("test-client", "synthetic-input"))
    @patch.object(armory.requests, "Session")
    def test_forever_snapshot_checks_character_identity_and_caches(self, session_factory, _credentials):
        session = session_factory.return_value.__enter__.return_value
        session.post.return_value = self.response({"access_token": "fixture"})
        portrait = "https://render.worldofwarcraft.com/us/character/example/avatar.jpg"
        replies = {
            "sample-character": {"id": 3, "level": 10, "character_class": {"name": "Paladin"}},
            "character-media": {"character": {"id": 3}, "assets": [
                {"key": "main-raw", "value": "https://example.org/portrait.png"},
                {"key": "avatar", "value": portrait},
            ]},
            "equipment": {"character": {"id": 3}, "equipped_items": [
                {"slot": {"name": "Main Hand", "type": "MAIN_HAND"}, "name": "Example Mace",
                 "quality": {"name": "Common", "type": "COMMON"},
                 "weapon": {"damage": {"display_string": "6 - 11 Damage"}}},
            ]},
            "statistics": {"character": {"id": 3}, "strength": {"effective": 0}, "melee_crit": {"value": 4.312}},
            "mounts": {"_links": {"self": {"href": (
                "https://us.api.blizzard.com/profile/wow/character/sample-character/collections/mounts"
                "?namespace=profile-forever-us"
            )}}, "mounts": [{"mount": {"name": "Example Mount"}}]},
            "pets": {"_links": {"self": {"href": (
                "https://us.api.blizzard.com/profile/wow/character/wrong-character/collections/pets"
                "?namespace=profile-forever-us"
            )}}, "pets": [{"species": {"name": "Wrong Pet"}}]},
            "specializations": {"character": {"id": 4}, "specialization_groups": [
                {"specializations": [{"specialization": {"name": "Wrong character"}}]},
            ]},
        }

        def reply(url, **_kwargs):
            payload = replies.get(url.rsplit("/", 1)[-1])
            return self.response(payload, status=200 if payload else 503)

        session.get.side_effect = reply
        character = {"id": 3, "region": "us", "name": "Sample Character"}
        snapshot = armory.character_snapshot(character)
        self.assertEqual(snapshot["class_name"], "Paladin")
        self.assertEqual(snapshot["portrait"], portrait)
        self.assertEqual(snapshot["gear"][0]["name"], "Example Mace")
        self.assertEqual(snapshot["gear"][0]["details"], ["6 - 11 Damage"])
        self.assertEqual(snapshot["specializations"], [])
        self.assertEqual(snapshot["mounts"], ["Example Mount"])
        self.assertFalse(snapshot["pets_available"])
        self.assertEqual(snapshot["statistics"][0]["values"], [{"label": "Strength", "value": "0"}])
        self.assertEqual(snapshot["statistics"][1]["values"], [{"label": "Melee crit", "value": "4.31%"}])
        self.assertEqual(armory.character_snapshot(character), snapshot)
        base = "https://us.api.blizzard.com/profile/wow/character/sample-character"
        self.assertCountEqual([call.args[0] for call in session.get.call_args_list], [
            base, *(base + suffix for suffix in (
                "/character-media", "/equipment", "/specializations", "/statistics", "/professions",
                "/reputations", "/pvp-summary", "/collections/mounts", "/collections/pets",
            )),
        ])
        for call in session.get.call_args_list:
            self.assertEqual(call.kwargs["params"]["namespace"], "profile-forever-us")
            self.assertFalse(call.kwargs["allow_redirects"])

    @patch.object(armory, "client_credentials", return_value=("test-client", "synthetic-input"))
    @patch.object(armory.requests, "Session")
    def test_mismatched_profile_does_not_fetch_or_show_details(self, session_factory, _credentials):
        session = session_factory.return_value.__enter__.return_value
        session.post.return_value = self.response({"access_token": "fixture"})
        session.get.return_value = self.response({"id": 4, "level": 10})
        self.assertEqual(armory.character_snapshot({"id": 3, "region": "eu", "name": "Sample Character"}), {})
        session.get.assert_called_once()
