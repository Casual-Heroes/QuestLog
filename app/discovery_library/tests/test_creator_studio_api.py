import json
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from app.discovery_library.views_discovery import api_creators
from app.questlog_web.models import WebCreatorProfile


@contextmanager
def _database(profile):
    db = MagicMock()
    db.query.return_value.filter_by.return_value.first.return_value = profile
    yield db


class CreatorStudioApiTests(SimpleTestCase):
    def _request(self, payload, *, verified=True):
        request = RequestFactory().post(
            "/api/creators/",
            data=json.dumps(payload),
            content_type="application/json",
        )
        request.web_user = SimpleNamespace(
            id=7,
            email_verified=verified,
            twitch_username=None,
            youtube_channel_name=None,
        )
        return request

    def test_profile_writes_require_a_verified_creator(self):
        request = self._request({"display_name": "Ryven"}, verified=False)
        response = api_creators.__wrapped__.__wrapped__(request)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(json.loads(response.content)["code"], "verify_email")

    def test_save_is_scoped_to_the_signed_in_creator_and_validates_schedule(self):
        profile = WebCreatorProfile(
            id=4,
            user_id=7,
            display_name="Old name",
            twitch_user_id="twitch-1",
            youtube_channel_id="youtube-1",
            created_at=1,
            updated_at=1,
        )
        payload = {
            "display_name": "Ryven",
            "bio": "Updated bio",
            "categories": ["Streamer", "not-a-real-type"],
            "games": ["Elden Ring", "Elden Ring"],
            "allow_discovery": True,
            "stream_timezone": "America/New_York",
            "stream_schedule": [
                {"day": 1, "start": "18:00", "end": "22:00"},
                {"day": 2, "start": "99:00", "end": "22:00"},
                "not-a-slot",
            ],
        }
        database = _database(profile)
        with patch(
            "app.discovery_library.views_discovery.get_db_session",
            return_value=database,
        ):
            response = api_creators.__wrapped__.__wrapped__(self._request(payload))

        self.assertEqual(response.status_code, 200)
        self.assertEqual(profile.user_id, 7)
        self.assertEqual(profile.display_name, "Ryven")
        self.assertEqual(json.loads(profile.categories), ["Streamer"])
        self.assertEqual(json.loads(profile.games), ["Elden Ring"])
        self.assertEqual(
            json.loads(profile.stream_schedule),
            [{"day": 1, "start": "18:00", "end": "22:00"}],
        )
