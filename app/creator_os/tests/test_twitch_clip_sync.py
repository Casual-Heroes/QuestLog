import json
import inspect
import os
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from app.creator_os.views import api_creator_os_twitch_sync
from app.questlog_web.views_auth import twitch_oauth_initiate
from app.services.twitch_service import TwitchAPIError, TwitchService


class TwitchClipSyncTests(SimpleTestCase):
    def _service(self):
        with patch.dict(os.environ, {
            "TWITCH_CLIENT_ID": "test-client",
            "TWITCH_CLIENT_SECRET": "test-secret",
        }):
            return TwitchService()

    def test_historical_clip_sync_paginates_without_date_window(self):
        first = MagicMock()
        first.json.return_value = {
            "data": [{"id": f"clip-{index}"} for index in range(100)],
            "pagination": {"cursor": "next-page"},
        }
        second = MagicMock()
        second.json.return_value = {
            "data": [{"id": f"clip-{index}"} for index in range(100, 125)],
            "pagination": {},
        }
        with patch("app.services.twitch_service.requests.get", side_effect=[first, second]) as get:
            clips = self._service().get_clips("token", "broadcaster", max_results=300)

        self.assertEqual(len(clips), 125)
        self.assertNotIn("started_at", get.call_args_list[0].kwargs["params"])
        self.assertNotIn("ended_at", get.call_args_list[0].kwargs["params"])
        self.assertEqual(get.call_args_list[1].kwargs["params"]["after"], "next-page")
        first.raise_for_status.assert_called_once_with()
        second.raise_for_status.assert_called_once_with()

    def test_bounded_clip_sync_keeps_start_and_end_together(self):
        response = MagicMock()
        response.json.return_value = {"data": [], "pagination": {}}
        with patch("app.services.twitch_service.requests.get", return_value=response) as get:
            self._service().get_clips(
                "token", "broadcaster", "2026-01-01T00:00:00Z",
                "2026-01-31T00:00:00Z", max_results=50,
            )
        self.assertEqual(get.call_args.kwargs["params"]["started_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(get.call_args.kwargs["params"]["ended_at"], "2026-01-31T00:00:00Z")

    def test_partial_clip_window_is_rejected_before_request(self):
        with patch("app.services.twitch_service.requests.get") as get:
            with self.assertRaises(TwitchAPIError):
                self._service().get_clips("token", "broadcaster", started_at="2026-01-01T00:00:00Z")
        get.assert_not_called()

    def test_clip_download_uses_creator_authorization_and_validates_host(self):
        response = MagicMock()
        response.json.return_value = {"data": [{
            "clip_id": "clip-one",
            "landscape_download_url":
                "https://production.assets.clips.twitchcdn.net/signed/video.mp4",
            "portrait_download_url": None,
        }]}
        with patch("app.services.twitch_service.requests.get", return_value=response) as get:
            url = self._service().get_clip_download_url(
                "creator-token", "broadcaster", "clip-one",
            )
        self.assertEqual(url, "https://production.assets.clips.twitchcdn.net/signed/video.mp4")
        self.assertEqual(get.call_args.kwargs["params"], {
            "broadcaster_id": "broadcaster",
            "editor_id": "broadcaster",
            "clip_id": "clip-one",
        })
        self.assertEqual(
            get.call_args.kwargs["headers"]["Authorization"],
            "Bearer creator-token",
        )

    def test_clip_download_accepts_twitch_cloudfront_distribution(self):
        response = MagicMock()
        response.json.return_value = {"data": [{
            "clip_id": "clip-one",
            "landscape_download_url":
                "https://d1ndex63qxojbr.cloudfront.net/signed/video.mp4",
        }]}
        with patch("app.services.twitch_service.requests.get", return_value=response):
            url = self._service().get_clip_download_url(
                "creator-token", "broadcaster", "clip-one",
            )
        self.assertEqual(
            url, "https://d1ndex63qxojbr.cloudfront.net/signed/video.mp4",
        )

    def test_clip_download_rejects_untrusted_media_host(self):
        response = MagicMock()
        response.json.return_value = {"data": [{
            "clip_id": "clip-one",
            "landscape_download_url": "https://attacker.example/video.mp4",
        }]}
        with patch("app.services.twitch_service.requests.get", return_value=response):
            with self.assertRaises(TwitchAPIError):
                self._service().get_clip_download_url(
                    "creator-token", "broadcaster", "clip-one",
                )

    def test_twitch_oauth_requests_clean_clip_playback_scope(self):
        url = self._service().get_authorization_url("state")
        self.assertIn("channel:manage:clips", url)

        request = RequestFactory().get("/auth/twitch/")
        request.session = {}
        with patch("app.questlog_web.views_auth.django_settings.TWITCH_CLIENT_ID", "test-client"), \
             patch("app.questlog_web.views_auth.django_settings.TWITCH_REDIRECT_URI_QL", "https://example.test/callback"):
            response = inspect.unwrap(twitch_oauth_initiate)(request)
        self.assertEqual(response.status_code, 302)
        self.assertIn("channel:manage:clips", response["Location"])

    def test_creator_os_sync_requests_historical_clip_pool(self):
        request = RequestFactory().post("/api/creatoros/media/twitch/sync/")
        request.web_user = SimpleNamespace(id=7)
        database = MagicMock()
        database.query.return_value.filter_by.return_value.first.return_value = SimpleNamespace(
            twitch_user_id="broadcaster",
        )

        @contextmanager
        def database_context():
            yield database

        service = MagicMock()
        service.get_app_access_token.return_value = "app-token"
        service.get_clips.return_value = [{"id": "clip-one"}]
        view = api_creator_os_twitch_sync
        while hasattr(view, "__wrapped__"):
            view = view.__wrapped__
        with patch("app.creator_os.views.get_db_session", return_value=database_context()), \
             patch("app.services.twitch_service.TwitchService", return_value=service), \
             patch("app.creator_os.views.ingest_twitch_clips", return_value=1):
            response = view(request)

        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)["found"], 1)
        service.get_clips.assert_called_once_with(
            "app-token", "broadcaster",
            started_at=None, ended_at=None, max_results=1000,
        )

    def test_creator_os_sync_accepts_custom_window(self):
        request = RequestFactory().post(
            "/api/creatoros/media/twitch/sync/",
            data=json.dumps({
                "window": "custom", "started_at": "2025-01-01",
                "ended_at": "2025-01-31",
            }),
            content_type="application/json",
        )
        request.web_user = SimpleNamespace(id=7)
        database = MagicMock()
        database.query.return_value.filter_by.return_value.first.return_value = SimpleNamespace(
            twitch_user_id="broadcaster",
        )

        @contextmanager
        def database_context():
            yield database

        service = MagicMock()
        service.get_app_access_token.return_value = "app-token"
        service.get_clips.return_value = []
        view = api_creator_os_twitch_sync
        while hasattr(view, "__wrapped__"):
            view = view.__wrapped__
        with patch("app.creator_os.views.get_db_session", return_value=database_context()), \
             patch("app.services.twitch_service.TwitchService", return_value=service), \
             patch("app.creator_os.views.ingest_twitch_clips", return_value=0):
            response = view(request)

        self.assertEqual(response.status_code, 200)
        service.get_clips.assert_called_once_with(
            "app-token", "broadcaster",
            started_at="2025-01-01T00:00:00Z",
            ended_at="2025-02-01T00:00:00Z",
            max_results=1000,
        )
