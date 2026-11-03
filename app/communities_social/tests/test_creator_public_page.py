import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.http import Http404, HttpResponse
from django.template.loader import render_to_string
from django.test import RequestFactory, SimpleTestCase

from app.communities_social.views_pages import (
    _safe_creator_image,
    _safe_https_url,
    _schedule,
    creator_profile,
)


def _user(**overrides):
    values = {
        "id": 7,
        "username": "Ryven",
        "avatar_url": "/media/avatars/ryven.png",
        "is_admin": False,
        "is_mod": False,
        "is_banned": False,
        "is_disabled": False,
        "is_hidden": False,
        "allow_discovery": True,
        "is_live": True,
        "live_platform": "twitch",
        "live_title": "Testing the creator page",
        "live_url": "https://twitch.tv/ryven",
        "current_game": "Elden Ring",
        "current_game_appid": 1245620,
        "steam_id": "steam-1",
        "show_playing_status": True,
        "follower_count": 42,
        "profile_avatar_border": None,
        "profile_avatar_glow": None,
        "profile_avatar_border_width": None,
        "profile_avatar_glow_strength": None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def _creator(**overrides):
    values = {
        "user_id": 7,
        "display_name": "Ryven",
        "bio": "Creator bio",
        "avatar_url": "/media/creators/ryven.png",
        "banner_url": "https://images.example.com/banner.jpg",
        "twitch_avatar_url": None,
        "youtube_avatar_url": None,
        "twitch_url": "https://twitch.tv/ryven",
        "youtube_url": "https://youtube.com/@ryven",
        "kick_url": None,
        "discord_url": None,
        "fluxer_url": None,
        "root_url": None,
        "twitter_url": None,
        "bluesky_url": None,
        "tiktok_url": None,
        "instagram_url": None,
        "facebook_url": None,
        "valor_url": None,
        "kloak_url": None,
        "teamspeak_url": None,
        "revolt_url": None,
        "website_url": None,
        "categories": json.dumps(["Streamer", "Guide Maker"]),
        "games": json.dumps(["Elden Ring", "Remnant 2"]),
        "stream_schedule": json.dumps([
            {"day": 3, "start": "18:30", "end": "22:30"},
            {"day": 1, "start": "18:30", "end": "22:30"},
        ]),
        "stream_timezone": "America/New_York",
        "allow_discovery": True,
        "is_verified": True,
        "is_current_cotw": True,
        "is_current_cotm": False,
        "twitch_follower_count": 24,
        "youtube_subscriber_count": 1000,
        "kick_follower_count": 0,
        "latest_youtube_video_id": "abc_123-XYZ",
        "latest_youtube_video_title": "Latest video",
        "latest_youtube_thumbnail_url": "https://i.ytimg.com/vi/abc/default.jpg",
        "latest_stream_title": "Last stream",
        "latest_stream_thumbnail_url": None,
        "latest_stream_platform": "twitch",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@contextmanager
def _database(row):
    db = MagicMock()
    db.query.return_value.join.return_value.filter.return_value.first.return_value = row
    db.execute.return_value.first.return_value = None
    yield db


class CreatorPublicPageTests(SimpleTestCase):
    def setUp(self):
        self.request = RequestFactory().get("/creators/Ryven/")
        self.request.web_user = None

    def test_public_creator_renders_creator_first_page(self):
        creator = _creator()
        creator_user = _user()
        with (
            patch("app.communities_social.views_pages.get_db_session", return_value=_database((creator, creator_user))),
            patch("app.communities_social.views_pages.render") as render,
        ):
            render.return_value = MagicMock(status_code=200)
            response = creator_profile.__wrapped__(self.request, "Ryven")

        self.assertEqual(response.status_code, 200)
        template = render.call_args.args[1]
        context = render.call_args.args[2]
        self.assertEqual(template, "questlog_web/creator_public_profile.html")
        self.assertEqual(context["creator_categories"], ["Streamer", "Guide Maker"])
        self.assertEqual(context["creator_games"], ["Elden Ring", "Remnant 2"])
        self.assertEqual([slot["day_label"] for slot in context["creator_schedule"]], ["Mon", "Wed"])
        self.assertTrue(context["is_live"])
        self.assertEqual(context["latest_video_url"], "https://www.youtube.com/watch?v=abc_123-XYZ")
        self.assertEqual([link["key"] for link in context["platform_links"]], ["twitch", "youtube"])
        self.assertIsInstance(context["creator"], dict)
        self.assertIsInstance(context["creator_user"], dict)
        self.assertNotIn("twitch_access_token", context["creator"])
        self.assertEqual(
            context["creator_og_image_url"],
            "http://testserver/media/creators/ryven.png",
        )

    def test_creator_page_is_read_only(self):
        request = RequestFactory().post("/creators/Ryven/")
        request.web_user = None
        response = creator_profile.__wrapped__(request, "Ryven")
        self.assertEqual(response.status_code, 405)

    def test_creator_page_accepts_head_requests(self):
        request = RequestFactory().head("/creators/Ryven/")
        request.web_user = None
        with (
            patch(
                "app.communities_social.views_pages.get_db_session",
                return_value=_database((_creator(), _user())),
            ),
            patch("app.communities_social.views_pages.render") as render,
        ):
            render.return_value = MagicMock(status_code=200)
            response = creator_profile.__wrapped__(request, "Ryven")
        self.assertEqual(response.status_code, 200)

    def test_non_discoverable_creator_is_hidden_from_other_people(self):
        hidden_states = (
            (_creator(allow_discovery=False), _user(), "creator discovery"),
            (_creator(), _user(is_banned=True), "banned"),
            (_creator(), _user(is_disabled=True), "disabled"),
            (_creator(), _user(is_hidden=True), "hidden"),
            (_creator(), _user(allow_discovery=False), "user discovery"),
        )
        for creator, creator_user, label in hidden_states:
            with self.subTest(state=label), patch(
                "app.communities_social.views_pages.get_db_session",
                return_value=_database((creator, creator_user)),
            ):
                with self.assertRaises(Http404):
                    creator_profile.__wrapped__(self.request, "Ryven")

    def test_missing_creator_returns_the_same_404_as_hidden_creator(self):
        with patch(
            "app.communities_social.views_pages.get_db_session",
            return_value=_database(None),
        ):
            with self.assertRaises(Http404):
                creator_profile.__wrapped__(self.request, "Missing")

    def test_owner_can_preview_non_discoverable_page(self):
        creator = _creator(allow_discovery=False)
        creator_user = _user()
        self.request.web_user = _user()
        with (
            patch("app.communities_social.views_pages.get_db_session", return_value=_database((creator, creator_user))),
            patch("app.communities_social.views_pages.render") as render,
        ):
            render.return_value = MagicMock(status_code=200)
            creator_profile.__wrapped__(self.request, "Ryven")
        self.assertTrue(render.call_args.args[2]["is_preview"])

    def test_staff_can_preview_non_discoverable_page(self):
        self.request.web_user = _user(id=99, username="Moderator", is_mod=True)
        with (
            patch(
                "app.communities_social.views_pages.get_db_session",
                return_value=_database((_creator(allow_discovery=False), _user())),
            ),
            patch(
                "app.communities_social.views_pages.is_blocked",
                return_value=False,
            ),
            patch("app.communities_social.views_pages.render") as render,
        ):
            render.return_value = MagicMock(status_code=200)
            creator_profile.__wrapped__(self.request, "Ryven")
        self.assertTrue(render.call_args.args[2]["is_preview"])

    def test_blocked_viewer_cannot_open_creator_page(self):
        self.request.web_user = _user(id=99, username="Other")
        with (
            patch(
                "app.communities_social.views_pages.get_db_session",
                return_value=_database((_creator(), _user())),
            ),
            patch("app.communities_social.views_pages.is_blocked", return_value=True),
        ):
            with self.assertRaises(Http404):
                creator_profile.__wrapped__(self.request, "Ryven")

    def test_current_game_respects_public_steam_and_nsfw_gates(self):
        creator = _creator()
        creator_user = _user()
        with (
            patch(
                "app.communities_social.views_pages.get_db_session",
                return_value=_database((creator, creator_user)),
            ),
            patch(
                "app.communities_social.views_profile._is_game_nsfw",
                return_value=True,
            ),
            patch("app.communities_social.views_pages.render") as render,
        ):
            render.return_value = MagicMock(status_code=200)
            creator_profile.__wrapped__(self.request, "Ryven")
        self.assertIsNone(render.call_args.args[2]["creator_user"]["current_game"])

    def test_platform_links_reject_wrong_hosts_and_credentials(self):
        self.assertIsNone(_safe_https_url("javascript:alert(1)"))
        self.assertIsNone(_safe_https_url("http://twitch.tv/ryven", ("twitch.tv",)))
        self.assertIsNone(_safe_https_url("https://twitch.tv.evil.example/ryven", ("twitch.tv",)))
        self.assertIsNone(_safe_https_url("https://evil.com\\.twitch.tv/ryven", ("twitch.tv",)))
        parsed_with_credentials = SimpleNamespace(
            scheme="https",
            hostname="twitch.tv",
            username="name",
            password="value",
        )
        with patch(
            "app.communities_social.views_pages.urlsplit",
            return_value=parsed_with_credentials,
        ):
            self.assertIsNone(
                _safe_https_url("https://twitch.tv/ryven", ("twitch.tv",))
            )
        self.assertEqual(
            _safe_https_url("https://www.twitch.tv/ryven", ("twitch.tv",)),
            "https://www.twitch.tv/ryven",
        )

    def test_creator_images_reject_media_path_escapes(self):
        for value in (
            "/media/../api/logout/",
            "/media/%2e%2e/api/logout/",
            "/media/..\\api/logout/",
            "/media//api/logout/",
            "/media/avatar.png?next=/api/logout/",
            "/media/avatar.png#fragment",
        ):
            with self.subTest(value=value):
                self.assertIsNone(_safe_creator_image(value))
        self.assertEqual(
            _safe_creator_image("/media/avatars/ryven.png"),
            "/media/avatars/ryven.png",
        )

    def test_schedule_rejects_invalid_times(self):
        value = json.dumps([
            {"day": 0, "start": "18:30", "end": "22:30"},
            {"day": 7, "start": "18:30", "end": "22:30"},
            {"day": 2, "start": "99:00", "end": "22:30"},
            {"day": True, "start": "18:30", "end": "22:30"},
            {"day": 2, "start": "9:5", "end": "22:30"},
        ])
        self.assertEqual([slot["day_label"] for slot in _schedule(value)], ["Sun"])

    def test_hostile_creator_fields_render_escaped_and_private_fields_stay_out(self):
        creator = _creator(
            display_name='<script>alert("name")</script>',
            bio='<img src=x onerror="alert(1)">',
            avatar_url="/media/../api/logout/",
            banner_url="/media/%2e%2e/api/logout/",
            twitch_url="https://evil.com\\.twitch.tv/ryven",
            latest_youtube_video_title='<script>alert("video")</script>',
        )
        creator.twitch_access_token = "encrypted-private-token"
        creator_user = _user(live_title='<script>alert("live")</script>')

        def render_template(request, template_name, context):
            return HttpResponse(render_to_string(template_name, context, request=request))

        with (
            patch(
                "app.communities_social.views_pages.get_db_session",
                return_value=_database((creator, creator_user)),
            ),
            patch(
                "app.communities_social.views_pages.render",
                side_effect=render_template,
            ),
            patch(
                "app.context_processors._get_emoji_map_json",
                return_value="{}",
            ),
        ):
            response = creator_profile.__wrapped__(self.request, "Ryven")

        body = response.content.decode("utf-8")
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("<script>alert", body)
        self.assertNotIn('<img src=x onerror="alert(1)">', body)
        self.assertNotIn("evil.com", body)
        self.assertNotIn("encrypted-private-token", body)
        self.assertIn("&lt;script&gt;alert", body)
        self.assertIn("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;", body)
