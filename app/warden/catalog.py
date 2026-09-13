"""Approved QuestLog Warden agent and workflow catalog.

Registration is code-reviewed configuration. A model cannot create an agent,
add a workflow, widen a scope, or register a connector at runtime.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from .contracts import (
    AgentLimits,
    AgentManifest,
    DataClassification,
    WardenContractError,
)


WORKFLOW_INTENTS = {
    "game-intelligence.boss-matchup": "Analyze one selected boss matchup for the requesting player",
    "game-intelligence.build-review": "Review one selected player build against a stated gameplay goal",
    "game-intelligence.session-review": "Explain one selected gameplay session and its useful lessons",
    "game-intelligence.progression-plan": "Draft progression steps for one selected game objective",
    "lfg-concierge.group-search": "Find groups matching the requesting player's explicit criteria",
    "lfg-concierge.compatibility-review": "Compare one player with selected groups using approved signals",
    "lfg-concierge.join-request-draft": "Draft, but never send, one LFG join request",
    "lfg-concierge.schedule-match": "Compare selected LFG availability with the player's schedule",
    "creator-copilot.operating-rhythm": "Help one creator define a sustainable content rhythm",
    "creator-copilot.week-plan": "Draft one creator week from selected goals and available time",
    "creator-copilot.idea-development": "Develop selected creator notes or evidence into useful ideas",
    "creator-copilot.content-workbench": "Develop selected ideas and media into production materials",
    "creator-copilot.session-repurpose": "Find content opportunities inside one selected creator session",
    "creator-copilot.weekly-review": "Review one creator week against its stated plan and outcomes",
    "traffic-intelligence.daily-summary": "Summarize selected aggregate traffic metrics for a chosen period",
    "traffic-intelligence.funnel-review": "Explain drop-off in one selected product funnel",
    "traffic-intelligence.route-anomaly": "Investigate aggregate anomalies on selected application routes",
    "security-investigator.authentication-attack": "Correlate selected authentication evidence into one case",
    "security-investigator.prompt-injection": "Review selected evidence for an attempted instruction attack",
    "security-investigator.privilege-change": "Review selected identity and privilege-change evidence",
    "security-investigator.security-case": "Analyze one bounded security case and propose next steps",
    "identity-access-governor.access-certification": "Review selected access for a human certification decision",
    "identity-access-governor.joiner-mover-leaver": "Review one selected identity lifecycle change",
    "identity-access-governor.stale-access": "Review selected access for inactivity or expired need",
    "identity-access-governor.separation-of-duties": "Review selected entitlements for an approved conflict rule",
    "reliability.error-regression": "Compare selected errors with a selected deployment or change",
    "reliability.service-degradation": "Analyze selected service health evidence for degradation",
    "reliability.worker-failure": "Analyze selected failed jobs from one approved worker boundary",
    "trust-safety.abuse-report": "Review one selected abuse report under approved policy",
    "trust-safety.ban-evasion": "Review selected account signals for possible ban evasion",
    "trust-safety.lfg-safety": "Review one selected LFG safety report under approved policy",
    "trust-safety.spam-review": "Review selected content for approved spam indicators",
    "integration-health.oauth-health": "Explain health metadata for one selected OAuth connection",
    "integration-health.permission-drift": "Compare selected integration permissions with approved permissions",
    "integration-health.sync-failure": "Analyze selected sync failures for one approved integration",
    "data-quality.contradiction-review": "Review selected records for a specific contradiction",
    "data-quality.duplicate-review": "Compare selected records for possible duplication",
    "data-quality.orphan-review": "Review selected records for missing approved relationships",
    "data-quality.schema-review": "Review selected records against one approved schema",
    "training-evaluation.behavior-drift": "Evaluate sanitized outputs for behavior drift",
    "training-evaluation.red-team-evaluation": "Evaluate one sanitized adversarial test scenario",
    "training-evaluation.scenario-draft": "Draft a sanitized training scenario for human review",
}


@dataclass(frozen=True)
class AgentDefinition:
    manifest: AgentManifest
    workflows: tuple[str, ...]
    deployment_phase: int
    enabled_by_default: bool = False
    invocation_mode: str = "human_request_only"
    background_polling_allowed: bool = False
    event_triggered_runs_allowed: bool = False
    scheduled_runs_allowed: bool = False
    event_type_prefixes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.workflows or len(set(self.workflows)) != len(self.workflows):
            raise WardenContractError("agent workflows must be present and unique")
        if any(not workflow.startswith(self.manifest.agent_id + ".") for workflow in self.workflows):
            raise WardenContractError("workflow IDs must be namespaced to their agent")
        if any(workflow not in WORKFLOW_INTENTS for workflow in self.workflows):
            raise WardenContractError("every workflow requires a reviewed intent")
        if self.deployment_phase < 1:
            raise WardenContractError("deployment_phase must be positive")
        if self.enabled_by_default:
            raise WardenContractError(
                "agents must remain disabled until human deployment approval"
            )
        if self.invocation_mode not in {"human_request_only", "bounded_event_observer"}:
            raise WardenContractError("agent invocation mode is not approved")
        if self.background_polling_allowed:
            raise WardenContractError("agent background polling is prohibited")
        if self.scheduled_runs_allowed:
            raise WardenContractError("scheduled agent runs are prohibited")
        if self.invocation_mode == "human_request_only":
            if self.event_triggered_runs_allowed or self.event_type_prefixes:
                raise WardenContractError("human-request agents cannot observe event streams")
        elif not self.event_triggered_runs_allowed or not self.event_type_prefixes:
            raise WardenContractError("platform observers require bounded event prefixes")
        if len(set(self.event_type_prefixes)) != len(self.event_type_prefixes):
            raise WardenContractError("event_type_prefixes cannot contain duplicates")
        if any(not value.strip() or "*" in value for value in self.event_type_prefixes):
            raise WardenContractError("event_type_prefixes contains an invalid value")

    def canonical_payload(self) -> dict[str, Any]:
        return {
            "deployment_phase": self.deployment_phase,
            "enabled_by_default": self.enabled_by_default,
            "background_polling_allowed": self.background_polling_allowed,
            "event_triggered_runs_allowed": self.event_triggered_runs_allowed,
            "event_type_prefixes": sorted(self.event_type_prefixes),
            "invocation_mode": self.invocation_mode,
            "manifest": self.manifest.canonical_payload(),
            "scheduled_runs_allowed": self.scheduled_runs_allowed,
            "workflows": [
                {"id": workflow, "intent": WORKFLOW_INTENTS[workflow]}
                for workflow in sorted(self.workflows)
            ],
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


def _manifest(
    agent_id,
    purpose,
    *,
    scopes,
    tools,
    proposal_actions=(),
    classification=DataClassification.INTERNAL,
    limits=None,
):
    capabilities = ["analysis.create", "events.read", "evidence.read"]
    if proposal_actions:
        capabilities.extend(("cases.propose", "proposals.create"))
    return AgentManifest(
        agent_id=agent_id,
        version="1.0.0",
        owner="questlog",
        purpose=purpose,
        capabilities=tuple(capabilities),
        data_scopes=tuple(scopes),
        proposal_actions=tuple(proposal_actions),
        maximum_data_classification=classification,
        tools=tuple(tools),
        connectors=(),
        limits=limits or AgentLimits(),
    )


AGENT_CATALOG = {
    "game-intelligence": AgentDefinition(
        manifest=_manifest(
            "game-intelligence",
            "Explain boss matchups, builds, sessions, and progression",
            scopes=(
                "gaming.boss-matchups",
                "gaming.builds",
                "gaming.catalog",
                "gaming.sessions",
            ),
            tools=("boss-matchup-read", "build-read", "session-evidence-read"),
            proposal_actions=("gaming.plan.save", "gaming.loadout.save"),
            classification=DataClassification.CONFIDENTIAL,
        ),
        workflows=(
            "game-intelligence.boss-matchup",
            "game-intelligence.build-review",
            "game-intelligence.session-review",
            "game-intelligence.progression-plan",
        ),
        deployment_phase=3,
    ),
    "lfg-concierge": AgentDefinition(
        manifest=_manifest(
            "lfg-concierge",
            "Find compatible groups and prepare user-approved LFG actions",
            scopes=("lfg.groups", "lfg.preferences", "lfg.schedule", "lfg.trust-signals"),
            tools=("lfg-search", "lfg-compatibility", "calendar-availability-read"),
            proposal_actions=(
                "calendar.block.create",
                "lfg.join.request",
                "lfg.message-draft.save",
                "lfg.search.save",
            ),
            classification=DataClassification.CONFIDENTIAL,
        ),
        workflows=(
            "lfg-concierge.group-search",
            "lfg-concierge.compatibility-review",
            "lfg-concierge.join-request-draft",
            "lfg-concierge.schedule-match",
        ),
        deployment_phase=3,
    ),
    "creator-copilot": AgentDefinition(
        manifest=_manifest(
            "creator-copilot",
            "Help creators plan, develop, and finish content through CreatorOS",
            scopes=(
                "creator.calendar",
                "creator.capture",
                "creator.ideas",
                "creator.media-metadata",
                "creator.projects",
                "creator.rhythm",
            ),
            tools=(
                "creator-calendar-read",
                "creator-idea-read",
                "creator-media-metadata-read",
                "creator-project-read",
            ),
            proposal_actions=(
                "creator.calendar-plan.create",
                "creator.idea.save",
                "creator.project.create",
                "creator.project.update",
                "creator.publication.schedule",
            ),
            classification=DataClassification.CONFIDENTIAL,
        ),
        workflows=(
            "creator-copilot.operating-rhythm",
            "creator-copilot.week-plan",
            "creator-copilot.idea-development",
            "creator-copilot.content-workbench",
            "creator-copilot.session-repurpose",
            "creator-copilot.weekly-review",
        ),
        deployment_phase=3,
    ),
    "traffic-intelligence": AgentDefinition(
        manifest=_manifest(
            "traffic-intelligence",
            "Explain acquisition, funnels, feature use, and product drop-off",
            scopes=("analytics.aggregate", "analytics.funnels", "analytics.routes"),
            tools=("aggregate-metrics-read", "funnel-read"),
        ),
        workflows=(
            "traffic-intelligence.daily-summary",
            "traffic-intelligence.funnel-review",
            "traffic-intelligence.route-anomaly",
        ),
        deployment_phase=2,
        invocation_mode="bounded_event_observer",
        event_triggered_runs_allowed=True,
        event_type_prefixes=("analytics.", "traffic."),
    ),
    "security-investigator": AgentDefinition(
        manifest=_manifest(
            "security-investigator",
            "Correlate security evidence and propose bounded containment",
            scopes=(
                "security.authentication",
                "security.events",
                "security.network-metadata",
                "security.policy-results",
            ),
            tools=("security-event-search", "identity-timeline-read", "case-evidence-read"),
            proposal_actions=(
                "account.security-suspend",
                "agent.quarantine",
                "password-login.cooldown-extend",
                "session.revoke",
                "source.block",
            ),
            classification=DataClassification.RESTRICTED,
            limits=AgentLimits(maximum_runtime_seconds=180, maximum_input_events=1_000),
        ),
        workflows=(
            "security-investigator.authentication-attack",
            "security-investigator.prompt-injection",
            "security-investigator.privilege-change",
            "security-investigator.security-case",
        ),
        deployment_phase=2,
        invocation_mode="bounded_event_observer",
        event_triggered_runs_allowed=True,
        event_type_prefixes=("identity.authentication.", "security."),
    ),
    "identity-access-governor": AgentDefinition(
        manifest=_manifest(
            "identity-access-governor",
            "Review identity lifecycle, entitlements, and excessive access",
            scopes=(
                "identity.accounts",
                "identity.connected-accounts",
                "identity.entitlements",
                "identity.lifecycle",
            ),
            tools=("identity-inventory-read", "entitlement-read", "access-history-read"),
            proposal_actions=(
                "access-review.request",
                "connected-account.disconnect",
                "role.grant",
                "role.revoke",
            ),
            classification=DataClassification.RESTRICTED,
        ),
        workflows=(
            "identity-access-governor.access-certification",
            "identity-access-governor.joiner-mover-leaver",
            "identity-access-governor.stale-access",
            "identity-access-governor.separation-of-duties",
        ),
        deployment_phase=4,
        invocation_mode="bounded_event_observer",
        event_triggered_runs_allowed=True,
        event_type_prefixes=("identity.entitlement.", "identity.lifecycle."),
    ),
    "reliability": AgentDefinition(
        manifest=_manifest(
            "reliability",
            "Correlate errors, latency, failed jobs, and deployment regressions",
            scopes=("operations.deployments", "operations.errors", "operations.health"),
            tools=("error-search", "health-metrics-read", "deployment-history-read"),
            proposal_actions=(
                "deployment.rollback",
                "service.degraded-mode.enable",
                "worker.restart",
            ),
            classification=DataClassification.CONFIDENTIAL,
        ),
        workflows=(
            "reliability.error-regression",
            "reliability.service-degradation",
            "reliability.worker-failure",
        ),
        deployment_phase=2,
        invocation_mode="bounded_event_observer",
        event_triggered_runs_allowed=True,
        event_type_prefixes=("operations.",),
    ),
    "trust-safety": AgentDefinition(
        manifest=_manifest(
            "trust-safety",
            "Review community abuse and prepare evidence-backed moderation proposals",
            scopes=("trust-safety.content", "trust-safety.reports", "trust-safety.signals"),
            tools=("report-read", "moderation-history-read", "policy-read"),
            proposal_actions=(
                "account.moderation-suspend",
                "content.hide",
                "report.dismiss",
            ),
            classification=DataClassification.RESTRICTED,
        ),
        workflows=(
            "trust-safety.abuse-report",
            "trust-safety.ban-evasion",
            "trust-safety.lfg-safety",
            "trust-safety.spam-review",
        ),
        deployment_phase=4,
        invocation_mode="bounded_event_observer",
        event_triggered_runs_allowed=True,
        event_type_prefixes=("trust-safety.",),
    ),
    "integration-health": AgentDefinition(
        manifest=_manifest(
            "integration-health",
            "Detect unhealthy approved integrations without accessing their secrets",
            scopes=("integrations.health", "integrations.permissions", "integrations.sync-metadata"),
            tools=("integration-health-read", "sync-history-read"),
            proposal_actions=(
                "integration.pause",
                "integration.reauthorization-request",
                "integration.sync-retry",
            ),
            classification=DataClassification.CONFIDENTIAL,
        ),
        workflows=(
            "integration-health.oauth-health",
            "integration-health.permission-drift",
            "integration-health.sync-failure",
        ),
        deployment_phase=4,
        invocation_mode="bounded_event_observer",
        event_triggered_runs_allowed=True,
        event_type_prefixes=("integration.",),
    ),
    "data-quality": AgentDefinition(
        manifest=_manifest(
            "data-quality",
            "Find duplicate, stale, contradictory, malformed, or orphaned records",
            scopes=("data-quality.catalog", "data-quality.relationships", "data-quality.schemas"),
            tools=("schema-read", "record-metadata-read", "relationship-read"),
            proposal_actions=("record.archive", "record.merge", "record.repair"),
            classification=DataClassification.CONFIDENTIAL,
        ),
        workflows=(
            "data-quality.contradiction-review",
            "data-quality.duplicate-review",
            "data-quality.orphan-review",
            "data-quality.schema-review",
        ),
        deployment_phase=4,
        invocation_mode="bounded_event_observer",
        event_triggered_runs_allowed=True,
        event_type_prefixes=("data-quality.",),
    ),
    "training-evaluation": AgentDefinition(
        manifest=_manifest(
            "training-evaluation",
            "Evaluate sanitized agent outputs and build human-reviewed training scenarios",
            scopes=("training.evaluations", "training.sanitized-cases"),
            tools=("sanitized-case-read", "evaluation-suite-read"),
        ),
        workflows=(
            "training-evaluation.behavior-drift",
            "training-evaluation.red-team-evaluation",
            "training-evaluation.scenario-draft",
        ),
        deployment_phase=5,
    ),
}


def get_agent_definition(agent_id: str) -> AgentDefinition:
    try:
        return AGENT_CATALOG[agent_id]
    except KeyError as error:
        raise KeyError(f"unregistered Warden agent: {agent_id}") from error


def get_workflow_intent(workflow_id: str) -> str:
    try:
        return WORKFLOW_INTENTS[workflow_id]
    except KeyError as error:
        raise KeyError(f"unregistered Warden workflow: {workflow_id}") from error


def validate_separation_of_duties(catalog=None) -> None:
    """Reject shared authority surfaces between distinct agents."""
    selected_catalog = catalog or AGENT_CATALOG
    for attribute in ("data_scopes", "tools", "proposal_actions"):
        owners = {}
        for agent_id, definition in selected_catalog.items():
            for value in getattr(definition.manifest, attribute):
                previous_owner = owners.get(value)
                if previous_owner is not None and previous_owner != agent_id:
                    raise WardenContractError(
                        f"{attribute} value {value} is owned by both "
                        f"{previous_owner} and {agent_id}"
                    )
                owners[value] = agent_id
    prefix_owners = {}
    for agent_id, definition in selected_catalog.items():
        for prefix in definition.event_type_prefixes:
            previous_owner = prefix_owners.get(prefix)
            if previous_owner is not None and previous_owner != agent_id:
                raise WardenContractError(
                    f"event prefix {prefix} is owned by both {previous_owner} and {agent_id}"
                )
            prefix_owners[prefix] = agent_id


validate_separation_of_duties()
