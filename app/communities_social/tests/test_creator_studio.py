import json
import re
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import resolve, reverse

from app.communities_social.views_pages import (
    _creator_studio_progress,
    creator_register,
    creator_studio,
)


def _profile(**overrides):
    values = {
        "display_name": "Ryven",
        "bio": "Creator bio",
        "avatar_url": "/media/avatar.png",
        "banner_url": "https://images.example/banner.png",
        "categories": json.dumps(["Streamer", "Guide Maker"]),
        "games": json.dumps(["Elden Ring"]),
        "stream_schedule": json.dumps([{"day": 1, "start": "18:00", "end": "22:00"}]),
        "stream_timezone": "America/New_York",
        "allow_discovery": True,
        "twitch_user_id": "twitch-1",
        "twitch_display_name": "Ryven",
        "youtube_channel_id": None,
        "youtube_channel_name": None,
        "kick_user_id": None,
        "kick_display_name": None,
        "twitch_url": "https://twitch.tv/ryven",
        "youtube_url": None,
        "kick_url": None,
        "discord_url": None,
        "fluxer_url": None,
        "root_url": None,
        "twitter_url": None,
        "bluesky_url": None,
        "tiktok_url": None,
        "instagram_url": None,
        "facebook_url": None,
        "website_url": None,
        "valor_url": None,
        "kloak_url": None,
        "teamspeak_url": None,
        "revolt_url": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@contextmanager
def _database(profile):
    db = MagicMock()
    db.query.return_value.filter_by.return_value.first.return_value = profile
    yield db


@override_settings(TWITCH_CLIENT_ID="twitch", YOUTUBE_CLIENT_ID="youtube", KICK_CLIENT_ID="")
class CreatorStudioTests(SimpleTestCase):
    def setUp(self):
        self.request = RequestFactory().get("/creator/studio/")
        self.request.web_user = SimpleNamespace(id=7, username="Ryven")

    def test_canonical_studio_route_is_app_owned(self):
        match = resolve("/creator/studio/")
        self.assertIs(match.func, creator_studio)
        self.assertEqual(match.url_name, "questlog_web_creator_studio")

    def test_legacy_registration_route_redirects_to_studio(self):
        request = RequestFactory().get("/creator/register/")
        response = creator_register.__wrapped__(request)
        self.assertEqual(response.status_code, 301)
        self.assertEqual(response.url, reverse("questlog_web_creator_studio"))

    @patch("app.questlog_web.helpers.get_web_user")
    def test_unverified_creator_is_redirected_once_to_profile(self, get_web_user):
        get_web_user.return_value = SimpleNamespace(email_verified=False)
        response = creator_studio(self.request)
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "/profile/?verify_required=1")

    def test_studio_loads_only_the_signed_in_creators_profile(self):
        profile = _profile()
        with (
            patch(
                "app.communities_social.views_pages.get_db_session",
                return_value=_database(profile),
            ) as get_session,
            patch("app.communities_social.views_pages.render") as render,
        ):
            render.return_value = MagicMock(status_code=200)
            response = creator_studio.__wrapped__.__wrapped__(self.request)

        self.assertEqual(response.status_code, 200)
        get_session.assert_called_once_with()
        context = render.call_args.args[2]
        self.assertEqual(context["profile"], profile)
        self.assertEqual(context["studio_progress"]["percent"], 100)
        self.assertEqual(context["connected_platform_count"], 1)
        self.assertEqual(context["public_link_count"], 1)
        self.assertEqual(context["active_page"], "creator_studio")

    def test_new_creator_gets_an_empty_private_workspace(self):
        with (
            patch(
                "app.communities_social.views_pages.get_db_session",
                return_value=_database(None),
            ),
            patch("app.communities_social.views_pages.render") as render,
        ):
            render.return_value = MagicMock(status_code=200)
            creator_studio.__wrapped__.__wrapped__(self.request)

        context = render.call_args.args[2]
        self.assertIsNone(context["profile"])
        self.assertEqual(context["studio_progress"]["percent"], 0)
        self.assertEqual(context["connected_platform_count"], 0)

    def test_progress_reports_missing_page_elements(self):
        progress = _creator_studio_progress(
            _profile(bio=None, banner_url=None, stream_schedule=None),
            ["Streamer"],
            ["Elden Ring"],
        )
        missing = [check["label"] for check in progress["checks"] if not check["done"]]
        self.assertEqual(
            missing,
            ["Add a bio", "Add a banner", "Add a stream schedule"],
        )

    def test_studio_accepts_local_creator_media(self):
        template = Path("app/communities_social/templates/questlog_web/creator_register.html")
        source = template.read_text(encoding="utf-8")
        for field in ("avatarUrl", "bannerUrl"):
            with self.subTest(field=field):
                tag = re.search(rf'<input [^>]*id="{field}"[^>]*>', source).group()
                self.assertIn('type="text"', tag)
                pattern = re.search(r'pattern="([^"]+)"', tag).group(1)
                for valid in ("/media/avatars/profile.png", "https://example.org/banner.jpg"):
                    self.assertIsNotNone(re.fullmatch(pattern, valid))
                for invalid in ("//example.org/image", "javascript:void(0)", "/private/a"):
                    self.assertIsNone(re.fullmatch(pattern, invalid))

    def test_studio_template_explains_public_private_boundary(self):
        template = (
            "app/communities_social/templates/questlog_web/creator_register.html"
        )
        source = open(template, encoding="utf-8").read()
        self.assertIn("Creator Studio", source)
        self.assertIn("CreatorOS project data stays private", source)
        self.assertIn("Page readiness", source)
        self.assertIn("role=\"status\" aria-live=\"polite\"", source)

    def test_oauth_callbacks_return_directly_to_the_canonical_studio(self):
        source = Path("app/questlog_web/views_auth.py").read_text(encoding="utf-8")
        self.assertNotIn("questlog_web_creator_register", source)
        self.assertIn("questlog_web_creator_studio", source)
