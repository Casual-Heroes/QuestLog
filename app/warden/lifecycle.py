"""Deterministic Warden lifecycle policy.

State changes are appended as events. These validators authorize a transition;
they do not update storage and they never infer human approval.
"""

from __future__ import annotations

from enum import Enum

from .contracts import WardenContractError


class ActorAuthority(str, Enum):
    HUMAN = "human"
    POLICY_ENGINE = "policy_engine"
    SCHEDULER = "scheduler"
    WORKER = "worker"


class AgentState(str, Enum):
    DISABLED = "disabled"
    SHADOW = "shadow"
    ENABLED = "enabled"
    PAUSED = "paused"
    QUARANTINED = "quarantined"
    RETIRED = "retired"


class RunState(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    QUARANTINED = "quarantined"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


class ProposalState(str, Enum):
    PENDING_REVIEW = "pending_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    REVISION_REQUESTED = "revision_requested"
    EXPIRED = "expired"
    CANCELLED = "cancelled"


_HUMAN_AGENT_TRANSITIONS = frozenset({
    (AgentState.DISABLED, AgentState.SHADOW),
    (AgentState.SHADOW, AgentState.DISABLED),
    (AgentState.SHADOW, AgentState.ENABLED),
    (AgentState.ENABLED, AgentState.PAUSED),
    (AgentState.PAUSED, AgentState.ENABLED),
    (AgentState.PAUSED, AgentState.DISABLED),
    (AgentState.QUARANTINED, AgentState.DISABLED),
    (AgentState.DISABLED, AgentState.RETIRED),
})

_WORKER_RUN_TRANSITIONS = frozenset({
    (RunState.QUEUED, RunState.RUNNING),
    (RunState.RUNNING, RunState.COMPLETED),
    (RunState.RUNNING, RunState.FAILED),
})

_HUMAN_PROPOSAL_TRANSITIONS = frozenset({
    (ProposalState.PENDING_REVIEW, ProposalState.APPROVED),
    (ProposalState.PENDING_REVIEW, ProposalState.REJECTED),
    (ProposalState.PENDING_REVIEW, ProposalState.REVISION_REQUESTED),
    (ProposalState.PENDING_REVIEW, ProposalState.CANCELLED),
})


def validate_agent_transition(
    current: AgentState,
    requested: AgentState,
    authority: ActorAuthority,
) -> None:
    transition = (current, requested)
    if authority is ActorAuthority.HUMAN and transition in _HUMAN_AGENT_TRANSITIONS:
        return
    if (
        authority is ActorAuthority.POLICY_ENGINE
        and current in {AgentState.SHADOW, AgentState.ENABLED, AgentState.PAUSED}
        and requested is AgentState.QUARANTINED
    ):
        return
    raise WardenContractError("agent state transition is not authorized")


def validate_run_transition(
    current: RunState,
    requested: RunState,
    authority: ActorAuthority,
) -> None:
    transition = (current, requested)
    if authority is ActorAuthority.WORKER and transition in _WORKER_RUN_TRANSITIONS:
        return
    if (
        authority is ActorAuthority.POLICY_ENGINE
        and current in {RunState.QUEUED, RunState.RUNNING}
        and requested is RunState.QUARANTINED
    ):
        return
    if (
        authority is ActorAuthority.SCHEDULER
        and current in {RunState.QUEUED, RunState.RUNNING}
        and requested is RunState.EXPIRED
    ):
        return
    if (
        authority is ActorAuthority.HUMAN
        and current in {RunState.QUEUED, RunState.RUNNING}
        and requested is RunState.CANCELLED
    ):
        return
    raise WardenContractError("run state transition is not authorized")


def validate_proposal_transition(
    current: ProposalState,
    requested: ProposalState,
    authority: ActorAuthority,
) -> None:
    transition = (current, requested)
    if authority is ActorAuthority.HUMAN and transition in _HUMAN_PROPOSAL_TRANSITIONS:
        return
    if (
        authority is ActorAuthority.SCHEDULER
        and current is ProposalState.PENDING_REVIEW
        and requested is ProposalState.EXPIRED
    ):
        return
    raise WardenContractError("proposal state transition is not authorized")
