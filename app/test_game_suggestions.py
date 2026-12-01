import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase, override_settings

from app.views import api_gamesuggest
from app.fluxer_guild.webhooks import notify_game_suggestion


@override_settings(CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}})
class GameSuggestionEndpointTests(SimpleTestCase):
    def setUp(self):
        from django.core.cache import cache

        cache.clear()
        self.factory = RequestFactory()
        self.user = SimpleNamespace(id=42, username="PlayerOne")
        self.endpoint = api_gamesuggest.__wrapped__

    def _request(self, payload):
        return self.factory.post(
            "/api/gamesuggest/",
            data=json.dumps(payload),
            content_type="application/json",
        )

    def _session(self, *, existing=None):
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = existing
        manager = MagicMock()
        manager.__enter__.return_value = db
        manager.__exit__.return_value = False
        return manager, db

    def test_records_before_best_effort_broadcast(self):
        manager, db = self._session()
        payload = {
            "game_tag_name": "A Good Game",
            "game_tag_steam_id": "12345",
            "whySupport": "It fits the community.",
        }
        with (
            patch("app.questlog_web.helpers.get_web_user", return_value=self.user),
            patch("app.db.get_db_session", return_value=manager),
            patch(
                "app.fluxer_guild.webhooks.notify_game_suggestion",
                return_value=False,
            ) as notify,
        ):
            response = self.endpoint(self._request(payload))

        body = json.loads(response.content)
        self.assertEqual(response.status_code, 200)
        self.assertTrue(body["recorded"])
        self.assertFalse(body["broadcast_queued"])
        db.commit.assert_called_once()
        saved = db.add.call_args.args[0]
        self.assertEqual(saved.game_name, "A Good Game")
        self.assertEqual(saved.suggested_by, 42)
        self.assertEqual(saved.steam_url, "https://store.steampowered.com/app/12345/")
        notify.assert_called_once()

    def test_rejects_duplicate_pending_suggestion(self):
        manager, db = self._session(existing=object())
        with (
            patch("app.questlog_web.helpers.get_web_user", return_value=self.user),
            patch("app.db.get_db_session", return_value=manager),
            patch("app.fluxer_guild.webhooks.notify_game_suggestion") as notify,
        ):
            response = self.endpoint(self._request({
                "game_tag_name": "Same Game",
                "game_tag_steam_id": 10,
                "whySupport": "Already sent",
            }))

        self.assertEqual(response.status_code, 400)
        db.add.assert_not_called()
        db.commit.assert_not_called()
        notify.assert_not_called()

    def test_rejects_non_object_json_without_500(self):
        request = self.factory.post(
            "/api/gamesuggest/", data='["not", "an", "object"]',
            content_type="application/json",
        )
        with patch(
            "app.questlog_web.helpers.get_web_user", return_value=self.user,
        ):
            response = self.endpoint(request)
        self.assertEqual(response.status_code, 400)

    def test_rejects_null_required_text_and_invalid_steam_id(self):
        with patch(
            "app.questlog_web.helpers.get_web_user", return_value=self.user,
        ):
            null_response = self.endpoint(self._request({
                "game_tag_name": None,
                "whySupport": "Reason",
            }))
            id_response = self.endpoint(self._request({
                "game_tag_name": "Game",
                "game_tag_steam_id": -1,
                "whySupport": "Reason",
            }))
        self.assertEqual(null_response.status_code, 400)
        self.assertEqual(id_response.status_code, 400)

    def test_rejects_unauthenticated_request_before_database_access(self):
        with (
            patch("app.questlog_web.helpers.get_web_user", return_value=None),
            patch("app.db.get_db_session") as get_session,
            patch("app.fluxer_guild.webhooks.notify_game_suggestion") as notify,
        ):
            response = self.endpoint(self._request({
                "game_tag_name": "A Good Game",
                "whySupport": "It fits the community.",
            }))

        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            json.loads(response.content),
            {"error": "Login required"},
        )
        get_session.assert_not_called()
        notify.assert_not_called()

    def test_database_failure_returns_503_without_notification(self):
        manager = MagicMock()
        manager.__enter__.side_effect = RuntimeError("database unavailable")

        with (
            patch("app.questlog_web.helpers.get_web_user", return_value=self.user),
            patch("app.db.get_db_session", return_value=manager),
            patch("app.fluxer_guild.webhooks.notify_game_suggestion") as notify,
        ):
            response = self.endpoint(self._request({
                "game_tag_name": "A Good Game",
                "whySupport": "It fits the community.",
            }))

        self.assertEqual(response.status_code, 503)
        self.assertEqual(
            json.loads(response.content),
            {"error": "Could not save suggestion."},
        )
        notify.assert_not_called()

class GameSuggestionNotificationTests(SimpleTestCase):
    def test_discord_payload_uses_safe_embed_shape(self):
        cfg = SimpleNamespace(
            embed_color=None,
            channel_id=None,
            guild_id=None,
        )
        setattr(cfg, "discord_" + "webhook_url", "encrypted-value")
        db = MagicMock()
        db.query.return_value.filter_by.return_value.first.return_value = cfg
        manager = MagicMock()
        manager.__enter__.return_value = db
        manager.__exit__.return_value = False
        response = SimpleNamespace(status_code=204)

        with (
            patch("app.fluxer_guild.webhooks.get_db_session", return_value=manager),
            patch(
                "app.fluxer_guild.webhooks.read_webhook_secret",
                return_value="https://discord.com/api/webhooks/123/token",
            ),
            patch(
                "app.fluxer_guild.webhooks._request_discord_webhook",
                return_value=response,
            ) as send,
        ):
            notified = notify_game_suggestion(
                username="@everyone",
                game_name="Game",
                reason="Please ping @here",
                steam_url="https://store.steampowered.com/app/123/",
                steam_app_id=123,
            )

        self.assertTrue(notified)
        payload = send.call_args.args[2]
        embed = payload["embeds"][0]
        self.assertEqual(
            embed["thumbnail"],
            {"url": "https://shared.steamstatic.com/store_item_assets/steam/apps/123/header.jpg"},
        )
        self.assertEqual(payload["allowed_mentions"], {"parse": []})
        self.assertNotIn("@everyone", embed["footer"]["text"])
        self.assertNotIn("@here", embed["description"])
