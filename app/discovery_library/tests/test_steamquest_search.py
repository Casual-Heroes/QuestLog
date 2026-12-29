import inspect
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.steam_auth import get_steam_owned_games
from app.questlog_web.steam_auth import SteamAPIError
from app.questlog_web.views_pages import api_steamquest_library


class SteamQuestLibraryTests(SimpleTestCase):
    @patch("app.utils.steam_quota.reserve", new=lambda: None)
    @patch("app.utils.secure_http.requests.get")
    def test_owned_games_omit_entries_without_searchable_app_info(self, get):
        response = MagicMock(status_code=200)
        response.json.return_value = {
            "response": {
                "games": [
                    {
                        "appid": 123,
                        "name": "A Real Game",
                        "playtime_forever": 120,
                        "img_icon_url": "icon",
                    },
                    {"appid": 456, "playtime_forever": 0},
                    {"name": "Missing app id", "playtime_forever": 0},
                ]
            }
        }
        response.raise_for_status.return_value = None
        get.return_value = response

        games = get_steam_owned_games("76561198000000000", "test-key")

        self.assertEqual(len(games), 1)
        self.assertEqual(games[0]["app_id"], 123)
        self.assertEqual(games[0]["name"], "A Real Game")
        self.assertEqual(get.call_args.kwargs["params"]["key"], "test-key")
        self.assertEqual(
            get.call_args.args[0],
            "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/",
        )
        self.assertEqual(
            get.call_args.kwargs["headers"], {"Accept": "application/json"}
        )
        self.assertFalse(get.call_args.kwargs["allow_redirects"])

    @patch("app.utils.steam_quota.reserve", new=lambda: None)
    @patch("app.utils.secure_http.requests.get")
    def test_rejected_credentials_are_structured_without_exposing_secrets(self, get):
        response = MagicMock(status_code=401)
        get.return_value = response

        with self.assertRaises(SteamAPIError) as raised:
            get_steam_owned_games(
                "76561198000000000", "test-key", raise_on_error=True
            )

        self.assertEqual(raised.exception.kind, "credentials_rejected")
        self.assertEqual(raised.exception.status_code, 401)
        self.assertNotIn("test-key", str(raised.exception))
        self.assertNotIn("76561198000000000", str(raised.exception))

    @patch("app.utils.steam_quota.reserve", new=lambda: None)
    @patch("app.utils.secure_http.requests.get")
    def test_rate_limit_is_distinct_from_private_library(self, get):
        response = MagicMock(status_code=429)
        get.return_value = response

        with self.assertRaises(SteamAPIError) as raised:
            get_steam_owned_games(
                "76561198000000000", "test-key", raise_on_error=True
            )

        self.assertEqual(raised.exception.kind, "rate_limited")

    @patch("app.utils.steam_quota.reserve", new=lambda: None)
    @patch("app.utils.secure_http.requests.get")
    def test_empty_owned_games_response_is_reported_as_private(self, get):
        response = MagicMock(status_code=200)
        response.json.return_value = {"response": {}}
        response.raise_for_status.return_value = None
        get.return_value = response

        with self.assertRaises(SteamAPIError) as raised:
            get_steam_owned_games(
                "76561198000000000", "test-key", raise_on_error=True
            )

        self.assertEqual(raised.exception.kind, "library_private")

    @patch("app.utils.steam_quota.reserve", new=lambda: None)
    @patch("app.utils.secure_http.requests.get")
    def test_public_account_with_zero_games_is_not_reported_as_private(self, get):
        response = MagicMock(status_code=200)
        response.json.return_value = {"response": {"game_count": 0}}
        response.raise_for_status.return_value = None
        get.return_value = response

        games = get_steam_owned_games(
            "76561198000000000", "test-key", raise_on_error=True
        )

        self.assertEqual(games, [])

    @patch("django.core.cache.cache.get", return_value=None)
    @patch("app.questlog_web.steam_auth.get_steam_owned_games")
    def test_library_api_reports_verified_private_library(self, get_owned_games, cache_get):
        get_owned_games.side_effect = SteamAPIError("library_private")
        request = RequestFactory().get("/api/steamquest/library/")
        request.web_user = SimpleNamespace(steam_id="76561198000000000")

        response = inspect.unwrap(api_steamquest_library)(request)
        payload = json.loads(response.content)

        self.assertEqual(response.status_code, 403)
        self.assertEqual(payload["error_code"], "library_private")
        self.assertIn("Game details", payload["error"])

    @patch("django.core.cache.cache.get", side_effect=[None, None])
    @patch("app.questlog_web.steam_auth.get_steam_owned_games")
    def test_library_api_reports_rejected_service_key_without_blaming_privacy(
        self, get_owned_games, cache_get
    ):
        get_owned_games.side_effect = SteamAPIError(
            "credentials_rejected", status_code=401
        )
        request = RequestFactory().get("/api/steamquest/library/")
        request.web_user = SimpleNamespace(steam_id="76561198000000000")

        response = inspect.unwrap(api_steamquest_library)(request)
        payload = json.loads(response.content)

        self.assertEqual(response.status_code, 503)
        self.assertEqual(payload["error_code"], "credentials_rejected")
        self.assertNotIn("Public", payload["error"])
        self.assertIn("linked Steam account is okay", payload["error"])
        self.assertEqual(response["Cache-Control"], "private, no-store")
        self.assertEqual(response["Vary"], "Cookie")

    @patch(
        "django.core.cache.cache.get",
        side_effect=[None, [{"app_id": 123, "name": "Cached Game"}]],
    )
    @patch("app.questlog_web.steam_auth.get_steam_owned_games")
    def test_library_api_uses_scoped_stale_cache_during_steam_outage(
        self, get_owned_games, cache_get
    ):
        get_owned_games.side_effect = SteamAPIError("upstream_unavailable")
        request = RequestFactory().get("/api/steamquest/library/")
        request.web_user = SimpleNamespace(steam_id="76561198000000000")

        response = inspect.unwrap(api_steamquest_library)(request)
        payload = json.loads(response.content)

        self.assertEqual(response.status_code, 200)
        self.assertTrue(payload["stale"])
        self.assertEqual(payload["games"][0]["name"], "Cached Game")


class SteamQuestSearchTemplateTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.source = (
            Path(__file__).resolve().parents[1]
            / "templates"
            / "questlog_web"
            / "steamquest.html"
        ).read_text(encoding="utf-8")

    def test_name_search_renders_clickable_owned_game_results(self):
        self.assertIn('id="library-search-results"', self.source)
        self.assertIn("renderLibrarySearchResults(search, filtered)", self.source)
        self.assertIn('data-csp-click="pickFromList(', self.source)

    def test_name_search_is_not_hidden_by_default_playtime_filter(self):
        search_branch = "if (search) return gameName.toLowerCase().includes(search);"
        playtime_branch = "if (playtime === 'unplayed' && hrs >  0)"
        self.assertLess(
            self.source.index(search_branch),
            self.source.index(playtime_branch),
        )

    def test_missing_game_names_cannot_break_search(self):
        self.assertIn("const gameName = String(g.name || '').trim();", self.source)

    def test_loaded_library_reveals_an_explicit_search_action(self):
        self.assertIn('id="spin-area" class="hidden"', self.source)
        self.assertIn("classList.remove('hidden');", self.source)
        self.assertIn('id="spin-btn"', self.source)
        self.assertIn("viewMode === 'list' ? 'Show 10 Games'", self.source)
        self.assertNotIn('id="spin-area" data-csp-style-', self.source)

    def test_enter_runs_the_selected_search_mode(self):
        self.assertIn("addEventListener('keydown', event =>", self.source)
        self.assertIn("if (event.key !== 'Enter') return;", self.source)
        self.assertIn('event.preventDefault();\n    spin();', self.source)


class SteamConnectionStatusTemplateTests(SimpleTestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        app_root = Path(__file__).resolve().parents[2]
        cls.profile_source = (
            app_root
            / "communities_social"
            / "templates"
            / "questlog_web"
            / "profile.html"
        ).read_text(encoding="utf-8")
        cls.card_source = (
            app_root
            / "communities_social"
            / "templates"
            / "questlog_web"
            / "partials"
            / "connected_account_card.html"
        ).read_text(encoding="utf-8")
        cls.card_styles_source = (
            app_root
            / "communities_social"
            / "templates"
            / "questlog_web"
            / "partials"
            / "connected_account_styles.html"
        ).read_text(encoding="utf-8")

    def test_library_warning_displays_the_api_error(self):
        self.assertIn("message.textContent = result?.error", self.profile_source)
        self.assertIn("updateSteamLibraryWarning(libWarning, d)", self.profile_source)
        self.assertIn("data-steam-library-warning-text", self.card_source)
        self.assertNotIn("Your Steam game details appear private", self.card_source)
        self.assertIn(".ql-steam-warning.hidden{display:none}", self.card_styles_source)
