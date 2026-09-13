"""Private observability contracts for the Warden control plane.

This module prepares safe event capture but does not start collectors, workers,
model calls, or scheduled tasks. Capture remains behind an explicit environment
gate and every event is assigned to exactly one reviewed lane.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterable, Mapping

from sqlalchemy import text

from .contracts import (
    ApprovalAttestation,
    DataClassification,
    WardenContractError,
    chained_receipt_digest,
)
from .events import WardenEvent


OBSERVABILITY_POLICY_VERSION = "observability-policy-v1"
REDACTION_VERSION = "warden-redaction-v1"
MAX_ATTRIBUTE_BYTES = 32_768
MAX_ATTRIBUTE_DEPTH = 5
MAX_COLLECTION_ITEMS = 64
MAX_TEXT_LENGTH = 2_000

_DIGEST = re.compile(r"^[a-f0-9]{64}$")
_TRUSTED_ENTITY_REFERENCE = re.compile(
    r"^(?:human:[0-9]+|system:[a-z0-9.-]+|service:[a-z0-9.-]+|"
    r"agent:[a-z0-9.-]+|[a-z-]+-hmac:[a-f0-9]{64})$"
)
_AUTH_VALUE = re.compile(r"(?i)\b(bearer|basic)\s+[a-z0-9._~+/=-]+")
_NAMED_SECRET = re.compile(
    r"(?i)(access[_-]?token|api[_-]?key|authorization|client[_-]?secret|"
    r"password|private[_-]?key|refresh[_-]?token|secret|session[_-]?cookie|token)"
    r"(\s*[:=]\s*)([^\s,;&}\]\"']+)"
)

_SECRET_FIELD_MARKERS = (
    "access_token",
    "api_key",
    "apikey",
    "authorization",
    "client_secret",
    "cookie",
    "id_token",
    "oauth_token",
    "password",
    "private_key",
    "refresh_token",
    "secret",
    "session_cookie",
    "signature",
)
_PSEUDONYM_FIELD_NAMES = frozenset({
    "device_id",
    "email",
    "email_address",
    "ip",
    "ip_address",
    "network_address",
    "remote_addr",
    "session_id",
})


class ObservabilityLane(str, Enum):
    TRAFFIC = "traffic"
    SECURITY = "security"
    IDENTITY_ACCESS = "identity-access"
    RELIABILITY = "reliability"
    INTEGRATION = "integration"
    AGENT_BEHAVIOR = "agent-behavior"
    GAME_SERVER = "game-server"
    GOVERNANCE = "governance"


@dataclass(frozen=True)
class RetentionPolicy:
    retention_class: str
    days: int
    maximum_classification: DataClassification

    def __post_init__(self) -> None:
        if not self.retention_class.strip() or self.days <= 0:
            raise WardenContractError("retention policy must have a name and positive days")


LANE_EVENT_PREFIXES = {
    ObservabilityLane.TRAFFIC: ("analytics.", "traffic."),
    ObservabilityLane.SECURITY: ("identity.authentication.", "security."),
    ObservabilityLane.IDENTITY_ACCESS: ("identity.entitlement.", "identity.lifecycle."),
    ObservabilityLane.RELIABILITY: ("operations.",),
    ObservabilityLane.INTEGRATION: ("integration.",),
    ObservabilityLane.AGENT_BEHAVIOR: ("agent.", "model."),
    ObservabilityLane.GAME_SERVER: ("amp.", "game-server."),
    ObservabilityLane.GOVERNANCE: ("approval.", "governance."),
}

RETENTION_POLICIES = {
    ObservabilityLane.TRAFFIC: RetentionPolicy(
        "traffic-standard", 90, DataClassification.INTERNAL
    ),
    ObservabilityLane.SECURITY: RetentionPolicy(
        "security-standard", 400, DataClassification.RESTRICTED
    ),
    ObservabilityLane.IDENTITY_ACCESS: RetentionPolicy(
        "identity-standard", 400, DataClassification.RESTRICTED
    ),
    ObservabilityLane.RELIABILITY: RetentionPolicy(
        "operations-standard", 90, DataClassification.CONFIDENTIAL
    ),
    ObservabilityLane.INTEGRATION: RetentionPolicy(
        "integration-standard", 90, DataClassification.CONFIDENTIAL
    ),
    ObservabilityLane.AGENT_BEHAVIOR: RetentionPolicy(
        "agent-standard", 180, DataClassification.CONFIDENTIAL
    ),
    ObservabilityLane.GAME_SERVER: RetentionPolicy(
        "game-server-standard", 30, DataClassification.CONFIDENTIAL
    ),
    ObservabilityLane.GOVERNANCE: RetentionPolicy(
        "governance-seven-year", 2_555, DataClassification.RESTRICTED
    ),
}

_CLASSIFICATION_RANK = {
    DataClassification.PUBLIC: 0,
    DataClassification.INTERNAL: 1,
    DataClassification.CONFIDENTIAL: 2,
    DataClassification.RESTRICTED: 3,
}


def observability_capture_enabled() -> bool:
    """Fail closed unless a human explicitly enables the reviewed capture path."""
    return os.environ.get("WARDEN_OBSERVABILITY_CAPTURE_ENABLED", "false").lower() == "true"


def event_lane(event_type: str) -> ObservabilityLane:
    matches = [
        lane
        for lane, prefixes in LANE_EVENT_PREFIXES.items()
        if any(str(event_type).startswith(prefix) for prefix in prefixes)
    ]
    if len(matches) != 1:
        raise WardenContractError("event type must belong to exactly one observability lane")
    return matches[0]


def pseudonymize(value: str, privacy_key: bytes) -> str:
    if not isinstance(privacy_key, bytes) or len(privacy_key) < 32:
        raise WardenContractError("privacy key must contain at least 32 bytes")
    return hmac.new(privacy_key, str(value).encode("utf-8"), hashlib.sha256).hexdigest()


def _safe_entity_reference(value: str | None, privacy_key: bytes) -> str | None:
    if value is None:
        return None
    normalized = str(value).strip().lower()
    if _TRUSTED_ENTITY_REFERENCE.fullmatch(normalized):
        return normalized
    return f"entity-hmac:{pseudonymize(normalized, privacy_key)}"


def _normalized_field_name(value: Any) -> str:
    return str(value).strip().lower().replace("-", "_")


def _is_secret_field(name: str) -> bool:
    return any(marker in name for marker in _SECRET_FIELD_MARKERS)


def _redact_text(value: str) -> str:
    text = _AUTH_VALUE.sub(lambda match: f"{match.group(1)} [REDACTED]", value)
    text = _NAMED_SECRET.sub(
        lambda match: f"{match.group(1)}{match.group(2)}[REDACTED]", text
    )
    if len(text) > MAX_TEXT_LENGTH:
        raise WardenContractError("observability text exceeds the reviewed size limit")
    return text


def sanitize_attributes(
    attributes: Mapping[str, Any], *, privacy_key: bytes
) -> tuple[dict[str, Any], tuple[str, ...]]:
    """Remove secrets and pseudonymize direct identifiers before persistence."""
    if not isinstance(attributes, Mapping):
        raise WardenContractError("event attributes must be a mapping")
    redacted_fields: list[str] = []

    def clean(value: Any, path: str, depth: int) -> Any:
        if depth > MAX_ATTRIBUTE_DEPTH:
            raise WardenContractError("event attributes exceed the reviewed nesting depth")
        if isinstance(value, Mapping):
            if len(value) > MAX_COLLECTION_ITEMS:
                raise WardenContractError("event attributes contain too many fields")
            result = {}
            for raw_name, nested in value.items():
                name = _normalized_field_name(raw_name)
                if not name:
                    raise WardenContractError("event attribute names cannot be empty")
                field_path = f"{path}.{name}" if path else name
                if _is_secret_field(name):
                    redacted_fields.append(field_path)
                    continue
                if name.endswith(("_hmac", "_digest")) or name == "error_fingerprint":
                    normalized_digest = str(nested or "").strip().lower()
                    if not _DIGEST.fullmatch(normalized_digest):
                        raise WardenContractError(
                            "event digest and HMAC fields must contain a SHA-256 value"
                        )
                    result[name] = normalized_digest
                    continue
                if name in _PSEUDONYM_FIELD_NAMES and nested is not None:
                    result[f"{name}_hmac"] = pseudonymize(str(nested), privacy_key)
                    redacted_fields.append(field_path)
                    continue
                result[name] = clean(nested, field_path, depth + 1)
            return result
        if isinstance(value, (list, tuple)):
            if len(value) > MAX_COLLECTION_ITEMS:
                raise WardenContractError("event attributes contain too many list items")
            return [clean(item, f"{path}[]", depth + 1) for item in value]
        if isinstance(value, str):
            return _redact_text(value)
        if value is None or isinstance(value, (bool, int, float)):
            return value
        raise WardenContractError("event attributes contain an unsupported value")

    sanitized = clean(attributes, "", 0)
    if redacted_fields:
        sanitized["redacted_fields"] = sorted(set(redacted_fields))
    encoded = json.dumps(
        sanitized, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
    )
    if len(encoded.encode("utf-8")) > MAX_ATTRIBUTE_BYTES:
        raise WardenContractError("event attributes exceed the reviewed byte limit")
    return sanitized, tuple(sorted(set(redacted_fields)))


@dataclass(frozen=True)
class ObservationEnvelope:
    lane: ObservabilityLane
    event: WardenEvent
    retained_until_ms: int
    redacted_fields: tuple[str, ...]
    policy_version: str = OBSERVABILITY_POLICY_VERSION
    redaction_version: str = REDACTION_VERSION

    def __post_init__(self) -> None:
        if event_lane(self.event.event_type) is not self.lane:
            raise WardenContractError("event cannot cross its observability lane")
        policy = RETENTION_POLICIES[self.lane]
        if self.event.retention_class != policy.retention_class:
            raise WardenContractError("event retention does not match its lane policy")
        if self.retained_until_ms <= self.event.observed_at_ms:
            raise WardenContractError("event retention must end after observation")

    def chain_digest(self, previous_digest: str | None) -> str:
        if previous_digest is not None and not _DIGEST.fullmatch(previous_digest):
            raise WardenContractError("previous event ledger digest is invalid")
        value = {
            "event_digest": self.event.digest,
            "event_id": self.event.event_id,
            "lane": self.lane.value,
            "policy_version": self.policy_version,
            "previous_digest": previous_digest,
            "redaction_version": self.redaction_version,
            "retained_until_ms": self.retained_until_ms,
        }
        canonical = json.dumps(value, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def build_observation(
    *,
    lane: ObservabilityLane,
    privacy_key: bytes,
    attributes: Mapping[str, Any],
    classification: DataClassification,
    network_identifier: str | None = None,
    session_identifier: str | None = None,
    **event_values: Any,
) -> ObservationEnvelope:
    if event_lane(str(event_values.get("event_type") or "")) is not lane:
        raise WardenContractError("event type is not allowed in the selected lane")
    policy = RETENTION_POLICIES[lane]
    if _CLASSIFICATION_RANK[classification] > _CLASSIFICATION_RANK[policy.maximum_classification]:
        raise WardenContractError("event classification exceeds its lane policy")
    sanitized, redacted_fields = sanitize_attributes(attributes, privacy_key=privacy_key)
    observed_at_ms = int(event_values.get("observed_at_ms") or 0)
    actor_id = _safe_entity_reference(event_values.pop("actor_id", None), privacy_key)
    subject_id = _safe_entity_reference(event_values.pop("subject_id", None), privacy_key)
    event = WardenEvent.create(
        attributes=sanitized,
        classification=classification,
        retention_class=policy.retention_class,
        network_identity=(
            pseudonymize(network_identifier, privacy_key) if network_identifier else None
        ),
        session_id_hash=(
            pseudonymize(session_identifier, privacy_key) if session_identifier else None
        ),
        actor_id=actor_id,
        subject_id=subject_id,
        **event_values,
    )
    retained_until_ms = observed_at_ms + (policy.days * 86_400_000)
    return ObservationEnvelope(
        lane=lane,
        event=event,
        retained_until_ms=retained_until_ms,
        redacted_fields=redacted_fields,
    )


def verify_observation_chain(
    rows: Iterable[tuple[ObservationEnvelope, str | None, str]]
) -> bool:
    expected_previous = None
    for envelope, recorded_previous, recorded_digest in rows:
        if recorded_previous != expected_previous:
            return False
        if envelope.chain_digest(recorded_previous) != recorded_digest:
            return False
        expected_previous = recorded_digest
    return True


@dataclass(frozen=True)
class ApprovalAuditReceipt:
    receipt_id: str
    receipt_json: str
    previous_digest: str | None
    receipt_digest: str
    created_at: int


@dataclass(frozen=True)
class StoredObservation:
    event_id: str
    lane: ObservabilityLane
    sequence_number: int
    previous_digest: str | None
    chain_digest: str


def persist_observation(connection, envelope: ObservationEnvelope) -> StoredObservation:
    """Append one normalized event and ledger entry in the caller's transaction."""
    if not observability_capture_enabled():
        raise WardenContractError("observability capture is disabled")
    from .monitoring_catalog import validate_catalog_observation
    validate_catalog_observation(envelope)

    now_seconds = envelope.event.observed_at_ms // 1_000
    connection.execute(text("""
        INSERT IGNORE INTO warden_observability_lane_heads
        (lane, sequence_number, chain_digest, updated_at)
        VALUES (:lane, 0, NULL, :updated_at)
    """), {"lane": envelope.lane.value, "updated_at": now_seconds})
    head = connection.execute(text("""
        SELECT sequence_number, chain_digest
        FROM warden_observability_lane_heads
        WHERE lane=:lane
        FOR UPDATE
    """), {"lane": envelope.lane.value}).mappings().one()
    previous_sequence = int(head["sequence_number"])
    previous_digest = head["chain_digest"]
    sequence_number = previous_sequence + 1
    chain_digest = envelope.chain_digest(previous_digest)
    event = envelope.event

    connection.execute(text("""
        INSERT INTO warden_events
        (event_id, event_type, source, environment, occurred_at_ms, observed_at_ms,
         severity, outcome, classification, retention_class, actor_type, actor_id,
         subject_type, subject_id, request_id, session_id_hash, network_identity,
         reason_code, attributes_json, raw_evidence_reference, event_digest,
         schema_version, created_at)
        VALUES
        (:event_id, :event_type, :source, :environment, :occurred_at_ms,
         :observed_at_ms, :severity, :outcome, :classification, :retention_class,
         :actor_type, :actor_id, :subject_type, :subject_id, :request_id,
         :session_id_hash, :network_identity, :reason_code, :attributes_json,
         :raw_evidence_reference, :event_digest, :schema_version, :created_at)
    """), {
        "event_id": event.event_id,
        "event_type": event.event_type,
        "source": event.source,
        "environment": event.environment,
        "occurred_at_ms": event.occurred_at_ms,
        "observed_at_ms": event.observed_at_ms,
        "severity": event.severity,
        "outcome": event.outcome,
        "classification": event.classification.value,
        "retention_class": event.retention_class,
        "actor_type": event.actor_type,
        "actor_id": event.actor_id,
        "subject_type": event.subject_type,
        "subject_id": event.subject_id,
        "request_id": event.request_id,
        "session_id_hash": event.session_id_hash,
        "network_identity": event.network_identity,
        "reason_code": event.reason_code,
        "attributes_json": event.attributes_json,
        "raw_evidence_reference": event.raw_evidence_reference,
        "event_digest": event.digest,
        "schema_version": event.schema_version,
        "created_at": now_seconds,
    })
    connection.execute(text("""
        INSERT INTO warden_event_ledger
        (event_id, lane, sequence_number, previous_digest, chain_digest,
         retained_until_ms, redaction_version, policy_version, created_at)
        VALUES
        (:event_id, :lane, :sequence_number, :previous_digest, :chain_digest,
         :retained_until_ms, :redaction_version, :policy_version, :created_at)
    """), {
        "event_id": event.event_id,
        "lane": envelope.lane.value,
        "sequence_number": sequence_number,
        "previous_digest": previous_digest,
        "chain_digest": chain_digest,
        "retained_until_ms": envelope.retained_until_ms,
        "redaction_version": envelope.redaction_version,
        "policy_version": envelope.policy_version,
        "created_at": now_seconds,
    })
    updated = connection.execute(text("""
        UPDATE warden_observability_lane_heads
        SET sequence_number=:sequence_number, chain_digest=:chain_digest,
            updated_at=:updated_at
        WHERE lane=:lane AND sequence_number=:previous_sequence
    """), {
        "sequence_number": sequence_number,
        "chain_digest": chain_digest,
        "updated_at": now_seconds,
        "lane": envelope.lane.value,
        "previous_sequence": previous_sequence,
    })
    if updated.rowcount != 1:
        raise WardenContractError("observability lane head changed during append")
    return StoredObservation(
        event_id=event.event_id,
        lane=envelope.lane,
        sequence_number=sequence_number,
        previous_digest=previous_digest,
        chain_digest=chain_digest,
    )


