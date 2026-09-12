"""WebAuthn owner verification and signed approval permit issuance.

This module verifies cryptographic ceremonies. It never executes a proposal.
All persistence functions require a caller-managed database transaction.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import stat
import time
from dataclasses import dataclass
from urllib.parse import urlparse

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from sqlalchemy import text
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes
from webauthn.helpers.exceptions import InvalidAuthenticationResponse, InvalidRegistrationResponse
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from .contracts import (
    ApprovalAttestation,
    ExecutionPermit,
    HumanDecision,
    Proposal,
    WardenContractError,
    build_execution_permit,
    chained_receipt_digest,
)


WEBAUTHN_POLICY_VERSION = "webauthn-approval-v1"
CHALLENGE_SECONDS = 300
APPROVAL_SECONDS = 300
PERMIT_SECONDS = 120
MANAGEMENT_AUTHORIZATION_SECONDS = 300
PASSKEY_MANAGEMENT_ACTIONS = frozenset({"passkey.add", "passkey.revoke"})


@dataclass(frozen=True)
class WebAuthnConfiguration:
    rp_id: str
    origin: str
    rp_name: str = "QuestLog Operations"


@dataclass(frozen=True)
class SignedApprovalBundle:
    approval: ApprovalAttestation
    permit: ExecutionPermit
    receipt_id: str
    receipt_digest: str
    signing_key_id: str
    server_signature: str


def load_webauthn_configuration() -> WebAuthnConfiguration:
    rp_id = os.environ.get("WARDEN_APPROVAL_RP_ID", "").strip().lower()
    origin = os.environ.get("WARDEN_APPROVAL_ORIGIN", "").strip().rstrip("/")
    if not rp_id or not origin:
        raise WardenContractError("WebAuthn RP ID and origin are not configured")
    parsed = urlparse(origin)
    if parsed.scheme != "https" or not parsed.hostname or parsed.path not in {"", "/"}:
        raise WardenContractError("WebAuthn approval origin must be an HTTPS origin")
    if parsed.query or parsed.fragment or parsed.username or parsed.password:
        raise WardenContractError("WebAuthn approval origin is invalid")
    hostname = parsed.hostname.lower()
    if hostname != rp_id and not hostname.endswith("." + rp_id):
        raise WardenContractError("WebAuthn origin is outside the configured RP ID")
    return WebAuthnConfiguration(rp_id=rp_id, origin=origin)


def _load_receipt_signer() -> tuple[Ed25519PrivateKey, str]:
    raw_path = os.environ.get("WARDEN_RECEIPT_SIGNING_KEY_FILE", "").strip()
    if not raw_path:
        raise WardenContractError("approval receipt signing key is not configured")
    try:
        descriptor = os.open(raw_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    except OSError as error:
        raise WardenContractError("approval receipt signing key is unavailable") from error
    try:
        details = os.fstat(descriptor)
        if not stat.S_ISREG(details.st_mode) or details.st_mode & 0o077:
            raise WardenContractError("approval receipt signing key permissions are unsafe")
        if details.st_uid not in {0, os.geteuid()}:
            raise WardenContractError("approval receipt signing key owner is invalid")
        if details.st_size <= 0 or details.st_size > 16_384:
            raise WardenContractError("approval receipt signing key size is invalid")
        with os.fdopen(descriptor, "rb") as key_file:
            descriptor = -1
            key_data = key_file.read(16_385)
        private_key = serialization.load_pem_private_key(key_data, password=None)
    except WardenContractError:
        raise
    except Exception as error:
        raise WardenContractError("approval receipt signing key is invalid") from error
    finally:
        if descriptor >= 0:
            os.close(descriptor)
    if not isinstance(private_key, Ed25519PrivateKey):
        raise WardenContractError("approval receipts require an Ed25519 signing key")
    public_bytes = private_key.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw,
    )
    return private_key, "ed25519:" + hashlib.sha256(public_bytes).hexdigest()[:24]


def verify_receipt_signature(
    *, public_key_bytes: bytes, receipt_digest: str, server_signature: str,
) -> bool:
    try:
        signature = base64.urlsafe_b64decode(server_signature.encode("ascii"))
        Ed25519PublicKey.from_public_bytes(public_key_bytes).verify(
            signature, receipt_digest.encode("ascii"),
        )
    except (AttributeError, InvalidSignature, ValueError, TypeError, UnicodeError):
        return False
    return True


def webauthn_approvals_available() -> bool:
    if os.environ.get("WARDEN_WEBAUTHN_APPROVALS_AVAILABLE", "false").lower() != "true":
        return False
    try:
        load_webauthn_configuration()
        _load_receipt_signer()
    except WardenContractError:
        return False
    return True


def _require_available() -> WebAuthnConfiguration:
    if not webauthn_approvals_available():
        raise WardenContractError("WebAuthn approvals are not available")
    return load_webauthn_configuration()


def _new_challenge_id() -> str:
    return "webauthn-challenge:" + secrets.token_urlsafe(18)


def _validated_actor_id(actor_id: str) -> str:
    value = str(actor_id or "")
    if not value.startswith("human:") or not value[6:].isdigit():
        raise WardenContractError("WebAuthn ceremonies require a human actor")
    return value


def _store_challenge(
    connection, *, challenge_id: str, ceremony: str, challenge: bytes,
    actor_id: str, proposal_id: str | None, proposal_digest: str | None,
    config: WebAuthnConfiguration, created_at: int,
    bootstrap_token_hash: str | None = None,
    management_action: str | None = None,
    target_credential_hash: str | None = None,
    management_authorization_id: str | None = None,
) -> None:
    connection.execute(text("""
        INSERT INTO warden_webauthn_challenges
          (challenge_id,ceremony,human_actor_id,proposal_id,proposal_digest,
           management_action,target_credential_hash,management_authorization_id,
           challenge_bytes,challenge_hash,relying_party_id,expected_origin,
           bootstrap_token_hash,policy_version,created_at,expires_at)
        VALUES
          (:challenge_id,:ceremony,:actor_id,:proposal_id,:proposal_digest,
           :management_action,:target_credential_hash,:management_authorization_id,
           :challenge,:challenge_hash,:rp_id,:origin,:bootstrap_token_hash,
           :policy_version,:created_at,:expires_at)
    """), {
        "challenge_id": challenge_id, "ceremony": ceremony, "actor_id": actor_id,
        "proposal_id": proposal_id, "proposal_digest": proposal_digest,
        "management_action": management_action,
        "target_credential_hash": target_credential_hash,
        "management_authorization_id": management_authorization_id,
        "challenge": challenge, "challenge_hash": hashlib.sha256(challenge).hexdigest(),
        "rp_id": config.rp_id, "origin": config.origin,
        "bootstrap_token_hash": bootstrap_token_hash,
        "policy_version": WEBAUTHN_POLICY_VERSION, "created_at": created_at,
        "expires_at": created_at + CHALLENGE_SECONDS,
    })


def _active_credentials(connection, actor_id: str):
    return connection.execute(text("""
        SELECT credential_id,credential_id_hash,public_key,sign_count
        FROM warden_webauthn_credentials
        WHERE human_actor_id=:actor_id AND status='active'
        ORDER BY id ASC
    """), {"actor_id": actor_id}).mappings().all()


def _load_management_authorization(
    connection, *, authorization_id: str, actor_id: str, action: str, now: int,
):
    row = connection.execute(text("""
        SELECT a.* FROM warden_webauthn_management_authorizations a
        WHERE a.authorization_id=:authorization_id
          AND a.human_actor_id=:actor_id AND a.action=:action
        FOR UPDATE
    """), {
        "authorization_id": authorization_id,
        "actor_id": actor_id,
        "action": action,
    }).mappings().first()
    consumed = None
    if row:
        consumed = connection.execute(text("""
            SELECT 1 FROM warden_webauthn_management_consumptions
            WHERE authorization_id=:authorization_id LIMIT 1
        """), {"authorization_id": authorization_id}).scalar()
    if not row or consumed or int(row["expires_at"]) <= now:
        raise WardenContractError(
            "passkey management authorization is invalid, expired, or already used"
        )
    return row


def begin_passkey_registration(
    connection, *, actor_id: str, user_name: str,
    bootstrap_code: str | None = None,
    management_authorization_id: str | None = None,
    now: int | None = None,
):
    config = _require_available()
    actor_id = _validated_actor_id(actor_id)
    created_at = int(now or time.time())
    challenge = secrets.token_bytes(32)
    challenge_id = _new_challenge_id()
    existing = _active_credentials(connection, actor_id)
    expected_bootstrap_hash = None
    bound_management_authorization = None
    if existing:
        bound_management_authorization = _load_management_authorization(
            connection, authorization_id=str(management_authorization_id or ""),
            actor_id=actor_id, action="passkey.add", now=created_at,
        )
    else:
        expected_bootstrap_hash = os.environ.get(
            "WARDEN_WEBAUTHN_BOOTSTRAP_CODE_HASH", ""
        ).strip().lower()
        supplied_bootstrap_hash = hashlib.sha256(
            str(bootstrap_code or "").encode("utf-8")
        ).hexdigest()
        if (
            len(expected_bootstrap_hash) != 64
            or not secrets.compare_digest(
                supplied_bootstrap_hash, expected_bootstrap_hash
            )
        ):
            raise WardenContractError(
                "valid one-time passkey bootstrap code is required"
            )
        consumed_bootstrap = connection.execute(text("""
            SELECT 1 FROM warden_webauthn_bootstrap_consumptions
            WHERE bootstrap_token_hash=:token_hash LIMIT 1
        """), {"token_hash": expected_bootstrap_hash}).scalar()
        if consumed_bootstrap:
            raise WardenContractError("passkey bootstrap code has already been used")
    options = generate_registration_options(
        rp_id=config.rp_id,
        rp_name=config.rp_name,
        user_name=str(user_name),
        user_display_name=str(user_name),
        user_id=hashlib.sha256(actor_id.encode("utf-8")).digest(),
        challenge=challenge,
        exclude_credentials=[PublicKeyCredentialDescriptor(id=bytes(row["credential_id"])) for row in existing],
        authenticator_selection=AuthenticatorSelectionCriteria(
            resident_key=ResidentKeyRequirement.PREFERRED,
            user_verification=UserVerificationRequirement.REQUIRED,
        ),
    )
    _store_challenge(
        connection, challenge_id=challenge_id, ceremony="registration",
        challenge=challenge, actor_id=actor_id, proposal_id=None,
        proposal_digest=None, config=config, created_at=created_at,
        bootstrap_token_hash=expected_bootstrap_hash,
        management_action=(
            str(bound_management_authorization["action"])
            if bound_management_authorization else None
        ),
        management_authorization_id=(
            str(bound_management_authorization["authorization_id"])
            if bound_management_authorization else None
        ),
    )
    return {"challenge_id": challenge_id, "public_key": json.loads(options_to_json(options))}


def _load_challenge(connection, *, challenge_id: str, ceremony: str, actor_id: str, now: int):
    row = connection.execute(text("""
        SELECT c.* FROM warden_webauthn_challenges c
        WHERE c.challenge_id=:challenge_id AND c.ceremony=:ceremony
          AND c.human_actor_id=:actor_id
        FOR UPDATE
    """), {"challenge_id": challenge_id, "ceremony": ceremony, "actor_id": actor_id}).mappings().first()
    consumed = None
    if row:
        consumed = connection.execute(text("""
            SELECT 1 FROM warden_webauthn_challenge_consumptions
            WHERE challenge_id=:challenge_id LIMIT 1
        """), {"challenge_id": challenge_id}).scalar()
    if not row or consumed or int(row["expires_at"]) <= now:
        raise WardenContractError("WebAuthn challenge is invalid, expired, or already used")
    if row["policy_version"] != WEBAUTHN_POLICY_VERSION:
        raise WardenContractError("WebAuthn challenge policy has changed")
    return row


def begin_passkey_management(
    connection, *, actor_id: str, action: str,
    target_credential_hash: str | None = None, now: int | None = None,
):
    config = _require_available()
    actor_id = _validated_actor_id(actor_id)
    action = str(action or "")
    if action not in PASSKEY_MANAGEMENT_ACTIONS:
        raise WardenContractError("passkey management action is not allowed")
    created_at = int(now or time.time())
    credentials = _active_credentials(connection, actor_id)
    if not credentials:
        raise WardenContractError("owner has no active passkey")
    target_hash = str(target_credential_hash or "") or None
    if action == "passkey.add" and target_hash:
        raise WardenContractError("adding a passkey cannot target a credential")
    if action == "passkey.revoke":
        hashes = {str(row["credential_id_hash"]) for row in credentials}
        if target_hash not in hashes:
            raise WardenContractError("revocation target is not an active owner passkey")
        if len(credentials) <= 1:
            raise WardenContractError("the last active owner passkey cannot be revoked")
    challenge = secrets.token_bytes(32)
    challenge_id = _new_challenge_id()
    options = generate_authentication_options(
        rp_id=config.rp_id,
        challenge=challenge,
        allow_credentials=[
            PublicKeyCredentialDescriptor(id=bytes(row["credential_id"]))
            for row in credentials
        ],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    _store_challenge(
        connection, challenge_id=challenge_id, ceremony="management",
        challenge=challenge, actor_id=actor_id, proposal_id=None,
        proposal_digest=None, config=config, created_at=created_at,
        management_action=action, target_credential_hash=target_hash,
    )
    return {
        "challenge_id": challenge_id,
        "action": action,
        "target_credential_hash": target_hash,
        "public_key": json.loads(options_to_json(options)),
    }


def finish_passkey_management(
    connection, *, actor_id: str, challenge_id: str, credential: dict,
    now: int | None = None,
):
    config = _require_available()
    actor_id = _validated_actor_id(actor_id)
    verified_at = int(now or time.time())
    challenge = _load_challenge(
        connection, challenge_id=challenge_id, ceremony="management",
        actor_id=actor_id, now=verified_at,
    )
    action = str(challenge["management_action"] or "")
    if action not in PASSKEY_MANAGEMENT_ACTIONS:
        raise WardenContractError("passkey management challenge is invalid")
    if (
        challenge["relying_party_id"] != config.rp_id
        or challenge["expected_origin"] != config.origin
    ):
        raise WardenContractError("WebAuthn challenge configuration does not match")
    try:
        credential_bytes = base64url_to_bytes(str(credential.get("id") or ""))
    except Exception as error:
        raise WardenContractError("WebAuthn credential ID is invalid") from error
    verifying_hash = hashlib.sha256(credential_bytes).hexdigest()
    stored = connection.execute(text("""
        SELECT * FROM warden_webauthn_credentials
        WHERE credential_id_hash=:credential_hash
          AND human_actor_id=:actor_id AND status='active' FOR UPDATE
    """), {
        "credential_hash": verifying_hash, "actor_id": actor_id,
    }).mappings().first()
    if not stored:
        raise WardenContractError("management credential is not an active owner passkey")
    try:
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=bytes(challenge["challenge_bytes"]),
            expected_rp_id=config.rp_id,
            expected_origin=config.origin,
            credential_public_key=bytes(stored["public_key"]),
            credential_current_sign_count=int(stored["sign_count"]),
            require_user_verification=True,
        )
    except (InvalidAuthenticationResponse, ValueError, TypeError) as error:
        raise WardenContractError("WebAuthn management verification failed") from error
    if verified.credential_id != bytes(stored["credential_id"]) or not verified.user_verified:
        raise WardenContractError("WebAuthn management credential did not match")
    updated = connection.execute(text("""
        UPDATE warden_webauthn_credentials
        SET sign_count=:sign_count,last_used_at=:used_at
        WHERE credential_id_hash=:credential_hash AND status='active'
          AND sign_count=:previous_count
    """), {
        "sign_count": verified.new_sign_count, "used_at": verified_at,
        "credential_hash": verifying_hash,
        "previous_count": int(stored["sign_count"]),
    })
    if updated.rowcount != 1:
        raise WardenContractError("management credential changed during verification")
    authorization_id = "passkey-authorization:" + secrets.token_urlsafe(18)
    target_hash = challenge["target_credential_hash"]
    connection.execute(text("""
        INSERT INTO warden_webauthn_management_authorizations
          (authorization_id,human_actor_id,action,target_credential_hash,
           verifying_credential_hash,challenge_id,created_at,expires_at)
        VALUES (:authorization_id,:actor_id,:action,:target_hash,
                :verifying_hash,:challenge_id,:created_at,:expires_at)
    """), {
        "authorization_id": authorization_id, "actor_id": actor_id,
        "action": action, "target_hash": target_hash,
        "verifying_hash": verifying_hash, "challenge_id": challenge_id,
        "created_at": verified_at,
        "expires_at": verified_at + MANAGEMENT_AUTHORIZATION_SECONDS,
    })
    connection.execute(text("""
        INSERT INTO warden_webauthn_credential_uses
          (credential_id_hash,challenge_id,proposal_id,purpose,sign_count,used_at)
        VALUES (:credential_hash,:challenge_id,NULL,'credential-management',
                :sign_count,:used_at)
    """), {
        "credential_hash": verifying_hash, "challenge_id": challenge_id,
        "sign_count": verified.new_sign_count, "used_at": verified_at,
    })
    connection.execute(text("""
        INSERT INTO warden_webauthn_challenge_consumptions
          (challenge_id,result_id,consumed_at)
        VALUES (:challenge_id,:result_id,:consumed_at)
    """), {
        "challenge_id": challenge_id, "result_id": authorization_id,
        "consumed_at": verified_at,
    })
    if action == "passkey.revoke":
        active_rows = connection.execute(text("""
            SELECT credential_id_hash FROM warden_webauthn_credentials
            WHERE human_actor_id=:actor_id AND status='active' FOR UPDATE
        """), {"actor_id": actor_id}).all()
        if len(active_rows) <= 1:
            raise WardenContractError("the last active owner passkey cannot be revoked")
        revoked = connection.execute(text("""
            UPDATE warden_webauthn_credentials SET status='revoked'
            WHERE credential_id_hash=:target_hash
              AND human_actor_id=:actor_id AND status='active'
        """), {"target_hash": target_hash, "actor_id": actor_id})
        if revoked.rowcount != 1:
            raise WardenContractError("revocation target changed during verification")
        connection.execute(text("""
            INSERT INTO warden_webauthn_management_consumptions
              (authorization_id,result_id,consumed_at)
            VALUES (:authorization_id,:result_id,:consumed_at)
        """), {
            "authorization_id": authorization_id,
            "result_id": "revoked:" + str(target_hash),
            "consumed_at": verified_at,
        })
        connection.execute(text("""
            INSERT INTO warden_webauthn_credential_state_events
              (credential_id_hash,state,human_actor_id,authorization_id,
               reason_code,created_at)
            VALUES (:target_hash,'revoked',:actor_id,:authorization_id,
                    'existing-passkey-authorized-revocation',:created_at)
        """), {
            "target_hash": target_hash, "actor_id": actor_id,
            "authorization_id": authorization_id, "created_at": verified_at,
        })
        return {
            "action": action, "status": "revoked",
            "credential_id_hash": target_hash,
        }
    return {
        "action": action, "status": "authorized",
        "authorization_id": authorization_id,
        "expires_at": verified_at + MANAGEMENT_AUTHORIZATION_SECONDS,
    }


def finish_passkey_registration(
    connection, *, actor_id: str, challenge_id: str, credential: dict,
    label: str, now: int | None = None,
):
    config = _require_available()
    actor_id = _validated_actor_id(actor_id)
    verified_at = int(now or time.time())
    row = _load_challenge(
        connection, challenge_id=challenge_id, ceremony="registration",
        actor_id=actor_id, now=verified_at,
    )
    if row["relying_party_id"] != config.rp_id or row["expected_origin"] != config.origin:
        raise WardenContractError("WebAuthn challenge configuration does not match")
    try:
        verified = verify_registration_response(
            credential=credential,
            expected_challenge=bytes(row["challenge_bytes"]),
            expected_rp_id=config.rp_id,
            expected_origin=config.origin,
            require_user_presence=True,
            require_user_verification=True,
        )
    except (InvalidRegistrationResponse, ValueError, TypeError) as error:
        raise WardenContractError("WebAuthn registration verification failed") from error
    credential_hash = hashlib.sha256(verified.credential_id).hexdigest()
    bootstrap_token_hash = row["bootstrap_token_hash"]
    management_authorization_id = row["management_authorization_id"]
    if bootstrap_token_hash:
        consumed_bootstrap = connection.execute(text("""
            SELECT 1 FROM warden_webauthn_bootstrap_consumptions
            WHERE bootstrap_token_hash=:token_hash LIMIT 1
        """), {"token_hash": bootstrap_token_hash}).scalar()
        if consumed_bootstrap:
            raise WardenContractError("passkey bootstrap code has already been used")
    elif management_authorization_id and row["management_action"] == "passkey.add":
        _load_management_authorization(
            connection, authorization_id=str(management_authorization_id),
            actor_id=actor_id, action="passkey.add", now=verified_at,
        )
    else:
        raise WardenContractError("passkey registration lacks verified authorization")
    safe_label = " ".join(str(label or "Passkey").split())[:80]
    connection.execute(text("""
        INSERT INTO warden_webauthn_credentials
          (credential_id_hash,credential_id,human_actor_id,public_key,sign_count,
           device_type,backed_up,aaguid,label,status,created_at,last_used_at)
        VALUES
          (:credential_hash,:credential_id,:actor_id,:public_key,:sign_count,
           :device_type,:backed_up,:aaguid,:label,'active',:created_at,NULL)
    """), {
        "credential_hash": credential_hash, "credential_id": verified.credential_id,
        "actor_id": actor_id, "public_key": verified.credential_public_key,
        "sign_count": verified.sign_count,
        "device_type": verified.credential_device_type.value,
        "backed_up": bool(verified.credential_backed_up), "aaguid": verified.aaguid,
        "label": safe_label, "created_at": verified_at,
    })
    connection.execute(text("""
        INSERT INTO warden_webauthn_challenge_consumptions
          (challenge_id,result_id,consumed_at)
        VALUES (:challenge_id,:result_id,:consumed_at)
    """), {"challenge_id": challenge_id, "result_id": credential_hash, "consumed_at": verified_at})
    if bootstrap_token_hash:
        connection.execute(text("""
            INSERT INTO warden_webauthn_bootstrap_consumptions
              (bootstrap_token_hash,challenge_id,credential_id_hash,consumed_at)
            VALUES (:token_hash,:challenge_id,:credential_hash,:consumed_at)
        """), {
            "token_hash": bootstrap_token_hash, "challenge_id": challenge_id,
            "credential_hash": credential_hash, "consumed_at": verified_at,
        })
        reason_code = "one-time-bootstrap"
    else:
        connection.execute(text("""
            INSERT INTO warden_webauthn_management_consumptions
              (authorization_id,result_id,consumed_at)
            VALUES (:authorization_id,:result_id,:consumed_at)
        """), {
            "authorization_id": management_authorization_id,
            "result_id": credential_hash,
            "consumed_at": verified_at,
        })
        reason_code = "existing-passkey-authorized-addition"
    connection.execute(text("""
        INSERT INTO warden_webauthn_credential_state_events
          (credential_id_hash,state,human_actor_id,authorization_id,
           reason_code,created_at)
        VALUES (:credential_hash,'active',:actor_id,:authorization_id,
                :reason_code,:created_at)
    """), {
        "credential_hash": credential_hash,
        "actor_id": actor_id,
        "authorization_id": management_authorization_id,
        "reason_code": reason_code,
        "created_at": verified_at,
    })
    return {"credential_id_hash": credential_hash, "label": safe_label}


def _load_proposal(connection, proposal_id: str) -> Proposal:
    row = connection.execute(text("""
        SELECT p.* FROM warden_proposals p
        JOIN warden_proposal_state_events s ON s.id=(
          SELECT s2.id FROM warden_proposal_state_events s2
          WHERE s2.proposal_id=p.proposal_id ORDER BY s2.id DESC LIMIT 1
        )
        WHERE p.proposal_id=:proposal_id AND s.state='pending_review'
        FOR UPDATE
    """), {"proposal_id": proposal_id}).mappings().first()
    if not row:
        raise WardenContractError("proposal is not available for approval")
    proposal = Proposal(
        proposal_id=row["proposal_id"], agent_id=row["agent_id"],
        agent_version=row["agent_version"], action=row["action"],
        target_type=row["target_type"], target_id=row["target_id"],
        parameters_json=row["parameters_json"], preconditions_json=row["preconditions_json"],
        reason=row["reason"], rollback=row["rollback"],
        evidence_ids=tuple(json.loads(row["evidence_ids_json"])),
        created_at=int(row["created_at"]), expires_at=int(row["expires_at"]),
    )
    if proposal.digest != row["proposal_digest"]:
        raise WardenContractError("persisted proposal digest does not match")
    return proposal


def begin_proposal_approval(connection, *, actor_id: str, proposal_id: str, now: int | None = None):
    config = _require_available()
    actor_id = _validated_actor_id(actor_id)
    created_at = int(now or time.time())
    proposal = _load_proposal(connection, proposal_id)
    if proposal.expires_at <= created_at:
        raise WardenContractError("proposal has expired")
    parameters = json.loads(proposal.parameters_json)
    if proposal.action in {"role.grant", "role.revoke"} and parameters.get("subject_id") == actor_id:
        raise WardenContractError("owners cannot approve their own role change")
    credentials = _active_credentials(connection, actor_id)
    if not credentials:
        raise WardenContractError("owner has no active approval passkey")
    challenge = secrets.token_bytes(32)
    challenge_id = _new_challenge_id()
    options = generate_authentication_options(
        rp_id=config.rp_id, challenge=challenge,
        allow_credentials=[PublicKeyCredentialDescriptor(id=bytes(row["credential_id"])) for row in credentials],
        user_verification=UserVerificationRequirement.REQUIRED,
    )
    _store_challenge(
        connection, challenge_id=challenge_id, ceremony="approval",
        challenge=challenge, actor_id=actor_id, proposal_id=proposal.proposal_id,
        proposal_digest=proposal.digest, config=config, created_at=created_at,
    )
    return {
        "challenge_id": challenge_id,
        "proposal_digest": proposal.digest,
        "public_key": json.loads(options_to_json(options)),
    }


def _persist_signed_receipt(connection, approval, permit, *, signer, signing_key_id, created_at):
    chain_name = "human-approvals"
    connection.execute(text("""
        INSERT IGNORE INTO warden_receipt_chain_heads
          (chain_name,sequence_number,chain_digest,updated_at)
        VALUES (:chain_name,0,NULL,:created_at)
    """), {"chain_name": chain_name, "created_at": created_at})
    head = connection.execute(text("""
        SELECT sequence_number,chain_digest FROM warden_receipt_chain_heads
        WHERE chain_name=:chain_name FOR UPDATE
    """), {"chain_name": chain_name}).mappings().one()
    receipt_id = "approval-receipt:" + secrets.token_urlsafe(18)
    payload = {
        "approval_id": approval.approval_id, "decision": approval.decision.value,
        "human_actor_id": approval.human_actor_id, "proposal_id": approval.proposal_id,
        "proposal_digest": approval.proposal_digest, "permit_id": permit.permit_id,
        "permit_expires_at": permit.expires_at, "authentication_method": approval.authentication_method,
        "credential_id_hash": approval.credential_id, "verifier_receipt_id": approval.verifier_receipt_id,
        "created_at": created_at,
    }
    receipt_digest = chained_receipt_digest(head["chain_digest"], payload)
    signature = base64.urlsafe_b64encode(signer.sign(receipt_digest.encode("ascii"))).decode("ascii")
    receipt_json = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    public_key = signer.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw,
    )
    connection.execute(text("""
        INSERT IGNORE INTO warden_receipt_signing_keys
          (signing_key_id,algorithm,public_key,created_at)
        VALUES (:key_id,'Ed25519',:public_key,:created_at)
    """), {"key_id": signing_key_id, "public_key": public_key, "created_at": created_at})
    registered_public_key = connection.execute(text("""
        SELECT public_key FROM warden_receipt_signing_keys
        WHERE signing_key_id=:key_id
    """), {"key_id": signing_key_id}).scalar()
    if bytes(registered_public_key or b"") != public_key:
        raise WardenContractError("receipt signing key registry does not match")
    connection.execute(text("""
        INSERT INTO warden_receipts
          (receipt_id,receipt_type,subject_id,receipt_json,previous_digest,
           receipt_digest,signing_key_id,server_signature,created_at)
        VALUES
          (:receipt_id,'human-approval',:subject_id,:receipt_json,:previous_digest,
           :receipt_digest,:signing_key_id,:signature,:created_at)
    """), {
        "receipt_id": receipt_id, "subject_id": approval.proposal_id,
        "receipt_json": receipt_json, "previous_digest": head["chain_digest"],
        "receipt_digest": receipt_digest, "signing_key_id": signing_key_id,
        "signature": signature, "created_at": created_at,
    })
    updated = connection.execute(text("""
        UPDATE warden_receipt_chain_heads
        SET sequence_number=:next_sequence,chain_digest=:digest,updated_at=:created_at
        WHERE chain_name=:chain_name AND sequence_number=:current_sequence
    """), {
        "next_sequence": int(head["sequence_number"]) + 1,
        "digest": receipt_digest, "created_at": created_at,
        "chain_name": chain_name, "current_sequence": int(head["sequence_number"]),
    })
    if updated.rowcount != 1:
        raise WardenContractError("approval receipt chain changed during append")
    return receipt_id, receipt_digest, signature


def finish_proposal_approval(
    connection, *, actor_id: str, challenge_id: str, credential: dict,
    written_reason: str, now: int | None = None,
) -> SignedApprovalBundle:
    config = _require_available()
    actor_id = _validated_actor_id(actor_id)
    signer, signing_key_id = _load_receipt_signer()
    approved_at = int(now or time.time())
    challenge = _load_challenge(
        connection, challenge_id=challenge_id, ceremony="approval",
        actor_id=actor_id, now=approved_at,
    )
    proposal = _load_proposal(connection, challenge["proposal_id"])
    if proposal.digest != challenge["proposal_digest"]:
        raise WardenContractError("approval challenge does not match the exact proposal")
    if challenge["relying_party_id"] != config.rp_id or challenge["expected_origin"] != config.origin:
        raise WardenContractError("WebAuthn challenge configuration does not match")
    parameters = json.loads(proposal.parameters_json)
    if proposal.action in {"role.grant", "role.revoke"} and parameters.get("subject_id") == actor_id:
        raise WardenContractError("owners cannot approve their own role change")
    try:
        credential_bytes = base64url_to_bytes(str(credential.get("id") or ""))
    except Exception as error:
        raise WardenContractError("WebAuthn credential ID is invalid") from error
    credential_hash = hashlib.sha256(credential_bytes).hexdigest()
    stored = connection.execute(text("""
        SELECT * FROM warden_webauthn_credentials
        WHERE credential_id_hash=:credential_hash AND human_actor_id=:actor_id
          AND status='active' FOR UPDATE
    """), {"credential_hash": credential_hash, "actor_id": actor_id}).mappings().first()
    if not stored:
        raise WardenContractError("approval credential is not registered to this owner")
    try:
        verified = verify_authentication_response(
            credential=credential,
            expected_challenge=bytes(challenge["challenge_bytes"]),
            expected_rp_id=config.rp_id,
            expected_origin=config.origin,
            credential_public_key=bytes(stored["public_key"]),
            credential_current_sign_count=int(stored["sign_count"]),
            require_user_verification=True,
        )
    except (InvalidAuthenticationResponse, ValueError, TypeError) as error:
        raise WardenContractError("WebAuthn approval verification failed") from error
    if verified.credential_id != bytes(stored["credential_id"]) or not verified.user_verified:
        raise WardenContractError("WebAuthn approval credential did not match")

    approval = ApprovalAttestation(
        approval_id="approval:" + secrets.token_urlsafe(18),
        proposal_id=proposal.proposal_id, proposal_digest=proposal.digest,
        decision=HumanDecision.APPROVE, human_actor_id=actor_id,
        authentication_method="webauthn-passkey", credential_id=credential_hash,
        verifier_receipt_id="webauthn-verification:" + secrets.token_urlsafe(18),
        approved_at=approved_at, expires_at=approved_at + APPROVAL_SECONDS,
    )
    permit = build_execution_permit(
        proposal, approval, permit_id="permit:" + secrets.token_urlsafe(18),
        issued_at=approved_at, expires_at=min(approved_at + PERMIT_SECONDS, proposal.expires_at),
    )
    reason = " ".join(str(written_reason or "").split())
    if not 10 <= len(reason) <= 1_000:
        raise WardenContractError("approval reason must contain 10 to 1000 characters")
    connection.execute(text("""
        INSERT INTO warden_approvals
          (approval_id,proposal_id,proposal_digest,decision,human_actor_id,
           authentication_method,credential_id,verifier_receipt_id,written_reason,
           approved_at,expires_at)
        VALUES
          (:approval_id,:proposal_id,:proposal_digest,'approve',:actor_id,
           :method,:credential_hash,:verifier_receipt_id,:reason,:approved_at,:expires_at)
    """), {
        "approval_id": approval.approval_id, "proposal_id": proposal.proposal_id,
        "proposal_digest": proposal.digest, "actor_id": actor_id,
        "method": approval.authentication_method, "credential_hash": credential_hash,
        "verifier_receipt_id": approval.verifier_receipt_id, "reason": reason,
        "approved_at": approved_at, "expires_at": approval.expires_at,
    })
    connection.execute(text("""
        INSERT INTO warden_execution_permits
          (permit_id,proposal_id,proposal_digest,approval_id,human_actor_id,action,
           target_type,target_id,parameters_json,preconditions_json,issued_at,expires_at)
        VALUES
          (:permit_id,:proposal_id,:proposal_digest,:approval_id,:actor_id,:action,
           :target_type,:target_id,:parameters,:preconditions,:issued_at,:expires_at)
    """), {
        "permit_id": permit.permit_id, "proposal_id": permit.proposal_id,
        "proposal_digest": permit.proposal_digest, "approval_id": permit.approval_id,
        "actor_id": permit.human_actor_id, "action": permit.action,
        "target_type": permit.target_type, "target_id": permit.target_id,
        "parameters": permit.parameters_json, "preconditions": permit.preconditions_json,
        "issued_at": permit.issued_at, "expires_at": permit.expires_at,
    })
    updated_credential = connection.execute(text("""
        UPDATE warden_webauthn_credentials
        SET sign_count=:sign_count,last_used_at=:used_at
        WHERE credential_id_hash=:credential_hash AND sign_count=:previous_count
    """), {
        "sign_count": verified.new_sign_count, "used_at": approved_at,
        "credential_hash": credential_hash, "previous_count": int(stored["sign_count"]),
    })
    if updated_credential.rowcount != 1:
        raise WardenContractError("approval credential changed during verification")
    connection.execute(text("""
        INSERT INTO warden_webauthn_credential_uses
          (credential_id_hash,challenge_id,proposal_id,purpose,sign_count,used_at)
        VALUES (:credential_hash,:challenge_id,:proposal_id,'proposal-approval',
                :sign_count,:used_at)
    """), {
        "credential_hash": credential_hash, "challenge_id": challenge_id,
        "proposal_id": proposal.proposal_id, "sign_count": verified.new_sign_count,
        "used_at": approved_at,
    })
    connection.execute(text("""
        INSERT INTO warden_webauthn_challenge_consumptions
          (challenge_id,result_id,consumed_at)
        VALUES (:challenge_id,:result_id,:consumed_at)
    """), {"challenge_id": challenge_id, "result_id": approval.approval_id, "consumed_at": approved_at})
    connection.execute(text("""
        INSERT INTO warden_proposal_state_events
          (proposal_id,state,actor_id,reason,created_at)
        VALUES (:proposal_id,'approved',:actor_id,'WebAuthn verified approval',:created_at)
    """), {"proposal_id": proposal.proposal_id, "actor_id": actor_id, "created_at": approved_at})
    access_request_ids = [
        value for value in proposal.evidence_ids if value.startswith("access-request:")
    ]
    if len(access_request_ids) == 1:
        request_id = access_request_ids[0]
        request_row = connection.execute(text("""
            SELECT r.request_digest,s.state
            FROM warden_access_requests r
            JOIN warden_access_request_state_events s ON s.id=(
              SELECT s2.id FROM warden_access_request_state_events s2
              WHERE s2.request_id=r.request_id ORDER BY s2.id DESC LIMIT 1
            )
            WHERE r.request_id=:request_id FOR UPDATE
        """), {"request_id": request_id}).mappings().first()
        expected_request_digest = json.loads(proposal.preconditions_json).get("request_digest")
        if (
            not request_row
            or request_row["state"] != "under-review"
            or request_row["request_digest"] != expected_request_digest
        ):
            raise WardenContractError("access request changed before approval")
        connection.execute(text("""
            INSERT INTO warden_access_request_state_events
              (request_id,state,actor_id,reason_code,created_at)
            VALUES (:request_id,'approved',:actor_id,:reason_code,:created_at)
        """), {
            "request_id": request_id, "actor_id": actor_id,
            "reason_code": "webauthn-approval-verified", "created_at": approved_at,
        })
    receipt_id, receipt_digest, signature = _persist_signed_receipt(
        connection, approval, permit, signer=signer,
        signing_key_id=signing_key_id, created_at=approved_at,
    )
    return SignedApprovalBundle(
        approval=approval, permit=permit, receipt_id=receipt_id,
        receipt_digest=receipt_digest, signing_key_id=signing_key_id,
        server_signature=signature,
    )
