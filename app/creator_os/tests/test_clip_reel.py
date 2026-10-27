import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase
from django.urls import reverse

from app.creator_os.clip_reel import load_clip_reel, select_clip_reel_item
from app.creator_os.views import api_creator_os_clip_reel_next


class _Result:
    def __init__(self, *, rows=None, first=None, scalar=None):
        self._rows = rows or []
        self._first = first
        self._scalar = scalar

    def mappings(self):
        return self

    def all(self):
        return self._rows

    def first(self):
        return self._first

    def scalar(self):
        return self._scalar


class ClipReelDomainTests(SimpleTestCase):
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


class ClipReelWebTests(SimpleTestCase):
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

    def test_browser_source_uses_approved_embeds_and_runtime_parent(self):
        template = Path("app/creator_os/templates/questlog_web/creator_os_clip_reel.html").read_text()
        self.assertIn("https://clips.twitch.tv/embed", template)
        self.assertIn("window.location.hostname", template)
        self.assertIn("https://www.youtube.com/embed/", template)
        self.assertIn("credentials: 'omit'", template)
        self.assertIn("frame.referrerPolicy = 'no-referrer'", template)
        self.assertNotIn("TWITCH_CLIENT_SECRET", template)
        self.assertNotIn("YOUTUBE_CLIENT_SECRET", template)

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
             patch("app.creator_os.views._clip_reel_user", return_value=user), \
             patch("app.creator_os.views.select_clip_reel_item", return_value=item) as select:
            response = api_creator_os_clip_reel_next(request, "token")
        payload = json.loads(response.content)
        self.assertEqual(response["Cache-Control"], "no-store")
        self.assertEqual(response["Referrer-Policy"], "no-referrer")
        self.assertEqual(payload["item"]["id"], "clip-public")
        self.assertNotIn("public_url", payload["item"])
        select.assert_called_once_with(db, 7, exclude=["a", "b"])
