from pathlib import Path
from types import SimpleNamespace

from django.test import SimpleTestCase

from app.questlog_web.play_together_requests import (
    _platform_payload,
    clean_game_name,
    clean_note,
)


class PlayTogetherRequestContractTests(SimpleTestCase):
    def test_user_text_is_bounded_and_control_characters_are_removed(self):
        self.assertEqual(clean_game_name("  Elden\nRing  "), "Elden Ring")
        self.assertEqual(clean_note("hello\x00\r\nthere"), "hello\nthere")
        self.assertEqual(len(clean_note("x" * 700)), 500)

    def test_platform_payload_contains_only_canonical_request_link(self):
        play_request = SimpleNamespace(
            public_token="safe-token",
            game_name="ELDEN RING",
            note="Ready now",
            status="pending",
        )
        actor = SimpleNamespace(display_name="Requester", username="requester")
        recipient = SimpleNamespace(display_name="Player", username="player")

        payload = _platform_payload(play_request, actor, recipient, "new")

        self.assertEqual(payload["action"], "dm_user")
        self.assertIn("/play-together/requests/safe-token/", payload["url"])
        self.assertNotIn("target_user_id", payload)

    def test_source_contract_keeps_one_request_and_three_independent_channels(self):
        app_root = Path(__file__).resolve().parents[2]
        models = (app_root / "questlog_web" / "models.py").read_text(encoding="utf-8")
        service = (app_root / "lfg" / "play_together_requests.py").read_text(encoding="utf-8")
        settings = (
            app_root / "communities_social" / "templates" / "questlog_web" / "partials" /
            "connected_account_card.html"
        ).read_text(encoding="utf-8")

        self.assertIn("class WebPlayTogetherRequest", models)
        self.assertIn("notify_play_together_questlog", models)
        self.assertIn("notify_play_together_discord", models)
        self.assertIn("notify_play_together_fluxer", models)
        self.assertIn("status == \"pending\"", service)
        self.assertIn('id="notifyPlayTogetherQuestLog"', settings)
        self.assertIn('id="notifyPlayTogetherDiscord"', settings)
        self.assertIn('id="notifyPlayTogetherFluxer"', settings)
