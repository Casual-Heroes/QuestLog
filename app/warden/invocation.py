"""Human-requested invocation boundary for every Warden agent run."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from .catalog import AgentDefinition
from .context import ContextBoundary
from .contracts import WardenContractError
from .lifecycle import AgentState


MAXIMUM_INVOCATION_LIFETIME_SECONDS = 15 * 60


@dataclass(frozen=True)
class HumanInvocation:
    invocation_id: str
    human_actor_id: str
    authentication_context_id: str
    agent_id: str
    agent_version: str
    agent_definition_digest: str
    workflow_id: str
    user_intent: str
    requested_scopes: tuple[str, ...]
    requested_tools: tuple[str, ...]
    resource_references: tuple[str, ...]
    context_boundary_digest: str
    isolation_partition: str
    created_at: int
    expires_at: int

    @classmethod
    def create(
        cls,
        *,
        definition: AgentDefinition,
        invocation_id: str,
        human_actor_id: str,
        authentication_context_id: str,
        workflow_id: str,
        user_intent: str,
        requested_scopes: tuple[str, ...],
        requested_tools: tuple[str, ...],
        resource_references: tuple[str, ...],
        context_boundary: ContextBoundary,
        created_at: int,
        expires_at: int,
    ) -> "HumanInvocation":
        if definition.invocation_mode != "human_request_only":
            raise WardenContractError("agent does not have an approved invocation mode")
        if workflow_id not in definition.workflows:
            raise WardenContractError("workflow is outside the selected agent lane")
        if not set(requested_scopes).issubset(definition.manifest.data_scopes):
            raise WardenContractError("requested data scope is outside the agent lane")
        if not set(requested_tools).issubset(definition.manifest.tools):
            raise WardenContractError("requested tool is outside the agent lane")
        if context_boundary.principal_id != human_actor_id:
            raise WardenContractError("context belongs to a different human")
        if set(requested_scopes) != set(context_boundary.data_scopes):
            raise WardenContractError("invocation scopes do not match the context boundary")
        if set(resource_references) != set(context_boundary.resource_references):
            raise WardenContractError("invocation resources do not match the context boundary")
        return cls(
            invocation_id=invocation_id,
            human_actor_id=human_actor_id,
            authentication_context_id=authentication_context_id,
            agent_id=definition.manifest.agent_id,
            agent_version=definition.manifest.version,
            agent_definition_digest=definition.digest,
            workflow_id=workflow_id,
            user_intent=user_intent,
            requested_scopes=tuple(requested_scopes),
            requested_tools=tuple(requested_tools),
            resource_references=tuple(resource_references),
            context_boundary_digest=context_boundary.digest,
            isolation_partition=context_boundary.isolation_partition,
            created_at=created_at,
            expires_at=expires_at,
        )

    def __post_init__(self) -> None:
        for name in (
            "invocation_id",
            "human_actor_id",
            "authentication_context_id",
            "context_boundary_digest",
            "agent_id",
            "agent_version",
            "workflow_id",
            "user_intent",
            "isolation_partition",
        ):
            if not str(getattr(self, name)).strip():
                raise WardenContractError(f"{name} is required")
        if not self.human_actor_id.startswith("human:"):
            raise WardenContractError("an authenticated human must request every agent run")
        if len(self.user_intent.strip()) < 8:
            raise WardenContractError("user_intent must describe the requested help")
        if not self.resource_references:
            raise WardenContractError("an invocation requires bounded resource references")
        for name, values in (
            ("requested_scopes", self.requested_scopes),
            ("requested_tools", self.requested_tools),
            ("resource_references", self.resource_references),
        ):
            if len(values) != len(set(values)):
                raise WardenContractError(f"{name} cannot contain duplicates")
            if any(not value.strip() or "*" in value for value in values):
                raise WardenContractError(f"{name} contains an invalid value")
        if self.expires_at <= self.created_at:
            raise WardenContractError("invocation expiration must follow creation")
        if self.expires_at - self.created_at > MAXIMUM_INVOCATION_LIFETIME_SECONDS:
            raise WardenContractError("invocation lifetime exceeds the maximum")
        if len(self.agent_definition_digest) != 64:
            raise WardenContractError("agent definition digest is invalid")

    def canonical_payload(self) -> dict[str, Any]:
        return {
            "agent_definition_digest": self.agent_definition_digest,
            "agent_id": self.agent_id,
            "agent_version": self.agent_version,
            "authentication_context_id": self.authentication_context_id,
            "context_boundary_digest": self.context_boundary_digest,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "human_actor_id": self.human_actor_id,
            "invocation_id": self.invocation_id,
            "isolation_partition": self.isolation_partition,
            "requested_scopes": sorted(self.requested_scopes),
            "requested_tools": sorted(self.requested_tools),
            "resource_references": sorted(self.resource_references),
            "user_intent": self.user_intent,
            "workflow_id": self.workflow_id,
        }

    @property
    def digest(self) -> str:
        canonical = json.dumps(
            self.canonical_payload(),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def validate_invocation_start(
    invocation: HumanInvocation,
    definition: AgentDefinition,
    *,
    agent_state: AgentState,
    now: int,
) -> None:
    if agent_state not in {AgentState.SHADOW, AgentState.ENABLED}:
        raise WardenContractError("agent is not available for human invocation")
    if now < invocation.created_at or now > invocation.expires_at:
        raise WardenContractError("human invocation is not active")
    if invocation.agent_id != definition.manifest.agent_id:
        raise WardenContractError("invocation belongs to a different agent")
    if invocation.agent_version != definition.manifest.version:
        raise WardenContractError("invocation belongs to a different agent version")
    if invocation.agent_definition_digest != definition.digest:
        raise WardenContractError("agent definition changed after the human request")
    if invocation.workflow_id not in definition.workflows:
        raise WardenContractError("workflow is outside the selected agent lane")
    if not set(invocation.requested_scopes).issubset(definition.manifest.data_scopes):
        raise WardenContractError("requested data scope is outside the agent lane")
    if not set(invocation.requested_tools).issubset(definition.manifest.tools):
        raise WardenContractError("requested tool is outside the agent lane")


def validate_context_access(
    invocation: HumanInvocation,
    boundary: ContextBoundary,
) -> None:
    if boundary.principal_id != invocation.human_actor_id:
        raise WardenContractError("context belongs to a different human")
    if boundary.digest != invocation.context_boundary_digest:
        raise WardenContractError("context differs from the human-approved boundary")
    if boundary.isolation_partition != invocation.isolation_partition:
        raise WardenContractError("context isolation partition does not match")
    if set(boundary.data_scopes) != set(invocation.requested_scopes):
        raise WardenContractError("context data scopes do not match")
    if set(boundary.resource_references) != set(invocation.resource_references):
        raise WardenContractError("context resources do not match")
