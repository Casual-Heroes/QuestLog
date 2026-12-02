import json
import inspect
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from csp.middleware import CSPMiddleware
from django.http import Http404, HttpResponse
from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from app.creator_os.clip_reel import (
    clip_reel_schema_available, load_clip_reel, rotate_clip_reel_token,
    select_clip_reel_item, set_clip_reel_collection, set_clip_reel_item,
)
from app.creator_os.core import export_creator_data, load_dashboard
from app.creator_os.operating import delete_media_asset, delete_workspace
from app.creator_os.views import (
    _paginate_clip_reel, _twitch_clip_media_url,
    api_creator_os_clip_reel_bulk,
    api_creator_os_clip_reel_item, api_creator_os_clip_reel_next,
    api_creator_os_clip_reel_rotate, api_creator_os_clip_reel_settings,
    creator_os_clip_reel,
)


class _Result:
    def __init__(self, *, rows=None, first=None, scalar=None, rowcount=0):
        self._rows = rows or []
        self._first = first
        self._scalar = scalar
        self.rowcount = rowcount

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def first(self):
        return self._first

    def scalar(self):
        return self._scalar


class _Database:
    def __init__(self, handler=None):
        self.handler = handler or (lambda sql, values: _Result())
        self.calls = []

    def execute(self, statement, values=None):
        sql = str(statement)
        self.calls.append((sql, values or {}))
        return self.handler(sql, values or {})


