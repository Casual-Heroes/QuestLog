from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.conf import settings
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from app.questlog_web.hub_access import _default_policy

from . import battlenet, character_views


@override_settings(SESSION_ENGINE="django.contrib.sessions.backends.cache")
class BattleNetLinkTests(SimpleTestCase):
    def setUp(self):
        super().setUp()
        policy = patch("app.questlog_web.hub_access.load_hub_access_policy", return_value=_default_policy())
        policy.start()
        self.addCleanup(policy.stop)
        self.user = SimpleNamespace(id=42, username="test-player", is_vip=True)
        for target in ("app.questlog_web.helpers.get_web_user", "app.wowf.character_views.get_web_user"):
            patcher = patch(target, return_value=self.user)
            patcher.start()
            self.addCleanup(patcher.stop)
        for target, value in (
            ("app.questlog_web.legacy_rewards.post_character_limit", 500),
            ("app.questlog_web.helpers.award_hero_points", None),
            ("app.questlog_web.helpers._apply_cached_web_user_navigation", True),
        ):
            patcher = patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    @patch.object(battlenet, "client_credentials", return_value=("test-client", "synthetic-input"))
    @patch.object(battlenet, "read_characters", return_value=[
        {"id": 3, "name": "Sample Character", "level": 24, "class_name": "Shaman"},
    ])
    @patch("app.wowf.hub_views.foreverdb.search_quests", return_value=None)
    def test_connect_select_and_disconnect(self, _foreverdb, read, _credentials):
        start = self.client.post(reverse("questlog_wow_character_connect"), {"region": "eu"}, secure=True)
        self.assertContains(start, "Continue to Battle.net")
        self.assertContains(start, "window.location.assign(")
        self.assertNotIn("Location", start.headers)
        self.assertEqual(start["Referrer-Policy"], "no-referrer")
        policy = next(directive.split()[1:] for directive in start["Content-Security-Policy"].split(";")
                      if directive.strip().startswith("form-action "))
        self.assertCountEqual(policy, settings.CSP_FORM_ACTION)
        url = urlsplit(start.context["authorization_url"])
        self.assertEqual((url.scheme, url.netloc, url.path), ("https", "oauth.battle.net", "/authorize"))
        query = parse_qs(url.query)
        self.assertEqual(query["scope"], ["wow.profile"])
        self.assertEqual(query["redirect_uri"], [battlenet.CALLBACK_URL])
        path = reverse("questlog_wow_character_callback")
        self.assertEqual(urlsplit(battlenet.CALLBACK_URL).path, path)
        self.client.get(path, {"state": "wrong", "code": "fixture"}, secure=True)
        read.assert_not_called()
        response = self.client.get(path, {"state": query["state"][0], "code": "fixture"}, secure=True)
        self.assertEqual(response.url, reverse("questlog_wow_forever") + "#battle-net")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        read.assert_called_once_with(("test-client", "synthetic-input"), "fixture", "eu")
        self.client.get(path, {"state": query["state"][0], "code": "fixture"}, secure=True)
        self.assertEqual(read.call_count, 1)
        choices = self.client.session[character_views.CHOICES_KEY]["characters"]
        hub = self.client.get(reverse("questlog_wow_forever"), secure=True)
        self.assertContains(hub, "Sample Character")
        self.assertContains(hub, reverse("questlog_wow_character_select"))
        reject = self.client.post(reverse("questlog_wow_character_select"), {"character": "unlisted"}, secure=True)
        self.assertEqual(reject.status_code, 400)
        selection = self.client.post(reverse("questlog_wow_character_select"), {"character": next(iter(choices))}, secure=True)
        self.assertEqual(selection.url, reverse("questlog_wow_forever") + "#battle-net")
        self.assertEqual(self.client.session[character_views.CHARACTER_KEY]["name"], "Sample Character")
        self.assertNotIn(character_views.CHOICES_KEY, self.client.session)
        for route in ("questlog_wow_forever", "questlog_wow_quests", "questlog_wow_alfador"):
            page = self.client.get(reverse(route), secure=True)
            self.assertContains(page, "Sample Character")
            self.assertContains(page, "View My Character")
        with patch.object(character_views.armory, "character_snapshot", return_value={}) as armory:
            detail = self.client.get(reverse("questlog_wow_character"), secure=True)
        armory.assert_called_once_with(self.client.session[character_views.CHARACTER_KEY])
        self.assertContains(detail, "Blizzard’s Armory profile is currently unavailable.")
        self.assertContains(detail, "Level 24")
        self.assertContains(detail, "Shaman")
        self.assertContains(detail, "https://worldofwarcraft.blizzard.com/en-us/forever/eu/armory/character/sample-character")
        self.assertContains(detail, "Manage Battle.net connection")
        disconnect = self.client.post(reverse("questlog_wow_character_disconnect"), secure=True)
        self.assertEqual(disconnect.url, reverse("questlog_wow_forever") + "#battle-net")
        self.assertNotIn(character_views.CHARACTER_KEY, self.client.session)

    def test_character_page_uses_armory_details_and_allows_blizzard_portrait(self):
        session = self.client.session
        session[character_views.CHARACTER_KEY] = {
            "owner": self.user.id, "region": "us", "id": 3, "name": "Sample Character",
        }
        session.save()
        portrait = "https://render.worldofwarcraft.com/us/character/example/main-raw.png"
        with patch.object(character_views.armory, "character_snapshot", return_value={
            "level": 10, "class_name": "Paladin", "portrait": portrait,
            "gear": [{"slot": "Main Hand", "name": "Example Mace"}],
            "specializations": [{"name": "Protection", "points": 1, "talents": [
                {"name": "Redoubt", "rank": 1, "description": "Increases block chance."},
            ]}],
            "statistics": [{"title": "Attributes", "values": [{"label": "Strength", "value": "33"}]}],
            "professions": [{"name": "Mining", "category": "Primary", "tiers": [
                {"name": "Mining", "skill": 15, "maximum": 75, "recipes": ["Smelt Copper"]},
            ]}],
            "pvp": {"kills": 0, "rank": 0},
        }) as snapshot:
            detail = self.client.get(reverse("questlog_wow_character"), secure=True)
            self.client.get(reverse("questlog_wow_forever"), secure=True)
        snapshot.assert_called_once()
        for value in ("Level 10", "Paladin", portrait, "Example Mace", "Protection", "Redoubt",
                      "Strength", "Smelt Copper", "<progress", "Honorable kills", ">0</dd>", "View on Blizzard Armory"):
            self.assertContains(detail, value)
        self.assertIn(
            character_views.armory.RENDER_ORIGIN,
            next(directive.split()[1:] for directive in detail["Content-Security-Policy"].split(";")
                 if directive.strip().startswith("img-src ")),
        )

    @patch.object(character_views, "get_web_user", return_value=None)
    def test_guest_callback_drops_query_before_login(self, _user):
        response = self.client.get(reverse("questlog_wow_character_callback"), {"code": "fixture"}, secure=True)
        self.assertEqual(response.url, reverse("questlog_web_login"))
        self.assertEqual(response["Referrer-Policy"], "no-referrer")

    @patch.object(battlenet, "client_credentials", return_value=("test-client", "synthetic-input"))
    @patch.object(battlenet, "read_characters", return_value=[{"id": 8, "name": "First Character"}])
    @patch.object(character_views.armory, "character_snapshot", return_value={})
    def test_regular_member_can_connect_and_select_from_public_page(self, fetch_profile, _read, _credentials):
        self.user.is_vip = False
        page = reverse("questlog_wow_character")
        landing = self.client.get(page, secure=True)
        self.assertContains(landing, "Connect Battle.net")
        self.assertContains(landing, "Example profile")
        start = self.client.post(reverse("questlog_wow_character_connect"), {
            "region": "us", "entry": character_views.CHARACTER_ENTRY,
        }, secure=True)
        state = parse_qs(urlsplit(start.context["authorization_url"]).query)["state"][0]
        callback = self.client.get(reverse("questlog_wow_character_callback"), {
            "state": state, "code": "fixture",
        }, secure=True)
        self.assertEqual(callback.url, page + "#battle-net")
        picker = self.client.get(callback.url.split("#")[0], secure=True)
        self.assertContains(picker, "First Character")
        self.assertContains(picker, "Use this character")
        choice = next(iter(self.client.session[character_views.CHOICES_KEY]["characters"]))
        selection = self.client.post(reverse("questlog_wow_character_select"), {"character": choice}, secure=True)
        self.assertEqual(selection.url, page)
        profile = self.client.get(page, secure=True)
        self.assertContains(profile, "First Character")
        self.assertNotContains(profile, "Example profile")
        fetch_profile.assert_called_once()

    def test_public_landing_ignores_another_accounts_session_selection(self):
        page = reverse("questlog_wow_character")
        session = self.client.session
        session[character_views.CHARACTER_KEY] = {
            "owner": self.user.id + 1, "region": "us", "id": 40, "name": "Other Character",
        }
        session.save()
        with patch("app.questlog_web.helpers.get_web_user", return_value=None), \
                patch.object(character_views.armory, "character_snapshot") as fetch_profile:
            detail = self.client.get(page, secure=True)
            mutation = self.client.post(reverse("questlog_wow_character_disconnect"), secure=True)
        self.assertContains(detail, "Example profile")
        for route in ("questlog_web_register", "questlog_web_login"):
            self.assertContains(detail, f'href="{reverse(route)}?next={page}"')
        self.assertNotContains(detail, "Other Character")
        self.assertNotContains(detail, reverse("questlog_wow_character_disconnect"))
        self.assertIn("private", detail.headers["Cache-Control"])
        self.assertEqual(mutation.status_code, 302)
        self.assertIn(character_views.CHARACTER_KEY, self.client.session)
        fetch_profile.assert_not_called()

    def test_only_forever_characters_are_projected(self):
        result = battlenet._project_characters({"wow_accounts": [{"characters": [
            {"id": 1, "name": "One"},
            {"id": 2, "name": "Two", "surname": "Forever", "unused": "ignored",
             "level": 24, "playable_class": {"name": "Shaman"}, "playable_race": {"name": "Orc"},
             "faction": {"name": "Horde"}},
            {"id": 2, "name": "Two", "surname": "Forever"},
        ]}]})
        self.assertEqual(result, [{"id": 2, "name": "Two Forever", "level": 24,
                                   "class_name": "Shaman", "race": "Orc", "faction": "Horde"}])
