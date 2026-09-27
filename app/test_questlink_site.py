import os
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve

from app.questlog_web.questlink_schema import DDL, SCHEMA_VERSION
from app.questlog_web.questlink_service import (
    QUESTLINK_CLIENT,
    QUESTLINK_CLIENT_VERSION,
    QuestLinkServiceError,
    authenticate_device_request,
    decrypt_signing_secret,
    encrypt_signing_secret,
    exchange_auth_grant,
    queue_simulator_ticket,
    validate_auth_request,
)
from app.questlog_web.questlink_protocol import sign_device_request
from app.questlog_web.views_pages import listener_auth_page
from app.questlog_web.views_questlink import (
    _ticket_delivery,
    _validated_revoke_payload,
    api_questlink_auth_exchange,
)


class _Result:
    def __init__(self, *, row=None, mapping=None, rowcount=1):
        self._row = row
        self._mapping = mapping
        self.rowcount = rowcount

    def fetchone(self):
        return self._row

    class _Mappings:
        def __init__(self, value):
            self.value = value

        def first(self):
            return self.value

    def mappings(self):
        return self._Mappings(self._mapping)


class _ExchangeDB:
    def __init__(self, grant, existing=None):
        self.grant = grant
        self.existing = existing
        self.calls = []

    def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        self.calls.append((sql, params or {}))
        if "FROM web_questlink_auth_grants" in sql:
            return _Result(mapping=self.grant)
        if "UPDATE web_questlink_auth_grants" in sql:
            return _Result(rowcount=1)
        if "SELECT id FROM web_questlink_devices" in sql:
            return _Result(row=self.existing)
        return _Result(rowcount=1)


class _DeviceDB:
    def __init__(self, encrypted_secret):
        self.encrypted_secret = encrypted_secret
        self.nonces = set()
        self.calls = []

    def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        params = params or {}
        self.calls.append((sql, params))
        if "FROM web_questlink_devices d JOIN web_users" in sql:
            mapping = {
                "id": 9,
                "user_id": 42,
                "device_id": "windows-00112233445566778899aabbccddeeff",
                "client_version": 5,
                "signing_secret_encrypted": self.encrypted_secret,
                "username": "Ryven",
            }
            return _Result(mapping=mapping)
        if "INSERT IGNORE INTO web_questlink_request_nonces" in sql:
            key = (params["device_id"], params["nonce_hash"])
            if key in self.nonces:
                return _Result(rowcount=0)
            self.nonces.add(key)
            return _Result(rowcount=1)
        return _Result(rowcount=1)


class _QueueDB:
    def __init__(self, encrypted_secret):
        self.encrypted_secret = encrypted_secret
        self.insert = None

    def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        if "SELECT d.id, d.user_id, d.device_id" in sql:
            return _Result(mapping={
                "id": 9,
                "user_id": 42,
                "device_id": "windows-00112233445566778899aabbccddeeff",
                "signing_secret_encrypted": self.encrypted_secret,
            })
        if "INSERT INTO web_questlink_tickets" in sql:
            self.insert = dict(params or {})
        return _Result(rowcount=1)


class QuestLinkSiteFoundationTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.state = "s" * 43
        self.challenge = "c" * 43

    def test_schema_defines_all_foundation_tables(self):
        joined = "\n".join(DDL)
        self.assertEqual(SCHEMA_VERSION, 2)
        for table in (
            "web_questlink_auth_grants",
            "web_questlink_devices",
            "web_questlink_request_nonces",
            "web_questlink_tickets",
            "web_questlink_receipts",
            "web_questlink_ticket_settlements",
        ):
            self.assertIn(table, joined)

    def test_questlink_routes_are_registered(self):
        expected = {
            "/api/questlink/auth/exchange/": "api_questlink_auth_exchange",
            "/api/questlink/devices/": "api_questlink_devices",
            "/api/questlink/devices/revoke-all/": "api_questlink_devices_revoke_all",
            "/api/questlink/devices/windows-00112233445566778899aabbccddeeff/revoke/": "api_questlink_account_device_revoke",
            "/v1/questlink/tickets/next": "api_questlink_ticket_next",
            "/v1/questlink/receipts": "api_questlink_receipts",
            "/v1/questlink/devices/revoke": "api_questlink_device_revoke",
        }
        for path, name in expected.items():
            with self.subTest(path=path):
                self.assertEqual(resolve(path).url_name, name)

    def test_auth_request_requires_questlink_and_pkce_s256(self):
        self.assertEqual(
            validate_auth_request(
                state=self.state,
                code_challenge=self.challenge,
                code_challenge_method="S256",
                client=QUESTLINK_CLIENT,
            ),
            (self.state, self.challenge),
        )
        with self.assertRaises(QuestLinkServiceError):
            validate_auth_request(
                state=self.state,
                code_challenge=self.challenge,
                code_challenge_method="plain",
                client=QUESTLINK_CLIENT,
            )

    def test_revoke_payload_is_versioned_and_bound_to_authenticated_device(self):
        device_id = "windows-00112233445566778899aabbccddeeff"
        payload = {
            "protocol_version": 1,
            "client_version": QUESTLINK_CLIENT_VERSION,
            "device_id": device_id,
        }
        self.assertEqual(
            _validated_revoke_payload(
                payload, authenticated_device_id=device_id
            ),
            payload,
        )
        for invalid in (
            {},
            {**payload, "unknown": True},
            {**payload, "protocol_version": 2},
            {**payload, "client_version": QUESTLINK_CLIENT_VERSION + 1},
            {**payload, "device_id": "windows-ffeeddccbbaa99887766554433221100"},
        ):
            with self.subTest(payload=invalid):
                with self.assertRaises(QuestLinkServiceError):
                    _validated_revoke_payload(
                        invalid, authenticated_device_id=device_id
                    )

    def test_poll_delivery_uses_the_exact_client_envelope(self):
        response = _ticket_delivery({"ticket_id": "ticket-001"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            __import__("json").loads(response.content),
            {"ticket": {"ticket_id": "ticket-001"}},
        )
        self.assertEqual(response["Cache-Control"], "no-store")

    def test_logged_out_questlink_auth_preserves_pkce_parameters(self):
        request = self.factory.get("/listener/auth/", {
            "client": QUESTLINK_CLIENT,
            "state": self.state,
            "code_challenge": self.challenge,
            "code_challenge_method": "S256",
        })
        request.session = {}
        response = listener_auth_page(request)

        self.assertEqual(response.status_code, 302)
        self.assertIn("client%3Dquestlink-windows", response.url)
        self.assertIn("code_challenge%3D", response.url)

    def test_unknown_desktop_client_cannot_fall_back_to_listener_auth(self):
        request = self.factory.get("/listener/auth/", {
            "client": "unknown-desktop",
            "state": self.state,
            "code_challenge": self.challenge,
            "code_challenge_method": "S256",
        })
        request.session = {"web_user_id": 42}
        response = listener_auth_page(request)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            __import__("json").loads(response.content)["error"],
            "unsupported_client",
        )

    def test_credential_encryption_round_trip(self):
        key = Fernet.generate_key().decode("ascii")
        secret = b"z" * 32
        with patch.dict(os.environ, {
            "QUESTLINK_CREDENTIAL_ENCRYPTION_KEY": key,
        }):
            encrypted = encrypt_signing_secret(secret)
            self.assertNotIn(secret.decode("ascii"), encrypted)
            self.assertEqual(decrypt_signing_secret(encrypted), secret)

    def test_exchange_consumes_grant_and_returns_bound_credentials(self):
        from app.questlog_web.questlink_protocol import pkce_s256_challenge

        verifier = "V" * 43
        grant = {
            "id": 7,
            "user_id": 42,
            "state_hash": __import__("hashlib").sha256(
                self.state.encode("utf-8")
            ).hexdigest(),
            "pkce_challenge": pkce_s256_challenge(verifier),
            "client": QUESTLINK_CLIENT,
            "expires_at": 1_800_000_060,
            "consumed_at": None,
            "username": "Ryven",
        }
        db = _ExchangeDB(grant)
        key = Fernet.generate_key().decode("ascii")
        with patch.dict(os.environ, {
            "QUESTLINK_CREDENTIAL_ENCRYPTION_KEY": key,
        }):
            result = exchange_auth_grant(
                db,
                code="A" * 43,
                code_verifier=verifier,
                state=self.state,
                device_id="windows-00112233445566778899aabbccddeeff",
                device_name="QuestLink Windows",
                client=QUESTLINK_CLIENT,
                client_version=QUESTLINK_CLIENT_VERSION,
                now=1_800_000_000,
            )
        self.assertTrue(result["ok"])
        self.assertEqual(result["username"], "Ryven")
        self.assertEqual(
            result["device_id"],
            "windows-00112233445566778899aabbccddeeff",
        )
        self.assertTrue(result["device_token"].startswith("qlt_"))
        self.assertTrue(result["signing_secret"])
        self.assertTrue(any(
            "UPDATE web_questlink_auth_grants" in sql for sql, _ in db.calls
        ))

    def test_exchange_endpoint_rejects_non_json_without_database_access(self):
        request = self.factory.post(
            "/api/questlink/auth/exchange/", data="not-json",
            content_type="text/plain",
        )
        response = api_questlink_auth_exchange(request)
        self.assertEqual(response.status_code, 415)
        self.assertEqual(
            __import__("json").loads(response.content)["error"],
            "unsupported_media_type",
        )

    def test_signed_device_request_is_authenticated_once(self):
        secret = b"q" * 32
        key = Fernet.generate_key().decode("ascii")
        body = b'{"protocol_version":1}'
        signed = sign_device_request(
            secret=secret,
            method="POST",
            path="/v1/questlink/tickets/next",
            timestamp=1_800_000_000,
            nonce="bm9uY2Utbm9uY2Utbm9uY2U",
            device_id="windows-00112233445566778899aabbccddeeff",
            body=body,
        )
        request = self.factory.post(
            "/v1/questlink/tickets/next",
            data=body,
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer qlt_" + "A" * 43,
            HTTP_X_QUESTLINK_DEVICE=(
                "windows-00112233445566778899aabbccddeeff"
            ),
            HTTP_X_QUESTLINK_TIMESTAMP="1800000000",
            HTTP_X_QUESTLINK_NONCE="bm9uY2Utbm9uY2Utbm9uY2U",
            HTTP_X_QUESTLINK_BODY_SHA256=signed["body_sha256"],
            HTTP_X_QUESTLINK_SIGNATURE=signed["signature"],
        )
        with patch.dict(os.environ, {
            "QUESTLINK_CREDENTIAL_ENCRYPTION_KEY": key,
        }):
            encrypted = encrypt_signing_secret(secret)
            db = _DeviceDB(encrypted)
            device = authenticate_device_request(
                db, request, now=1_800_000_000,
            )
            self.assertEqual(device["id"], 9)
            with self.assertRaises(QuestLinkServiceError) as raised:
                authenticate_device_request(db, request, now=1_800_000_000)
        self.assertEqual(raised.exception.code, "request_replayed")

    def test_zero_cost_simulator_ticket_is_signed_and_queued(self):
        secret = b"q" * 32
        key = Fernet.generate_key().decode("ascii")
        with patch.dict(os.environ, {
            "QUESTLINK_CREDENTIAL_ENCRYPTION_KEY": key,
        }):
            db = _QueueDB(encrypt_signing_secret(secret))
            ticket = queue_simulator_ticket(
                db,
                device_id="windows-00112233445566778899aabbccddeeff",
                capability_id="ms2.second_wind",
                parameters={"health_percent": 15},
                now=1_800_000_000,
            )
        self.assertEqual(ticket["hero_points_reserved"], 0)
        self.assertEqual(ticket["expires_at"], 1_800_000_060)
        self.assertIsNotNone(db.insert)
        self.assertEqual(db.insert["device_record_id"], 9)
        self.assertIn('"signature"', db.insert["ticket_json"])
