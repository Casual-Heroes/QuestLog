import json
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import RequestFactory, SimpleTestCase

from app.questlog_web.api_v1_progression import (
    ProgressionAPIError,
    _validate_discord_event,
    api_v1_progression_events,
)
from app.questlog_web.lfg_api_auth import APIPrincipal


class Phase5ProgressionValidationTests(SimpleTestCase):
    def valid_payload(self, **overrides):
        payload = {
            "provider": "discord",
            "provider_user_id": "123456789012345678",
            "provider_guild_id": "234567890123456789",
            "event_type": "discord_message",
            "evidence_id": "message:345678901234567890",
            "occurred_at": 1_786_737_600,
        }
        payload.update(overrides)
        return payload

    def test_provider_cannot_submit_authoritative_progression_values(self):
        with self.assertRaises(ProgressionAPIError) as context:
            _validate_discord_event(
                self.valid_payload(xp=500), now=1_786_737_600
            )
        self.assertEqual(context.exception.code, "authoritative_values_not_accepted")

    def test_unknown_event_never_falls_back_to_message_xp(self):
        with self.assertRaises(ProgressionAPIError) as context:
            _validate_discord_event(
                self.valid_payload(event_type="discord_command"),
                now=1_786_737_600,
            )
        self.assertEqual(context.exception.code, "unsupported_event_type")

    def test_stable_evidence_produces_same_private_ledger_reference(self):
        first = _validate_discord_event(self.valid_payload(), now=1_786_737_600)
        second = _validate_discord_event(self.valid_payload(), now=1_786_737_601)
        self.assertEqual(first["ledger_ref"], second["ledger_ref"])
        self.assertNotIn(first["evidence_id"], first["ledger_ref"])

    def test_progression_namespace_wildcard_is_supported(self):
        principal = APIPrincipal(
            key="client:test", actor=None, scopes=frozenset({"progression:*"})
        )
        self.assertTrue(principal.has_scope("progression:write"))
        self.assertFalse(principal.has_scope("lfg:write"))


class Phase5ProgressionEndpointTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.principal = APIPrincipal(
            key="client:warden",
            actor=SimpleNamespace(id=1),
            scopes=frozenset({"progression:write"}),
            client_key="warden",
            is_token=True,
        )

    def request(self):
        return self.factory.post(
            "/api/v1/progression/events/",
            data=json.dumps({
                "provider": "discord",
                "provider_user_id": "123456789012345678",
                "provider_guild_id": "234567890123456789",
                "event_type": "discord_message",
                "evidence_id": "message:345678901234567890",
                "occurred_at": int(__import__("time").time()),
            }),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer qlp_test_token_long_enough",
            HTTP_IDEMPOTENCY_KEY="discord-message-345678901234567890",
        )

    @patch("app.questlog_web.api_v1_progression.remember_idempotent_response")
    @patch("app.questlog_web.api_v1_progression.replay_idempotent_response")
    @patch("app.questlog_web.api_v1_progression.resolve_api_principal")
    @patch("app.questlog_web.api_v1_progression.award_xp", return_value=2)
    @patch("app.questlog_web.api_v1_progression.get_db_session")
    def test_linked_discord_event_uses_authoritative_award_service(
        self, get_session, award, resolve, replay, remember
    ):
        resolve.return_value = self.principal
        replay.return_value = ("key", "fingerprint", None)
        db = MagicMock()
        db.execute.return_value.fetchone.side_effect = [
            (91,),
            (7, 98, 3, 40),
            (100, 4, 45),
        ]
        get_session.return_value.__enter__.return_value = db

        response = api_v1_progression_events(self.request())

        self.assertEqual(response.status_code, 200)
        award.assert_called_once()
        args, kwargs = award.call_args
        self.assertEqual(args[:2], (7, "discord_message"))
        self.assertEqual(kwargs["source"], "discord")
        self.assertNotIn("345678901234567890", kwargs["ref_id"])
        body = json.loads(response.content)
        self.assertTrue(body["data"]["identity_linked"])
        self.assertEqual(body["data"]["current_xp"], 100)
        self.assertEqual(body["data"]["previous_level"], 3)
        self.assertEqual(body["data"]["current_level"], 4)
        self.assertTrue(body["data"]["level_changed"])

    @patch("app.questlog_web.api_v1_progression.remember_idempotent_response")
    @patch("app.questlog_web.api_v1_progression.replay_idempotent_response")
    @patch("app.questlog_web.api_v1_progression.resolve_api_principal")
    @patch("app.questlog_web.api_v1_progression.award_xp")
    @patch("app.questlog_web.api_v1_progression.get_db_session")
    def test_unlinked_discord_identity_is_not_awarded(
        self, get_session, award, resolve, replay, remember
    ):
        resolve.return_value = self.principal
        replay.return_value = ("key", "fingerprint", None)
        db = MagicMock()
        db.execute.return_value.fetchone.side_effect = [(91,), None]
        get_session.return_value.__enter__.return_value = db

        response = api_v1_progression_events(self.request())

        self.assertEqual(response.status_code, 202)
        award.assert_not_called()
        body = json.loads(response.content)
        self.assertFalse(body["data"]["identity_linked"])
        self.assertIsNone(body["data"]["current_level"])

    @patch("app.questlog_web.api_v1_progression.remember_idempotent_response")
    @patch("app.questlog_web.api_v1_progression.replay_idempotent_response")
    @patch("app.questlog_web.api_v1_progression.resolve_api_principal")
    @patch("app.questlog_web.api_v1_progression.award_legacy", return_value=5)
    @patch("app.questlog_web.api_v1_progression.get_db_session")
    def test_discord_legacy_evidence_uses_authoritative_legacy_service(
        self, get_session, award, resolve, replay, remember
    ):
        resolve.return_value = self.principal
        replay.return_value = ("key", "fingerprint", None)
        db = MagicMock()
        db.execute.return_value.fetchone.side_effect = [
            (91,),
            (7, 100, 4, 45),
            (100, 4, 45),
        ]
        get_session.return_value.__enter__.return_value = db
        request = self.request()
        payload = json.loads(request.body)
        payload["event_type"] = "comment_helpful"
        payload["evidence_id"] = "star:345678901234567890:456789012345678901"
        request = self.factory.post(
            "/api/v1/progression/events/", data=json.dumps(payload),
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer qlp_test_token_long_enough",
            HTTP_IDEMPOTENCY_KEY="discord-star-345678901234567890",
        )

        response = api_v1_progression_events(request)

        self.assertEqual(response.status_code, 200)
        award.assert_called_once()
        body = json.loads(response.content)
        self.assertEqual(body["data"]["ledger"], "legacy")
        self.assertEqual(body["data"]["awarded_legacy"], 5)
