"""Partition-bound authenticated encryption for Warden queue payloads."""

from __future__ import annotations

import base64
import hashlib
import json
import os
from dataclasses import dataclass
from typing import Any, Mapping

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from .contracts import WardenContractError


@dataclass(frozen=True)
class EncryptedEnvelope:
    ciphertext: bytes
    key_id: str
    plaintext_digest: str


def load_master_key() -> bytes:
    encoded = os.environ.get("WARDEN_ENCRYPTION_MASTER_KEY", "").strip()
    if not encoded:
        raise WardenContractError("WARDEN_ENCRYPTION_MASTER_KEY is not configured")
    try:
        key = base64.urlsafe_b64decode(encoded.encode("ascii"))
    except (ValueError, UnicodeEncodeError) as error:
        raise WardenContractError("WARDEN_ENCRYPTION_MASTER_KEY is invalid") from error
    if len(key) != 32:
        raise WardenContractError("WARDEN_ENCRYPTION_MASTER_KEY must decode to 32 bytes")
    return key


def _partition_key(master_key: bytes, isolation_partition: str) -> bytes:
    if len(master_key) != 32:
        raise WardenContractError("Warden master key must contain 32 bytes")
    if len(isolation_partition) != 64:
        raise WardenContractError("isolation partition is invalid")
    return HKDF(
        algorithm=hashes.SHA256(),
        length=32,
        salt=b"questlog-warden-partition-v1",
        info=isolation_partition.encode("ascii"),
    ).derive(master_key)


def encrypt_payload(
    payload: Mapping[str, Any],
    *,
    isolation_partition: str,
    master_key: bytes,
) -> EncryptedEnvelope:
    plaintext = json.dumps(
        dict(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False,
        allow_nan=False,
    ).encode("utf-8")
    nonce = os.urandom(12)
    key = _partition_key(master_key, isolation_partition)
    ciphertext = nonce + AESGCM(key).encrypt(
        nonce, plaintext, isolation_partition.encode("ascii")
    )
    return EncryptedEnvelope(
        ciphertext=ciphertext,
        key_id=hashlib.sha256(master_key).hexdigest()[:24],
        plaintext_digest=hashlib.sha256(plaintext).hexdigest(),
    )


def decrypt_payload(
    envelope: EncryptedEnvelope,
    *,
    isolation_partition: str,
    master_key: bytes,
) -> dict[str, Any]:
    if len(envelope.ciphertext) < 29:
        raise WardenContractError("encrypted payload is invalid")
    expected_key_id = hashlib.sha256(master_key).hexdigest()[:24]
    if envelope.key_id != expected_key_id:
        raise WardenContractError("encrypted payload uses a different key")
    nonce, ciphertext = envelope.ciphertext[:12], envelope.ciphertext[12:]
    try:
        plaintext = AESGCM(_partition_key(master_key, isolation_partition)).decrypt(
            nonce, ciphertext, isolation_partition.encode("ascii")
        )
    except (InvalidTag, ValueError) as error:
        raise WardenContractError("encrypted payload failed partition authentication") from error
    if hashlib.sha256(plaintext).hexdigest() != envelope.plaintext_digest:
        raise WardenContractError("encrypted payload digest does not match")
    try:
        value = json.loads(plaintext.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise WardenContractError("encrypted payload is not valid JSON") from error
    if not isinstance(value, dict):
        raise WardenContractError("encrypted payload must contain an object")
    return value