class ClipReelDomainTests(SimpleTestCase):
    def test_schema_guard_requires_both_tables(self):
        missing = _Database(lambda sql, values: _Result(scalar=1))
        ready = _Database(lambda sql, values: _Result(scalar=2))
        with patch("app.creator_os.clip_reel._CLIP_REEL_SCHEMA_READY", False):
            self.assertFalse(clip_reel_schema_available(missing))
            self.assertTrue(clip_reel_schema_available(ready))
            self.assertTrue(clip_reel_schema_available(_Database(
                lambda sql, values: self.fail("positive schema result was not cached")
            )))

    def test_twitch_defaults_in_and_youtube_defaults_out(self):
        db = MagicMock()
        db.execute.side_effect = [
            _Result(first=None),
            _Result(rows=[
                {"id": 1, "public_id": "twitch-public", "provider": "twitch",
                 "asset_type": "clip", "external_id": "TwitchClip_1", "title": "T",
                 "thumbnail_url": None, "creator_name": "Owner", "duration_seconds": 30,
                 "view_count": 4, "occurred_at": 1, "is_included": None},
                {"id": 2, "public_id": "youtube-public", "provider": "youtube",
                 "asset_type": "video", "external_id": "Youtube_1", "title": "Y",
                 "thumbnail_url": None, "creator_name": None, "duration_seconds": 20,
                 "view_count": 9, "occurred_at": 2, "is_included": None},
            ]),
        ]
        reel = load_clip_reel(db, 7)
        self.assertTrue(reel["items"][0]["included"])
        self.assertFalse(reel["items"][1]["included"])

    def test_shuffle_respects_source_mode_and_recent_exclusions(self):
        reel = {
            "settings": {"is_enabled": 1, "source_mode": "both", "is_muted": 1,
                         "show_attribution": 1, "fit_mode": "contain", "intermission_seconds": 2},
            "items": [
                {"public_id": "tw", "provider": "twitch", "external_id": "Twitch1",
                 "title": "T", "included": True, "duration_seconds": 30},
                {"public_id": "yt", "provider": "youtube", "external_id": "Youtube1",
                 "title": "Y", "included": True, "duration_seconds": 20},
            ],
        }
        with patch("app.creator_os.clip_reel.load_clip_reel", return_value=reel), \
             patch("app.creator_os.clip_reel._RANDOM.choice", side_effect=lambda items: items[0]):
            selected = select_clip_reel_item(MagicMock(), 7, exclude=["tw"])
        self.assertEqual(selected["public_id"], "yt")
        self.assertTrue(selected["muted"])

    def test_disabled_or_empty_reel_returns_no_item(self):
        with patch("app.creator_os.clip_reel.load_clip_reel", return_value={
            "settings": {"is_enabled": 0}, "items": [],
        }):
            self.assertIsNone(select_clip_reel_item(MagicMock(), 7))

    def test_item_selection_cannot_cross_creator_ownership(self):
        db = _Database(lambda sql, values: _Result(first=None))
        with self.assertRaises(PermissionError):
            set_clip_reel_item(db, 7, 99, True)
        self.assertEqual(len(db.calls), 1)
        self.assertEqual(db.calls[0][1], {"id": 99, "uid": 7})

    def test_bulk_selection_is_creator_and_provider_scoped(self):
        db = _Database()
        changed = set_clip_reel_collection(db, 7, "twitch", False)
        self.assertEqual(changed, 0)
        sql, values = db.calls[0]
        self.assertIn("m.user_id=:uid", sql)
        self.assertIn("m.provider=:provider", sql)
        self.assertEqual(values["uid"], 7)
        self.assertEqual(values["provider"], "twitch")
        self.assertEqual(values["included"], 0)

    def test_collection_pagination_filters_every_imported_item(self):
        reel = {
            "items": [
                {"id": index, "provider": "twitch" if index < 30 else "youtube",
                 "included": index % 2 == 0}
                for index in range(50)
            ]
        }
        result = _paginate_clip_reel(reel, {
            "reel_provider": "twitch", "reel_selection": "included",
            "reel_page": "2",
        }, page_size=10)
        self.assertEqual(result["filtered_count"], 15)
        self.assertEqual(result["pages"], 2)
        self.assertEqual(result["page"], 2)
        self.assertEqual([item["id"] for item in result["page_items"]], [20, 22, 24, 26, 28])

    def test_token_rotation_replaces_existing_token(self):
        db = _Database(lambda sql, values: _Result(scalar=7))
        with patch("app.creator_os.clip_reel._token", return_value="new-private-token"):
            token = rotate_clip_reel_token(db, 7)
        self.assertEqual(token, "new-private-token")
        self.assertIn("UPDATE creator_clip_reel_settings", db.calls[1][0])
        self.assertEqual(db.calls[1][1]["token"], "new-private-token")

    def test_export_skips_missing_optional_schema_and_redacts_token(self):
        missing = _Database()
        with patch("app.creator_os.core.clip_reel_schema_available", return_value=False), \
             patch("app.creator_os.core.cycle_schema_available", return_value=False):
            exported = export_creator_data(missing, 7)
        self.assertNotIn("creator_clip_reel_settings", exported["records"])
        self.assertFalse(any("creator_clip_reel_" in sql for sql, _ in missing.calls))

        def present_handler(sql, values):
            if "FROM creator_clip_reel_settings" in sql:
                return _Result(rows=[{"user_id": 7, "token": "do-not-export"}])
            return _Result()
        present = _Database(present_handler)
        with patch("app.creator_os.core.clip_reel_schema_available", return_value=True), \
             patch("app.creator_os.core.cycle_schema_available", return_value=False):
            exported = export_creator_data(present, 7)
        self.assertEqual(
            exported["records"]["creator_clip_reel_settings"][0]["token"],
            "[redacted]",
        )

    def test_dashboard_uses_empty_reel_during_partial_schema_rollout(self):
        operating = {
            "workspace": None, "media": [], "captures": [], "tasks": [],
            "routines": [],
        }
        with patch("app.creator_os.core.load_operating_system", return_value=operating), \
             patch("app.creator_os.core.clip_reel_schema_available", return_value=False), \
             patch("app.creator_os.core.load_clip_reel", side_effect=AssertionError("must not query")), \
             patch("app.creator_os.core.load_focus_cycles", return_value=[]), \
             patch("app.creator_os.core.load_journeys", return_value=[]), \
             patch("app.creator_os.core.load_play_sessions", return_value=[]):
            dashboard = load_dashboard(_Database(), 7)
        self.assertEqual(dashboard["clip_reel"], {
            "settings": None, "items": [], "twitch_count": 0, "youtube_count": 0,
        })

    def test_reset_and_media_delete_tolerate_missing_optional_schema(self):
        reset_db = _Database()
        with patch("app.creator_os.operating.clip_reel_schema_available", return_value=False), \
             patch("app.creator_os.operating.cycle_schema_available", return_value=False):
            self.assertEqual(delete_workspace(reset_db, 7), "7")
        self.assertFalse(any("creator_clip_reel_" in sql for sql, _ in reset_db.calls))

        media_db = _Database(
            lambda sql, values: _Result(scalar=42) if sql.lstrip().startswith("SELECT id") else _Result()
        )
        with patch("app.creator_os.operating.clip_reel_schema_available", return_value=False):
            self.assertEqual(delete_media_asset(media_db, 7, 42), "42")
        self.assertFalse(any("creator_clip_reel_" in sql for sql, _ in media_db.calls))

    def test_workspace_reset_deletes_reel_rows_when_schema_exists(self):
        database = _Database()
        with patch("app.creator_os.operating.clip_reel_schema_available", return_value=True), \
             patch("app.creator_os.operating.cycle_schema_available", return_value=False):
            self.assertEqual(delete_workspace(database, 7), "7")
        reel_calls = [
            (" ".join(sql.split()), values)
            for sql, values in database.calls if "creator_clip_reel_" in sql
        ]
        self.assertEqual(reel_calls, [
            ("DELETE FROM creator_clip_reel_items WHERE user_id=:uid", {"uid": 7}),
            ("DELETE FROM creator_clip_reel_settings WHERE user_id=:uid", {"uid": 7}),
        ])


