"""Persisted agent definitions and fail-closed lifecycle state."""

from __future__ import annotations

import json
import time

from sqlalchemy import text

from .catalog import AGENT_CATALOG, AgentDefinition
from .contracts import WardenContractError
from .lifecycle import ActorAuthority, AgentState, validate_agent_transition


def current_agent_state(connection, definition: AgentDefinition) -> AgentState:
    value = connection.execute(text("""
        SELECT state FROM warden_agent_state_events
        WHERE agent_id=:agent AND agent_version=:version
        ORDER BY id DESC LIMIT 1
    """), {
        "agent": definition.manifest.agent_id,
        "version": definition.manifest.version,
    }).scalar()
    return AgentState(str(value)) if value else AgentState.DISABLED


def register_agent_definition(
    connection, definition: AgentDefinition, *, human_actor_id: str, now: int | None = None
) -> None:
    if not human_actor_id.startswith("human:"):
        raise WardenContractError("agent registration requires a human actor")
    connection.execute(text("""
        INSERT IGNORE INTO warden_agent_versions
          (agent_id,version,manifest_json,manifest_digest,created_by,created_at)
        VALUES (:agent,:version,:manifest,:digest,:human,:created)
    """), {
        "agent": definition.manifest.agent_id,
        "version": definition.manifest.version,
        "manifest": json.dumps(definition.canonical_payload(), sort_keys=True),
        "digest": definition.digest,
        "human": human_actor_id,
        "created": int(now or time.time()),
    })


def transition_agent(
    connection,
    definition: AgentDefinition,
    *,
    target: AgentState,
    human_actor_id: str,
    reason: str,
    approval_id: str | None = None,
    now: int | None = None,
) -> AgentState:
    if not human_actor_id.startswith("human:"):
        raise WardenContractError("agent transition requires a human actor")
    current = current_agent_state(connection, definition)
    validate_agent_transition(current, target, ActorAuthority.HUMAN)
    connection.execute(text("""
        INSERT INTO warden_agent_state_events
          (agent_id,agent_version,state,reason,human_actor_id,approval_id,created_at)
        VALUES (:agent,:version,:state,:reason,:human,:approval,:created)
    """), {
        "agent": definition.manifest.agent_id,
        "version": definition.manifest.version,
        "state": target.value,
        "reason": str(reason or "")[:500],
        "human": human_actor_id,
        "approval": approval_id,
        "created": int(now or time.time()),
    })
    return target


def require_agent_enabled(connection, agent_id: str) -> AgentDefinition:
    definition = AGENT_CATALOG.get(agent_id)
    if definition is None:
        raise WardenContractError("agent definition is not registered")
    if current_agent_state(connection, definition) is not AgentState.ENABLED:
        raise WardenContractError("agent is not enabled")
    return definition
