import base64
import hashlib
import json
from unittest import TestCase, mock

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.warden_api_client import warden_api_request


def b64url(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


class WardenApiClientTests(TestCase):
    def setUp(self):
        self.private_key = Ed25519PrivateKey.generate()
        private_bytes = self.private_key.private_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PrivateFormat.Raw,
            encryption_algorithm=serialization.NoEncryption(),
        )
        self.signing_env = {
            "WARDEN_API_SIGNING_KEY_ID": "questlog-web-test",
            "WARDEN_API_SIGNING_PRIVATE_KEY": b64url(private_bytes),
        }

    @mock.patch("app.warden_api_client.requests.request")
    def test_request_signature_binds_route_body_scope_and_actor(self, request_mock):
        with mock.patch.dict("os.environ", self.signing_env, clear=False):
            warden_api_request(
                "POST",
                "http://localhost:8001/mod/ban",
                scope="moderation.write",
                actor_id="456",
                json_payload={"requester_id": "456", "guild_id": 123},
                timeout=7,
                legacy_token="must-not-be-used",
            )

        _, url = request_mock.call_args.args
        kwargs = request_mock.call_args.kwargs
        headers = kwargs["headers"]
        body = kwargs["data"]
        canonical = "\n".join((
            "v1",
            headers["X-Warden-Key-Id"],
            headers["X-Warden-Timestamp"],
            headers["X-Warden-Nonce"],
            headers["X-Warden-Scope"],
            headers["X-Warden-Actor-Id"],
            "POST",
            "/mod/ban",
            hashlib.sha256(body).hexdigest(),
        )).encode("utf-8")
        signature = base64.b64decode(
            headers["X-Warden-Signature"]
            + "=" * (-len(headers["X-Warden-Signature"]) % 4),
            altchars=b"-_",
        )
        self.private_key.public_key().verify(signature, canonical)

        self.assertEqual(url, "http://localhost:8001/mod/ban")
        self.assertEqual(json.loads(body), {"guild_id": 123, "requester_id": "456"})
        self.assertNotIn("Authorization", headers)
        self.assertEqual(kwargs["timeout"], 7)

    @mock.patch("app.warden_api_client.requests.request")
    def test_legacy_bearer_remains_available_during_migration(self, request_mock):
        with mock.patch.dict(
            "os.environ",
            {"WARDEN_API_SIGNING_KEY_ID": "", "WARDEN_API_SIGNING_PRIVATE_KEY": ""},
            clear=False,
        ):
            warden_api_request(
                "GET",
                "http://localhost:8001/api/guilds",
                scope="guilds.read",
                legacy_token="a" * 32,
            )

        headers = request_mock.call_args.kwargs["headers"]
        self.assertEqual(headers["Authorization"], f"Bearer {'a' * 32}")
        self.assertNotIn("X-Warden-Signature", headers)

    @mock.patch("app.warden_api_client.requests.request")
    def test_partial_signing_configuration_fails_closed(self, request_mock):
        with mock.patch.dict(
            "os.environ",
            {"WARDEN_API_SIGNING_KEY_ID": "questlog-web-test", "WARDEN_API_SIGNING_PRIVATE_KEY": ""},
            clear=False,
        ):
            with self.assertRaisesRegex(RuntimeError, "configured together"):
                warden_api_request(
                    "GET",
                    "http://localhost:8001/api/guilds",
                    scope="guilds.read",
                    legacy_token="a" * 32,
                )

        request_mock.assert_not_called()

    def test_query_strings_and_unknown_scopes_are_rejected(self):
        with self.assertRaises(ValueError):
            warden_api_request(
                "GET",
                "http://localhost:8001/api/guilds?all=true",
                scope="guilds.read",
                legacy_token="a" * 32,
            )
        with self.assertRaises(ValueError):
            warden_api_request(
                "GET",
                "http://localhost:8001/api/guilds",
                scope="admin.everything",
                legacy_token="a" * 32,
            )
