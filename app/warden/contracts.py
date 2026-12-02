"""Fail-closed contracts for QuestLog Warden agents.

These objects define the authority boundary. Agents may read approved data and
create analysis artifacts. They cannot approve, execute, or widen authority.
The module contains no model-provider code by design.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from enum import Enum
from typing import Any, Mapping


AGENT_CAPABILITIES = frozenset({
    "analysis.create",
    "cases.propose",
    "cases.read",
    "catalog.read",
    "events.read",
    "evidence.read",
    "metrics.read",
    "proposals.create",
})

APPROVAL_AUTHENTICATORS = frozenset({
    "webauthn-hardware",
    "webauthn-passkey",
})

_IDENTIFIER = re.compile(r"^[a-z][a-z0-9-]{2,63}$")
_VERSION = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")
_DIGEST = re.compile(r"^[a-f0-9]{64}$")
_ACTION = re.compile(r"^[a-z][a-z0-9_.-]{2,127}$")


class WardenContractError(ValueError):
    """Raised when an object attempts to cross a Warden trust boundary."""

    def __init__(self, public_message):
        super().__init__(public_message)
        self.public_message = public_message


class HumanDecision(str, Enum):
    APPROVE = "approve"
    REJECT = "reject"
    REQUEST_REVISION = "request_revision"


class DataClassification(str, Enum):
    PUBLIC = "public"
    INTERNAL = "internal"
    CONFIDENTIAL = "confidential"
    RESTRICTED = "restricted"


@dataclass(frozen=True)
class AgentLimits:
    maximum_runtime_seconds: int = 120
    maximum_tool_calls: int = 30
    maximum_input_events: int = 500
    maximum_output_bytes: int = 65_536
    maximum_model_tokens: int = 32_000

    def __post_init__(self) -> None:
        values = {
            "maximum_runtime_seconds": self.maximum_runtime_seconds,
            "maximum_tool_calls": self.maximum_tool_calls,
            "maximum_input_events": self.maximum_input_events,
            "maximum_output_bytes": self.maximum_output_bytes,
            "maximum_model_tokens": self.maximum_model_tokens,
        }
        for name, value in values.items():
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise WardenContractError(f"{name} must be a positive integer")


@dataclass(frozen=True)
class AgentManifest:
    agent_id: str
    version: str
    owner: str
    purpose: str
    capabilities: tuple[str, ...]
    data_scopes: tuple[str, ...]
    proposal_actions: tuple[str, ...] = ()
    maximum_data_classification: DataClassification = DataClassification.INTERNAL
    tools: tuple[str, ...] = ()
    connectors: tuple[str, ...] = ()
    limits: AgentLimits = AgentLimits()
    production_write_access: bool = False
    agent_to_agent_access: bool = False
    network_default_deny: bool = True
    human_approval_required: bool = True

    def __post_init__(self) -> None:
        if not _IDENTIFIER.fullmatch(self.agent_id):
            raise WardenContractError("agent_id must be a lowercase stable identifier")
        if not _VERSION.fullmatch(self.version):
            raise WardenContractError("version must use MAJOR.MINOR.PATCH")
        if not self.owner.strip() or not self.purpose.strip():
            raise WardenContractError("owner and purpose are required")
        if not isinstance(self.maximum_data_classification, DataClassification):
            raise WardenContractError("maximum_data_classification is invalid")
        if not isinstance(self.limits, AgentLimits):
            raise WardenContractError("limits must be an AgentLimits instance")
        if self.production_write_access:
            raise WardenContractError("agents cannot receive production write access")
        if self.agent_to_agent_access:
            raise WardenContractError("direct agent-to-agent access is prohibited")
        if not self.network_default_deny:
            raise WardenContractError("agent network policy must default to deny")
        if not self.human_approval_required:
            raise WardenContractError("human approval cannot be disabled")
        if not self.capabilities:
            raise WardenContractError("at least one capability is required")
        unknown = set(self.capabilities) - AGENT_CAPABILITIES
        if unknown:
            raise WardenContractError(
                "unapproved agent capabilities: " + ", ".join(sorted(unknown))
            )
        may_propose = "proposals.create" in self.capabilities
        if may_propose and not self.proposal_actions:
            raise WardenContractError("proposal authors require an action allowlist")
        if not may_propose and self.proposal_actions:
            raise WardenContractError(
                "proposal actions require the proposals.create capability"
            )
        if any(not _ACTION.fullmatch(action) for action in self.proposal_actions):
            raise WardenContractError("proposal_actions contains an invalid action")
        for collection_name, values in (
            ("capabilities", self.capabilities),
            ("data_scopes", self.data_scopes),
            ("proposal_actions", self.proposal_actions),
            ("tools", self.tools),
            ("connectors", self.connectors),
        ):
            if any(not isinstance(value, str) or not value.strip() for value in values):
                raise WardenContractError(f"{collection_name} contains an invalid value")
            if any("*" in value for value in values):
                raise WardenContractError(f"{collection_name} cannot contain wildcards")
            if len(set(values)) != len(values):
                raise WardenContractError(f"{collection_name} cannot contain duplicates")

    @property
    def identity(self) -> str:
        return f"{self.agent_id}@{self.version}"

    def canonical_payload(self) -> dict[str, Any]:
        """Return every reviewed authority boundary in a stable representation."""
        return {
            "agent_id": self.agent_id,
            "agent_to_agent_access": self.agent_to_agent_access,
            "capabilities": sorted(self.capabilities),
            "connectors": sorted(self.connectors),
            "data_scopes": sorted(self.data_scopes),
            "human_approval_required": self.human_approval_required,
            "limits": {
                "maximum_input_events": self.limits.maximum_input_events,
                "maximum_model_tokens": self.limits.maximum_model_tokens,
                "maximum_output_bytes": self.limits.maximum_output_bytes,
                "maximum_runtime_seconds": self.limits.maximum_runtime_seconds,
                "maximum_tool_calls": self.limits.maximum_tool_calls,
            },
            "maximum_data_classification": self.maximum_data_classification.value,
            "network_default_deny": self.network_default_deny,
            "owner": self.owner,
            "production_write_access": self.production_write_access,
            "proposal_actions": sorted(self.proposal_actions),
            "purpose": self.purpose,
            "tools": sorted(self.tools),
            "version": self.version,
        }

    @property
    def digest(self) -> str:
        payload = _canonical_json(self.canonical_payload(), "agent manifest")
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _canonical_json(value: Any, field_name: str) -> str:
    try:
        encoded = json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as error:
        raise WardenContractError(f"{field_name} must be valid JSON data") from error
    return encoded


@dataclass(frozen=True)
class Proposal:
    proposal_id: str
    agent_id: str
    agent_version: str
    action: str
    target_type: str
    target_id: str
    parameters_json: str
    preconditions_json: str
    reason: str
    rollback: str
    evidence_ids: tuple[str, ...]
    created_at: int
    expires_at: int

    @classmethod
    def create(
        cls,
        *,
        proposal_id: str,
        manifest: AgentManifest,
        action: str,
        target_type: str,
        target_id: str,
        parameters: Mapping[str, Any],
        preconditions: Mapping[str, Any],
        reason: str,
        rollback: str,
        evidence_ids: tuple[str, ...],
        created_at: int,
        expires_at: int,
    ) -> "Proposal":
        if "proposals.create" not in manifest.capabilities:
            raise WardenContractError("agent is not allowed to create proposals")
        if action not in manifest.proposal_actions:
            raise WardenContractError("action is not allowlisted for this agent")
        return cls(
            proposal_id=proposal_id,
            agent_id=manifest.agent_id,
            agent_version=manifest.version,
            action=action,
            target_type=target_type,
            target_id=str(target_id),
            parameters_json=_canonical_json(dict(parameters), "parameters"),
            preconditions_json=_canonical_json(dict(preconditions), "preconditions"),
            reason=reason,
            rollback=rollback,
            evidence_ids=tuple(evidence_ids),
            created_at=created_at,
            expires_at=expires_at,
        )

    def __post_init__(self) -> None:
        if not self.proposal_id.strip():
            raise WardenContractError("proposal_id is required")
        if not _IDENTIFIER.fullmatch(self.agent_id):
            raise WardenContractError("proposal agent_id is invalid")
        if not _VERSION.fullmatch(self.agent_version):
            raise WardenContractError("proposal agent_version is invalid")
        for name in ("action", "target_type", "target_id", "reason", "rollback"):
            if not str(getattr(self, name)).strip():
                raise WardenContractError(f"{name} is required")
        if not self.evidence_ids:
            raise WardenContractError("a proposal requires at least one evidence record")
        if len(set(self.evidence_ids)) != len(self.evidence_ids):
            raise WardenContractError("evidence_ids cannot contain duplicates")
        if self.expires_at <= self.created_at:
            raise WardenContractError("proposal expiration must follow creation")
        for name in ("parameters_json", "preconditions_json"):
            raw = getattr(self, name)
            try:
                parsed = json.loads(raw)
            except (TypeError, ValueError, json.JSONDecodeError) as error:
                raise WardenContractError(f"{name} is invalid") from error
            if not isinstance(parsed, dict) or _canonical_json(parsed, name) != raw:
                raise WardenContractError(f"{name} must be a canonical JSON object")

    def canonical_payload(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "agent_id": self.agent_id,
            "agent_version": self.agent_version,
            "created_at": self.created_at,
            "evidence_ids": list(self.evidence_ids),
            "expires_at": self.expires_at,
            "parameters": json.loads(self.parameters_json),
            "preconditions": json.loads(self.preconditions_json),
            "proposal_id": self.proposal_id,
            "reason": self.reason,
            "rollback": self.rollback,
            "target_id": self.target_id,
            "target_type": self.target_type,
        }

    @property
    def digest(self) -> str:
        payload = _canonical_json(self.canonical_payload(), "proposal")
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class ApprovalAttestation:
    approval_id: str
    proposal_id: str
    proposal_digest: str
    decision: HumanDecision
    human_actor_id: str
    authentication_method: str
    credential_id: str
    verifier_receipt_id: str
    approved_at: int
    expires_at: int

    def __post_init__(self) -> None:
        for name in (
            "approval_id",
            "proposal_id",
            "human_actor_id",
            "credential_id",
            "verifier_receipt_id",
        ):
            if not str(getattr(self, name)).strip():
                raise WardenContractError(f"{name} is required")
        if not _DIGEST.fullmatch(self.proposal_digest):
            raise WardenContractError("proposal_digest must be a SHA-256 digest")
        if self.authentication_method not in APPROVAL_AUTHENTICATORS:
            raise WardenContractError("state-changing approval requires verified WebAuthn")
        if self.expires_at <= self.approved_at:
            raise WardenContractError("approval expiration must follow approval time")


@dataclass(frozen=True)
class ExecutionPermit:
    permit_id: str
    proposal_id: str
    proposal_digest: str
    approval_id: str
    human_actor_id: str
    action: str
    target_type: str
    target_id: str
    parameters_json: str
    preconditions_json: str
    issued_at: int
    expires_at: int
    single_use: bool = True


def build_execution_permit(
    proposal: Proposal,
    approval: ApprovalAttestation,
    *,
    permit_id: str,
    issued_at: int,
    expires_at: int,
) -> ExecutionPermit:
    """Create a narrowly bound permit after an external WebAuthn verifier succeeds."""
    if approval.decision is not HumanDecision.APPROVE:
        raise WardenContractError("only an explicit human approval can create a permit")
    if approval.proposal_id != proposal.proposal_id:
        raise WardenContractError("approval belongs to a different proposal")
    if approval.proposal_digest != proposal.digest:
        raise WardenContractError("approval does not match the exact proposal")
    if issued_at < approval.approved_at:
        raise WardenContractError("permit cannot predate approval")
    if issued_at > approval.expires_at or issued_at > proposal.expires_at:
        raise WardenContractError("approval or proposal has expired")
    maximum_expiration = min(approval.expires_at, proposal.expires_at)
    if expires_at <= issued_at or expires_at > maximum_expiration:
        raise WardenContractError("permit expiration exceeds its approval boundary")
    if not permit_id.strip():
        raise WardenContractError("permit_id is required")
    return ExecutionPermit(
        permit_id=permit_id,
        proposal_id=proposal.proposal_id,
        proposal_digest=proposal.digest,
        approval_id=approval.approval_id,
        human_actor_id=approval.human_actor_id,
        action=proposal.action,
        target_type=proposal.target_type,
        target_id=proposal.target_id,
        parameters_json=proposal.parameters_json,
        preconditions_json=proposal.preconditions_json,
        issued_at=issued_at,
        expires_at=expires_at,
    )


@dataclass(frozen=True)
class ExecutionAttempt:
    executor_id: str
    action: str
    target_type: str
    target_id: str
    parameters_json: str
    preconditions_json: str
    attempted_at: int

    @classmethod
    def create(
        cls,
        *,
        executor_id: str,
        action: str,
        target_type: str,
        target_id: str,
        parameters: Mapping[str, Any],
        preconditions: Mapping[str, Any],
        attempted_at: int,
    ) -> "ExecutionAttempt":
        return cls(
            executor_id=executor_id,
            action=action,
            target_type=target_type,
            target_id=str(target_id),
            parameters_json=_canonical_json(dict(parameters), "parameters"),
            preconditions_json=_canonical_json(dict(preconditions), "preconditions"),
            attempted_at=attempted_at,
        )


def validate_execution_attempt(
    permit: ExecutionPermit,
    attempt: ExecutionAttempt,
    *,
    permit_already_used: bool,
) -> None:
    """Fail closed unless an executor requests the exact approved operation."""
    if permit_already_used:
        raise WardenContractError("execution permit has already been used")
    if attempt.attempted_at < permit.issued_at or attempt.attempted_at > permit.expires_at:
        raise WardenContractError("execution permit is not active")
    if not attempt.executor_id.startswith("executor:"):
        raise WardenContractError("only a deterministic executor may consume a permit")
    expected = (
        permit.action,
        permit.target_type,
        permit.target_id,
        permit.parameters_json,
        permit.preconditions_json,
    )
    actual = (
        attempt.action,
        attempt.target_type,
        attempt.target_id,
        attempt.parameters_json,
        attempt.preconditions_json,
    )
    if actual != expected:
        raise WardenContractError("execution attempt differs from the approved operation")


def chained_receipt_digest(previous_digest: str | None, receipt: Mapping[str, Any]) -> str:
    """Link immutable receipts without pretending that a hash is a server signature."""
    if previous_digest is not None and not _DIGEST.fullmatch(previous_digest):
        raise WardenContractError("previous receipt digest is invalid")
    envelope = {
        "previous_digest": previous_digest,
        "receipt": dict(receipt),
    }
    canonical = _canonical_json(envelope, "receipt")
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