def build_approval_audit_receipt(
    approval: ApprovalAttestation,
    *,
    receipt_id: str,
    privacy_key: bytes,
    previous_digest: str | None,
) -> ApprovalAuditReceipt:
    if not receipt_id.strip():
        raise WardenContractError("approval receipt_id is required")
    receipt = {
        "approval_id": approval.approval_id,
        "approved_at": approval.approved_at,
        "authentication_method": approval.authentication_method,
        "credential_hmac": pseudonymize(approval.credential_id, privacy_key),
        "decision": approval.decision.value,
        "expires_at": approval.expires_at,
        "human_actor_id": approval.human_actor_id,
        "proposal_digest": approval.proposal_digest,
        "proposal_id": approval.proposal_id,
        "verifier_receipt_id": approval.verifier_receipt_id,
    }
    receipt_json = json.dumps(
        receipt, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )
    return ApprovalAuditReceipt(
        receipt_id=botsafe_identifier(receipt_id),
        receipt_json=receipt_json,
        previous_digest=previous_digest,
        receipt_digest=chained_receipt_digest(previous_digest, receipt),
        created_at=approval.approved_at,
    )


def persist_approval_audit_receipt(
    connection,
    approval: ApprovalAttestation,
    *,
    receipt_id: str,
    privacy_key: bytes,
) -> ApprovalAuditReceipt:
    """Append a non-repudiation receipt without persisting the raw credential ID."""
    if not observability_capture_enabled():
        raise WardenContractError("observability capture is disabled")
    chain_name = "human-approvals"
    connection.execute(text("""
        INSERT IGNORE INTO warden_receipt_chain_heads
        (chain_name, sequence_number, chain_digest, updated_at)
        VALUES (:chain_name, 0, NULL, :updated_at)
    """), {"chain_name": chain_name, "updated_at": approval.approved_at})
    head = connection.execute(text("""
        SELECT sequence_number, chain_digest
        FROM warden_receipt_chain_heads
        WHERE chain_name=:chain_name
        FOR UPDATE
    """), {"chain_name": chain_name}).mappings().one()
    previous_sequence = int(head["sequence_number"])
    receipt = build_approval_audit_receipt(
        approval,
        receipt_id=receipt_id,
        privacy_key=privacy_key,
        previous_digest=head["chain_digest"],
    )
    connection.execute(text("""
        INSERT INTO warden_receipts
        (receipt_id, receipt_type, subject_id, receipt_json, previous_digest,
         receipt_digest, signing_key_id, server_signature, created_at)
        VALUES
        (:receipt_id, 'human-approval', :subject_id, :receipt_json,
         :previous_digest, :receipt_digest, NULL, NULL, :created_at)
    """), {
        "receipt_id": receipt.receipt_id,
        "subject_id": approval.proposal_id,
        "receipt_json": receipt.receipt_json,
        "previous_digest": receipt.previous_digest,
        "receipt_digest": receipt.receipt_digest,
        "created_at": receipt.created_at,
    })
    updated = connection.execute(text("""
        UPDATE warden_receipt_chain_heads
        SET sequence_number=:sequence_number, chain_digest=:chain_digest,
            updated_at=:updated_at
        WHERE chain_name=:chain_name AND sequence_number=:previous_sequence
    """), {
        "sequence_number": previous_sequence + 1,
        "chain_digest": receipt.receipt_digest,
        "updated_at": approval.approved_at,
        "chain_name": chain_name,
        "previous_sequence": previous_sequence,
    })
    if updated.rowcount != 1:
        raise WardenContractError("approval receipt chain changed during append")
    return receipt


def botsafe_identifier(value: str) -> str:
    """Reject control characters before an identifier reaches SQL or logs."""
    normalized = str(value).strip()
    if not normalized or len(normalized) > 80 or not re.fullmatch(r"[A-Za-z0-9_.:-]+", normalized):
        raise WardenContractError("identifier contains unsupported characters")
    return normalized
