from types import SimpleNamespace
from unittest.mock import patch
from html.parser import HTMLParser

from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve, reverse

from app.alfador_ai.protocol import Denied
from app.questlog_web.hub_access import (
    ACCESS_VIP_STAFF,
    HubAccessMiddleware,
    _normalized_policy,
    access_catalog_for_admin,
    resolve_hub_access_target,
)


class MMOHubTests(SimpleTestCase):
    def setUp(self):
        super().setUp()
        self.policy = _normalized_policy({
            "hubs": {"ffxiv": {"mode": "public", "pages": {"journeys": "vip_staff"}}},
        })
        for module in ("app.questlog_web.hub_access", "app.wowf.hub_views"):
            patcher = patch(f"{module}.load_hub_access_policy", return_value=self.policy)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_hub_links_existing_ffxiv_and_locked_wow(self):
        response = self.client.get(reverse("questlog_mmo_hub"), secure=True)
        self.assertTemplateUsed(response, "questlog_web/soulslike_game_home.html")
        self.assertTemplateUsed(response, "questlog_web/partials/game_hub_card.html")
        self.assertContains(response, reverse("ffxiv_tools"))
        self.assertContains(response, reverse("questlog_wow_forever"))
        self.assertContains(response, "VIP or Staff Access")
        self.assertContains(response, "/static/questlog_web/hub-covers/wow-forever.")
        self.assertContains(response, "/api/game-artwork/igdb/t_cover_big/cobl9m.jpg")
        self.assertNotContains(response, "mmo-hub.css")

    def test_wow_layout_uses_shared_game_home_without_soulslike_links(self):
        self.policy["hubs"]["mmo"]["pages"]["wow_forever"] = "public"
        with patch("app.wowf.hub_views.load_quest_source") as load_quests:
            response = self.client.get(reverse("questlog_wow_forever"), secure=True)
        load_quests.assert_not_called()
        self.assertTemplateUsed(response, "questlog_web/soulslike_game_home.html")
        self.assertContains(response, "sl-world-hero")
        for route in ("questlog_wow_alfador", "questlog_wow_quests"):
            self.assertContains(response, f'href="{reverse(route)}"')
        self.assertNotContains(response, 'href="#alfador-wow"')
        self.assertNotContains(response, 'href="#quests"')
        self.assertNotContains(response, "Connect your quest journal")
        self.assertNotContains(response, "The Troll Cave")
        self.assertNotContains(response, "Alfador is your gaming companion.")
        self.assertContains(response, "Planned")
        self.assertNotContains(response, "Start a Journey")
        self.assertNotContains(response, "mmo-hub.css")

    def test_directory_renders_wow_and_ffxiv_as_standard_game_cards(self):
        response = self.client.get(reverse("questlog_web_game_hubs"), secure=True)
        self.assertContains(response, "WoW Forever cover")
        self.assertContains(response, "Final Fantasy XIV cover")
        self.assertContains(response, "VIP or Staff Access")
        self.assertContains(response, "Quest Database")
        self.assertContains(response, "Manual Journeys")
        self.assertNotContains(response, "VIP Preview")
        self.assertNotContains(response, "Vins Private Preview")
        self.assertNotContains(response, "Reference preview")
        self.assertContains(response, "/static/questlog_web/hub-covers/wow-forever.")
        self.assertNotContains(response, "WoW Forever and Final Fantasy XIV")
        self.assertContains(response, '<span>MMO Hub</span>', count=1, html=True)

    def test_directory_sorts_every_registered_hub_by_name(self):
        class CoverOrder(HTMLParser):
            def __init__(self):
                super().__init__()
                self.names = []

            def handle_starttag(self, tag, attrs):
                alt = dict(attrs).get("alt", "")
                if tag == "img" and alt.endswith(" cover"):
                    self.names.append(alt.removesuffix(" cover"))

        for direction in ("az", "za", "unknown"):
            with self.subTest(direction=direction):
                response = self.client.get(reverse("questlog_web_game_hubs"), {"sort": direction}, secure=True)
                cards = CoverOrder()
                cards.feed(response.content.decode())
                names = [hub["name"] for hub in response.context["game_hubs"]]
                self.assertEqual(cards.names, sorted(names, reverse=direction == "za"))

    def test_wow_is_locked_in_admin_for_existing_policies(self):
        catalog = {hub["key"]: hub for hub in access_catalog_for_admin(policy=self.policy)}
        wow = next(page for page in catalog["mmo"]["pages"] if page["key"] == "wow_forever")
        self.assertEqual(wow["effective_mode"], ACCESS_VIP_STAFF)
        self.assertFalse(wow["is_landing"])
        self.assertEqual(resolve_hub_access_target("/ffxiv/tools/journeys/"), ("ffxiv", "journeys"))
        self.assertEqual(resolve_hub_access_target(reverse("questlog_wow_forever")), ("mmo", "wow_forever"))

    def test_locked_wow_route_blocks_guest_and_regular_member(self):
        middleware = HubAccessMiddleware(lambda request: None)
        for route in ("questlog_wow_forever", "questlog_wow_alfador", "questlog_wow_quests"):
            with self.subTest(route=route):
                path = reverse(route)
                with patch("app.questlog_web.helpers.get_web_user", return_value=None):
                    response = self.client.get(path, secure=True)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.headers["Location"].split("?")[0], reverse("questlog_web_login"))
                request = RequestFactory().get(path, HTTP_ACCEPT="application/json")
                match = resolve(path)
                for vip, status in ((False, 403), (True, None)):
                    with patch("app.questlog_web.helpers.get_web_user", return_value=SimpleNamespace(is_vip=vip)):
                        result = middleware.process_view(request, match.func, match.args, match.kwargs)
                    self.assertEqual(result.status_code if result else None, status)

    def test_alfador_page_shows_companion_intro(self):
        self.policy["hubs"]["mmo"]["pages"]["wow_forever"] = "public"
        response = self.client.get(reverse("questlog_wow_alfador"), secure=True)
        self.assertContains(response, "<h1", count=1)
        self.assertContains(response, "Alfador-WoW | WoW Forever | QuestLog")
        self.assertContains(response,
            "Alfador is your gaming companion. He can guide you, look up game info, explain quests, "
            "help you put together a build, and review your gear and talents. He’ll poke fun at you "
            "when you die and keep you company through those late-night solo grinds."
        )
        self.assertContains(response, "Connect your quest journal")
        self.assertNotContains(response, "The Troll Cave")

    @patch("app.wowf.hub_views.foreverdb.search_quests", return_value=None)
    def test_quest_search_uses_pinned_source_and_handles_unavailability(self, _foreverdb):
        self.policy["hubs"]["mmo"]["pages"]["wow_forever"] = "public"
        path = reverse("questlog_wow_quests")
        response = self.client.get(path, {"q": " 182 "}, secure=True)
        self.assertContains(response, "Quests | WoW Forever | QuestLog")
        self.assertContains(response, f'action="{path}"')
        self.assertContains(response, "The Troll Cave")
        self.assertNotContains(response, "The Boar Hunter")
        self.assertNotContains(response, "Connect your quest journal")
        self.assertContains(self.client.get(path, {"q": "boar"}, secure=True), "The Boar Hunter")
        with patch("app.wowf.hub_views.load_quest_source", side_effect=Denied("release_changed")):
            self.assertContains(self.client.get(path, secure=True), "The quest reference is currently unavailable.")

    @patch("app.wowf.hub_views.foreverdb.search_quests")
    def test_foreverdb_quest_results_show_source_build_and_next_page(self, lookup):
        self.policy["hubs"]["mmo"]["pages"]["wow_forever"] = "public"
        lookup.return_value = {
            "quests": [{"quest_id": 8, "name": "Sample quest", "zone_name": "Dun Morogh",
                        "quest_level": 5, "minimum_level": None, "known_in_forever": False}],
            "build": "1.60.1.71037", "has_next": True,
        }
        response = self.client.get(reverse("questlog_wow_quests"), {"q": "sample", "page": 2}, secure=True)
        lookup.assert_called_once_with("sample", 2)
        for label in ("Sample quest", "Unknown", "Forever availability unconfirmed",
                      "Data from ForeverDB.net", "Build 1.60.1.71037", "Next page"):
            self.assertContains(response, label)
        self.assertNotContains(response, "Coldridge Valley preview")
