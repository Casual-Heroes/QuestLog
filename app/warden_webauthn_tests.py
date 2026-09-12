import base64
import hashlib
import json
import os
import struct
import tempfile
import unittest
from unittest.mock import MagicMock, patch

import cbor2
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, ed25519
from webauthn import verify_authentication_response, verify_registration_response
from webauthn.helpers import bytes_to_base64url

from app.warden import (
    WardenContractError,
    load_webauthn_configuration,
    role_execution_available,
    verify_receipt_signature,
)
from app.warden.schema import DDL
from app.warden.webauthn_approvals import (
    WebAuthnConfiguration,
    _load_receipt_signer,
    begin_passkey_management,
    webauthn_approvals_available,
)


def _client_data(kind, challenge, origin):
    return json.dumps({
        "type": kind,
        "challenge": bytes_to_base64url(challenge),
        "origin": origin,
        "crossOrigin": False,
    }, separators=(",", ":")).encode("utf-8")


class WebAuthnApprovalTests(unittest.TestCase):
    def test_origin_must_be_https_and_within_rp_id(self):
        with patch.dict(os.environ, {
            "WARDEN_APPROVAL_RP_ID": "casual-heroes.com",
            "WARDEN_APPROVAL_ORIGIN": "http://questlog.casual-heroes.com",
        }, clear=False):
            with self.assertRaisesRegex(WardenContractError, "HTTPS"):
                load_webauthn_configuration()
        with patch.dict(os.environ, {
            "WARDEN_APPROVAL_RP_ID": "casual-heroes.com",
            "WARDEN_APPROVAL_ORIGIN": "https://attacker.example",
        }, clear=False):
            with self.assertRaisesRegex(WardenContractError, "outside"):
                load_webauthn_configuration()

    def test_signing_key_requires_safe_permissions_and_ed25519(self):
        private_key = ed25519.Ed25519PrivateKey.generate()
        pem = private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        with tempfile.NamedTemporaryFile() as key_file:
            key_file.write(pem)
            key_file.flush()
            os.chmod(key_file.name, 0o600)
            with patch.dict(os.environ, {"WARDEN_RECEIPT_SIGNING_KEY_FILE": key_file.name}):
                signer, key_id = _load_receipt_signer()
                self.assertTrue(key_id.startswith("ed25519:"))
                digest = hashlib.sha256(b"receipt").hexdigest()
                signature = base64.urlsafe_b64encode(
                    signer.sign(digest.encode("ascii"))
                ).decode("ascii")
                public_key = signer.public_key().public_bytes(
                    serialization.Encoding.Raw, serialization.PublicFormat.Raw,
                )
                self.assertTrue(verify_receipt_signature(
                    public_key_bytes=public_key,
                    receipt_digest=digest,
                    server_signature=signature,
                ))
                self.assertFalse(verify_receipt_signature(
                    public_key_bytes=public_key,
                    receipt_digest="0" * 64,
                    server_signature=signature,
                ))
                os.chmod(key_file.name, 0o644)
                with self.assertRaisesRegex(WardenContractError, "permissions"):
                    _load_receipt_signer()

    def test_activation_requires_flag_config_and_signer(self):
        private_key = ed25519.Ed25519PrivateKey.generate()
        pem = private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        with tempfile.NamedTemporaryFile() as key_file:
            key_file.write(pem)
            key_file.flush()
            os.chmod(key_file.name, 0o600)
            values = {
                "WARDEN_WEBAUTHN_APPROVALS_AVAILABLE": "true",
                "WARDEN_APPROVAL_RP_ID": "casual-heroes.com",
                "WARDEN_APPROVAL_ORIGIN": "https://questlog.casual-heroes.com",
                "WARDEN_RECEIPT_SIGNING_KEY_FILE": key_file.name,
            }
            with patch.dict(os.environ, values):
                self.assertTrue(webauthn_approvals_available())

    def test_schema_contains_replay_and_counter_storage(self):
        schema = "\n".join(DDL)
        self.assertIn("warden_webauthn_credentials", schema)
        self.assertIn("warden_webauthn_challenge_consumptions", schema)
        self.assertIn("warden_webauthn_credential_uses", schema)
        self.assertIn("warden_webauthn_management_authorizations", schema)
        self.assertIn("warden_webauthn_management_consumptions", schema)
        self.assertIn("warden_webauthn_credential_state_events", schema)
        self.assertIn("management_authorization_id", schema)
        self.assertIn("purpose VARCHAR(40) NOT NULL", schema)
        self.assertIn("UNIQUE KEY uq_warden_webauthn_challenge_consumed", schema)
        self.assertEqual(
            schema.count("CREATE TABLE IF NOT EXISTS warden_user_entitlement_state_events"), 1,
        )

    def test_role_executor_defaults_off(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(role_execution_available())

    def test_passkey_management_rejects_unknown_action(self):
        with patch(
            "app.warden.webauthn_approvals._require_available",
            return_value=WebAuthnConfiguration(
                rp_id="casual-heroes.com",
                origin="https://questlog.casual-heroes.com",
            ),
        ):
            with self.assertRaisesRegex(WardenContractError, "not allowed"):
                begin_passkey_management(
                    MagicMock(), actor_id="human:1", action="passkey.export",
                )

    def test_passkey_management_cannot_revoke_last_active_passkey(self):
        connection = MagicMock()
        connection.execute.return_value.mappings.return_value.all.return_value = [{
            "credential_id": b"credential-one",
            "credential_id_hash": hashlib.sha256(b"credential-one").hexdigest(),
            "public_key": b"public-key",
            "sign_count": 0,
        }]
        target = hashlib.sha256(b"credential-one").hexdigest()
        with patch(
            "app.warden.webauthn_approvals._require_available",
            return_value=WebAuthnConfiguration(
                rp_id="casual-heroes.com",
                origin="https://questlog.casual-heroes.com",
            ),
        ):
            with self.assertRaisesRegex(WardenContractError, "last active"):
                begin_passkey_management(
                    connection, actor_id="human:1", action="passkey.revoke",
                    target_credential_hash=target,
                )

    def test_passkey_add_authorization_cannot_target_a_credential(self):
        connection = MagicMock()
        connection.execute.return_value.mappings.return_value.all.return_value = [{
            "credential_id": b"credential-one",
            "credential_id_hash": hashlib.sha256(b"credential-one").hexdigest(),
            "public_key": b"public-key",
            "sign_count": 0,
        }]
        with patch(
            "app.warden.webauthn_approvals._require_available",
            return_value=WebAuthnConfiguration(
                rp_id="casual-heroes.com",
                origin="https://questlog.casual-heroes.com",
            ),
        ):
            with self.assertRaisesRegex(WardenContractError, "cannot target"):
                begin_passkey_management(
                    connection, actor_id="human:1", action="passkey.add",
                    target_credential_hash="f" * 64,
                )

    def test_real_library_verifies_uv_registration_and_authentication(self):
        rp_id = "casual-heroes.com"
        origin = "https://questlog.casual-heroes.com"
        credential_id = os.urandom(32)
        registration_challenge = os.urandom(32)
        private_key = ec.generate_private_key(ec.SECP256R1())
        numbers = private_key.public_key().public_numbers()
        cose_key = cbor2.dumps({
            1: 2,
            3: -7,
            -1: 1,
            -2: numbers.x.to_bytes(32, "big"),
            -3: numbers.y.to_bytes(32, "big"),
        })
        registration_auth_data = (
            hashlib.sha256(rp_id.encode()).digest()
            + bytes([0x45])
            + struct.pack(">I", 0)
            + bytes(16)
            + struct.pack(">H", len(credential_id))
            + credential_id
            + cose_key
        )
        registration_client_data = _client_data(
            "webauthn.create", registration_challenge, origin,
        )
        registration = {
            "id": bytes_to_base64url(credential_id),
            "rawId": bytes_to_base64url(credential_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": bytes_to_base64url(registration_client_data),
                "attestationObject": bytes_to_base64url(cbor2.dumps({
                    "fmt": "none", "attStmt": {}, "authData": registration_auth_data,
                })),
            },
            "clientExtensionResults": {},
        }
        registered = verify_registration_response(
            credential=registration,
            expected_challenge=registration_challenge,
            expected_rp_id=rp_id,
            expected_origin=origin,
            require_user_verification=True,
        )
        self.assertTrue(registered.user_verified)

        authentication_challenge = os.urandom(32)
        authentication_client_data = _client_data(
            "webauthn.get", authentication_challenge, origin,
        )
        authentication_auth_data = (
            hashlib.sha256(rp_id.encode()).digest()
            + bytes([0x05])
            + struct.pack(">I", 1)
        )
        signature = private_key.sign(
            authentication_auth_data + hashlib.sha256(authentication_client_data).digest(),
            ec.ECDSA(hashes.SHA256()),
        )
        authentication = {
            "id": bytes_to_base64url(credential_id),
            "rawId": bytes_to_base64url(credential_id),
            "type": "public-key",
            "response": {
                "clientDataJSON": bytes_to_base64url(authentication_client_data),
                "authenticatorData": bytes_to_base64url(authentication_auth_data),
                "signature": bytes_to_base64url(signature),
            },
            "clientExtensionResults": {},
        }
        authenticated = verify_authentication_response(
            credential=authentication,
            expected_challenge=authentication_challenge,
            expected_rp_id=rp_id,
            expected_origin=origin,
            credential_public_key=registered.credential_public_key,
            credential_current_sign_count=0,
            require_user_verification=True,
        )
        self.assertTrue(authenticated.user_verified)
        self.assertEqual(authenticated.new_sign_count, 1)


if __name__ == "__main__":
    unittest.main()
