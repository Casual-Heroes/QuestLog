"""Normalized, model-independent Warden event contract."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from typing import Any, Mapping

from .contracts import DataClassification, WardenContractError


_EVENT_NAME = re.compile(r"^[a-z][a-z0-9_.-]{2,127}$")
_ENVIRONMENTS = frozenset({"development", "staging", "production", "test"})
_OUTCOMES = frozenset({"allowed", "blocked", "error", "failure", "success", "unknown"})
_PROHIBITED_SECRET_FIELDS = frozenset({
    "authorization",
    "cookie",
    "oauth_token",
    "password",
    "private_key",
    "refresh_token",
    "secret",
    "session_cookie",
})


def _canonical_object(value: Mapping[str, Any], field_name: str) -> str:
    try:
        return json.dumps(
            dict(value),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as error:
        raise WardenContractError(f"{field_name} must contain valid JSON data") from error


def _contains_prohibited_secret_field(value: Any) -> bool:
    if isinstance(value, dict):
        for key, nested_value in value.items():
            normalized = str(key).strip().lower().replace("-", "_")
            if normalized in _PROHIBITED_SECRET_FIELDS:
                return True
            if _contains_prohibited_secret_field(nested_value):
                return True
    elif isinstance(value, list):
        return any(_contains_prohibited_secret_field(item) for item in value)
    return False


@dataclass(frozen=True)
class WardenEvent:
    event_id: str
    event_type: str
    source: str
    environment: str
    occurred_at_ms: int
    observed_at_ms: int
    severity: int
    outcome: str
    classification: DataClassification
    retention_class: str
    attributes_json: str
    actor_type: str | None = None
    actor_id: str | None = None
    subject_type: str | None = None
    subject_id: str | None = None
    request_id: str | None = None
    session_id_hash: str | None = None
    network_identity: str | None = None
    reason_code: str | None = None
    raw_evidence_reference: str | None = None
    schema_version: str = "1.0"

    @classmethod
    def create(cls, *, attributes: Mapping[str, Any], **values) -> "WardenEvent":
        return cls(attributes_json=_canonical_object(attributes, "attributes"), **values)

    def __post_init__(self) -> None:
        if not self.event_id.strip():
            raise WardenContractError("event_id is required")
        if not _EVENT_NAME.fullmatch(self.event_type):
            raise WardenContractError("event_type is invalid")
        if not _EVENT_NAME.fullmatch(self.source):
            raise WardenContractError("event source is invalid")
        if self.environment not in _ENVIRONMENTS:
            raise WardenContractError("event environment is invalid")
        if self.outcome not in _OUTCOMES:
            raise WardenContractError("event outcome is invalid")
        if not isinstance(self.severity, int) or isinstance(self.severity, bool):
            raise WardenContractError("severity must be an integer")
        if not 0 <= self.severity <= 10:
            raise WardenContractError("severity must be between zero and ten")
        if self.occurred_at_ms <= 0 or self.observed_at_ms <= 0:
            raise WardenContractError("event timestamps must be positive")
        if not self.retention_class.strip():
            raise WardenContractError("retention_class is required")
        try:
            parsed = json.loads(self.attributes_json)
        except (TypeError, ValueError, json.JSONDecodeError) as error:
            raise WardenContractError("attributes_json is invalid") from error
        if not isinstance(parsed, dict):
            raise WardenContractError("attributes_json must be an object")
        if _canonical_object(parsed, "attributes") != self.attributes_json:
            raise WardenContractError("attributes_json must be canonical")
        if _contains_prohibited_secret_field(parsed):
            raise WardenContractError("event attributes contain a prohibited secret field")
        if self.raw_evidence_reference and not self.raw_evidence_reference.startswith("evidence:"):
            raise WardenContractError("raw evidence must use an opaque evidence reference")

    @property
    def digest(self) -> str:
        canonical = json.dumps(
            self.to_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def to_dict(self) -> dict[str, Any]:
        return {
            "actor_id": self.actor_id,
            "actor_type": self.actor_type,
            "attributes": json.loads(self.attributes_json),
            "classification": self.classification.value,
            "environment": self.environment,
            "event_id": self.event_id,
            "event_type": self.event_type,
            "network_identity": self.network_identity,
            "observed_at_ms": self.observed_at_ms,
            "occurred_at_ms": self.occurred_at_ms,
            "outcome": self.outcome,
            "raw_evidence_reference": self.raw_evidence_reference,
            "reason_code": self.reason_code,
            "request_id": self.request_id,
            "retention_class": self.retention_class,
            "schema_version": self.schema_version,
            "session_id_hash": self.session_id_hash,
            "severity": self.severity,
            "source": self.source,
            "subject_id": self.subject_id,
            "subject_type": self.subject_type,
        }