class ClipReelWebTests(SimpleTestCase):
    def test_clean_twitch_media_refreshes_expired_creator_token(self):
        profile = SimpleNamespace(
            twitch_user_id="broadcaster", twitch_access_token="old-access",
            twitch_refresh_token="old-refresh", twitch_token_expires=1,
            updated_at=0,
        )
        db = MagicMock()
        db.query.return_value.filter_by.return_value.first.return_value = profile
        service = MagicMock()
        service.refresh_access_token.return_value = {
            "access_token": "fresh-access", "refresh_token": "fresh-refresh",
            "expires_in": 7200,
        }
        service.get_clip_download_url.return_value = (
            "https://production.assets.clips.twitchcdn.net/video.mp4"
        )
        with patch("app.services.twitch_service.TwitchService", return_value=service), \
             patch("app.utils.encryption.decrypt_token", side_effect=["old-plain", "refresh-plain"]), \
             patch("app.utils.encryption.encrypt_token", side_effect=lambda value: f"encrypted:{value}"), \
             patch("time.time", return_value=1000):
            url = _twitch_clip_media_url(db, 7, "clip-one")
        self.assertEqual(url, "https://production.assets.clips.twitchcdn.net/video.mp4")
        service.refresh_access_token.assert_called_once_with("refresh-plain")
        service.get_clip_download_url.assert_called_once_with(
            "fresh-access", "broadcaster", "clip-one",
        )
        self.assertEqual(profile.twitch_access_token, "encrypted:fresh-access")
        self.assertEqual(profile.twitch_refresh_token, "encrypted:fresh-refresh")
        self.assertEqual(profile.twitch_token_expires, 8200)

    def test_routes_are_stable(self):
        self.assertEqual(
            reverse("questlog_web_creator_os_clip_reel", args=["private-token"]),
            "/creatoros/clip-reel/private-token/",
        )
        self.assertEqual(
            reverse("questlog_web_api_creator_os_clip_reel_next", args=["private-token"]),
            "/api/creatoros/clip-reel/private-token/next/",
        )
        self.assertEqual(
            reverse("questlog_web_api_creator_os_clip_reel_item", args=[12]),
            "/api/creatoros/clip-reel/items/12/",
        )
        self.assertEqual(
            reverse("questlog_web_api_creator_os_clip_reel_bulk"),
            "/api/creatoros/clip-reel/items/",
        )

    def test_bulk_endpoint_updates_owned_collection(self):
        request = RequestFactory().post(
            "/api/creatoros/clip-reel/items/",
            data=json.dumps({"provider": "twitch", "included": False}),
            content_type="application/json",
        )
        request.web_user = SimpleNamespace(id=7, username="owner")
        context = MagicMock()
        context.__enter__.return_value = MagicMock()
        context.__exit__.return_value = False
        view = inspect.unwrap(api_creator_os_clip_reel_bulk)
        with patch("app.creator_os.views.get_db_session", return_value=context), \
             patch("app.creator_os.views.schema_available", return_value=True), \
             patch("app.creator_os.views.clip_reel_schema_available", return_value=True), \
             patch("app.creator_os.views.set_clip_reel_collection", return_value=42) as bulk:
            response = view(request)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(json.loads(response.content)["changed"], 42)
        bulk.assert_called_once_with(context.__enter__.return_value, 7, "twitch", False)

    def test_browser_source_uses_approved_embeds_and_runtime_parent(self):
        template = Path("app/creator_os/templates/questlog_web/creator_os_clip_reel.html").read_text()
        self.assertIn("document.createElement('video')", template)
        self.assertIn("player.controls = false", template)
        self.assertIn("await player.play()", template)
        self.assertNotIn("https://clips.twitch.tv/embed", template)
        self.assertIn("https://www.youtube.com/embed/", template)
        self.assertIn("credentials: 'omit'", template)
        self.assertIn("player.referrerPolicy = 'strict-origin'", template)
        self.assertNotIn("TWITCH_CLIENT_SECRET", template)
        self.assertNotIn("YOUTUBE_CLIENT_SECRET", template)

    def test_collection_manager_exposes_windows_filters_bulk_and_pagination(self):
        template = Path("app/creator_os/templates/questlog_web/creator_os_app.html").read_text()
        self.assertIn('name="window"', template)
        self.assertIn('value="custom"', template)
        self.assertIn('name="reel_provider"', template)
        self.assertIn('name="reel_selection"', template)
        self.assertIn("questlog_web_api_creator_os_clip_reel_bulk", template)
        self.assertIn("creator_os.clip_reel.page_items", template)
        self.assertIn("Page {{ creator_os.clip_reel.page }} of {{ creator_os.clip_reel.pages }}", template)

    def test_next_endpoint_returns_minimal_no_store_payload(self):
        request = RequestFactory().get("/api/creatoros/clip-reel/token/next/?exclude=a,b")
        user = SimpleNamespace(id=7, username="owner")
        db = MagicMock()
        context = MagicMock()
        context.__enter__.return_value = db
        context.__exit__.return_value = False
        item = {
            "public_id": "clip-public", "provider": "twitch", "external_id": "Clip_Id",
            "title": "A clip", "creator_name": "Clipper", "duration_seconds": 30,
            "muted": True, "show_attribution": True, "fit_mode": "contain",
            "intermission_seconds": 2, "public_url": "https://should-not-leak.example",
        }
        with patch("app.creator_os.views.get_db_session", return_value=context), \
             patch("app.creator_os.views.schema_available", return_value=True), \
             patch("app.creator_os.views.clip_reel_schema_available", return_value=True), \
             patch("app.creator_os.views._clip_reel_user", return_value=user), \
             patch("app.creator_os.views._twitch_clip_media_url", return_value="https://production.assets.clips.twitchcdn.net/video.mp4"), \
             patch("app.creator_os.views.select_clip_reel_item", return_value=item) as select:
            response = api_creator_os_clip_reel_next(request, "token")
        payload = json.loads(response.content)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.assertEqual(payload["item"]["id"], "clip-public")
        self.assertEqual(
            payload["item"]["media_url"],
            "https://production.assets.clips.twitchcdn.net/video.mp4",
        )
        self.assertNotIn("public_url", payload["item"])
        select.assert_called_once_with(db, 7, exclude=["a", "b"])

    def test_next_endpoint_limits_playback_errors_to_approved_text(self):
        from app.creator_os.views import _TwitchClipReconnectRequired
        from app.services.twitch_service import TwitchAPIError

        request = RequestFactory().get("/api/creatoros/clip-reel/token/next/")
        user = SimpleNamespace(id=7, username="owner")
        item = {
            "public_id": "clip", "provider": "twitch", "external_id": "Clip_Id",
            "title": "A clip", "duration_seconds": 30, "muted": True,
            "show_attribution": True, "fit_mode": "contain", "intermission_seconds": 2,
        }
        with (
            patch("app.creator_os.views.get_db_session", return_value=MagicMock()),
            patch("app.creator_os.views.schema_available", return_value=True),
            patch("app.creator_os.views.clip_reel_schema_available", return_value=True),
            patch("app.creator_os.views._clip_reel_user", return_value=user),
            patch("app.creator_os.views.select_clip_reel_item", return_value=item),
            patch("app.creator_os.views._twitch_clip_media_url") as playback,
        ):
            for failure, message in (
                (_TwitchClipReconnectRequired(), "Reconnect Twitch in CreatorOS for clean clip playback."),
                (TwitchAPIError("Private upstream details"), "Twitch clip playback is temporarily unavailable."),
            ):
                with self.subTest(error=type(failure).__name__):
                    playback.side_effect = failure
                    response = api_creator_os_clip_reel_next(request, "token")
                    self.assertEqual(response.status_code, 200)
                    self.assertEqual(json.loads(response.content)["item"]["playback_error"], message)

    def test_disabled_token_returns_404(self):
        request = RequestFactory().get("/creatoros/clip-reel/disabled/")
        context = MagicMock()
        context.__enter__.return_value = MagicMock()
        context.__exit__.return_value = False
        with patch("app.creator_os.views.get_db_session", return_value=context), \
             patch("app.creator_os.views.schema_available", return_value=True), \
             patch("app.creator_os.views.clip_reel_schema_available", return_value=True), \
             patch("app.creator_os.views._clip_reel_user", return_value=None):
            with self.assertRaises(Http404):
                creator_os_clip_reel(request, "disabled")

    def test_reel_page_adds_page_scoped_twitch_csp(self):
        request = RequestFactory().get("/creatoros/clip-reel/private-token/")
        context = MagicMock()
        context.__enter__.return_value = MagicMock()
        context.__exit__.return_value = False
        with patch("app.creator_os.views.get_db_session", return_value=context), \
             patch("app.creator_os.views.schema_available", return_value=True), \
             patch("app.creator_os.views.clip_reel_schema_available", return_value=True), \
             patch("app.creator_os.views._clip_reel_user", return_value=SimpleNamespace(id=7)), \
             patch("app.creator_os.views.render", return_value=HttpResponse()):
            response = creator_os_clip_reel(request, "private-token")
        middleware = CSPMiddleware(lambda req: HttpResponse())
        response = middleware.process_response(request, response)
        policy = response.get("Content-Security-Policy", "")
        self.assertIn("frame-src", policy)
        self.assertIn("https://clips.twitch.tv", policy)

    def test_missing_clip_reel_schema_returns_expected_statuses(self):
        context = MagicMock()
        context.__enter__.return_value = MagicMock()
        context.__exit__.return_value = False
        user = SimpleNamespace(id=7, username="owner")
        for view, path, args in (
            (api_creator_os_clip_reel_settings, "/settings/", ()),
            (api_creator_os_clip_reel_rotate, "/rotate/", ()),
            (api_creator_os_clip_reel_item, "/items/12/", (12,)),
        ):
            request = RequestFactory().post(
                path, data=json.dumps({"included": True}), content_type="application/json"
            )
            request.web_user = user
            raw_view = inspect.unwrap(view)
            with patch("app.creator_os.views.get_db_session", return_value=context), \
                 patch("app.creator_os.views.schema_available", return_value=True), \
                 patch("app.creator_os.views.clip_reel_schema_available", return_value=False):
                self.assertEqual(raw_view(request, *args).status_code, 503)

        request = RequestFactory().get("/creatoros/clip-reel/token/")
        with patch("app.creator_os.views.get_db_session", return_value=context), \
             patch("app.creator_os.views.schema_available", return_value=True), \
             patch("app.creator_os.views.clip_reel_schema_available", return_value=False):
            with self.assertRaises(Http404):
                creator_os_clip_reel(request, "token")
            with self.assertRaises(Http404):
                api_creator_os_clip_reel_next(request, "token")
