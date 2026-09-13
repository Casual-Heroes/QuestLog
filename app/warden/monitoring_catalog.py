"""Reviewed event and deterministic rule catalog for platform monitoring.

Definitions in this module are configuration, not active collectors. Rules may
create review candidates only. They can never execute containment or grant
access.
"""

from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any, Iterable, Mapping

from .contracts import DataClassification, WardenContractError
from .observability import (
    ObservationEnvelope,
    ObservabilityLane,
    build_observation,
    event_lane,
)


ACCESS_REVIEW_ENTITLEMENTS = frozenset({
    "administrator",
    "community-manager",
    "contributor",
    "guide-writer",
    "moderator",
})


@dataclass(frozen=True)
class MonitoringEventDefinition:
    event_type: str
    lane: ObservabilityLane
    title: str
    purpose: str
    default_severity: int
    classification: DataClassification
    required_attributes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if event_lane(self.event_type) is not self.lane:
            raise WardenContractError("monitoring event is registered in the wrong lane")
        if not self.title.strip() or not self.purpose.strip():
            raise WardenContractError("monitoring event title and purpose are required")
        if not 0 <= self.default_severity <= 10:
            raise WardenContractError("monitoring event severity is invalid")
        if len(set(self.required_attributes)) != len(self.required_attributes):
            raise WardenContractError("required event attributes cannot repeat")


def _event(event_type, lane, title, purpose, severity, classification, *attributes):
    return MonitoringEventDefinition(
        event_type=event_type,
        lane=lane,
        title=title,
        purpose=purpose,
        default_severity=severity,
        classification=classification,
        required_attributes=tuple(attributes),
    )


MONITORING_EVENTS = {
    item.event_type: item
    for item in (
        _event("traffic.request.completed", ObservabilityLane.TRAFFIC,
               "Request completed", "Measure route volume and response class", 1,
               DataClassification.INTERNAL, "route_name", "status_class",
               "duration_bucket", "sample_percent"),
        _event("traffic.route.server-error", ObservabilityLane.TRAFFIC,
               "Route returned a server error", "Detect route-level error increases", 5,
               DataClassification.INTERNAL, "route_name", "status_code"),
        _event("traffic.rate.spike", ObservabilityLane.TRAFFIC,
               "Traffic rate spike", "Record a rule-detected request rate anomaly", 5,
               DataClassification.INTERNAL, "route_name", "baseline_bucket", "observed_bucket"),
        _event("analytics.funnel.step", ObservabilityLane.TRAFFIC,
               "Funnel step reached", "Measure aggregate product funnel completion", 1,
               DataClassification.INTERNAL, "funnel", "step"),

        _event("identity.authentication.failed", ObservabilityLane.SECURITY,
               "Authentication failed", "Count failed authentication by account pseudonym", 3,
               DataClassification.CONFIDENTIAL, "method", "failure_reason"),
        _event("identity.authentication.succeeded", ObservabilityLane.SECURITY,
               "Authentication succeeded", "Record successful authentication decisions", 2,
               DataClassification.CONFIDENTIAL, "method"),
        _event("identity.authentication.locked", ObservabilityLane.SECURITY,
               "Authentication cooldown applied", "Record deterministic login protection", 6,
               DataClassification.CONFIDENTIAL, "method", "failure_count"),
        _event("security.refresh-token.reuse", ObservabilityLane.SECURITY,
               "Refresh key reuse detected", "Create an immediate credential review case", 9,
               DataClassification.RESTRICTED, "token_family_hmac"),
        _event("security.authorization.denied", ObservabilityLane.SECURITY,
               "Authorization denied", "Detect repeated forbidden resource access", 5,
               DataClassification.CONFIDENTIAL, "resource_type", "reason_code"),
        _event("security.cross-lane.denied", ObservabilityLane.SECURITY,
               "Cross-lane access denied", "Record an isolation boundary enforcement", 8,
               DataClassification.RESTRICTED, "source_lane", "target_lane"),
        _event("security.prompt-injection.detected", ObservabilityLane.SECURITY,
               "Prompt injection detected", "Record rejected direct or indirect instructions", 8,
               DataClassification.RESTRICTED, "detector_rule", "content_digest"),
        _event("security.upload.rejected", ObservabilityLane.SECURITY,
               "Upload rejected", "Record a file security policy rejection", 6,
               DataClassification.CONFIDENTIAL, "file_type", "reason_code"),

        _event("identity.lifecycle.registered", ObservabilityLane.IDENTITY_ACCESS,
               "Account registered", "Measure joiner lifecycle health", 2,
               DataClassification.CONFIDENTIAL, "registration_method"),
        _event("identity.lifecycle.disabled", ObservabilityLane.IDENTITY_ACCESS,
               "Account disabled", "Record an approved lifecycle transition", 6,
               DataClassification.RESTRICTED, "approval_id", "reason_code"),
        _event("identity.entitlement.requested", ObservabilityLane.IDENTITY_ACCESS,
               "Access requested", "Create a human access-review case", 3,
               DataClassification.RESTRICTED, "entitlement", "request_reason_digest"),
        _event("identity.entitlement.granted", ObservabilityLane.IDENTITY_ACCESS,
               "Access granted", "Record a human-approved entitlement grant", 5,
               DataClassification.RESTRICTED, "entitlement", "approval_id"),
        _event("identity.entitlement.revoked", ObservabilityLane.IDENTITY_ACCESS,
               "Access revoked", "Record a human-approved entitlement removal", 5,
               DataClassification.RESTRICTED, "entitlement", "approval_id"),
        _event("identity.lifecycle.connected-account", ObservabilityLane.IDENTITY_ACCESS,
               "Connected account changed", "Track approved account linking lifecycle", 3,
               DataClassification.RESTRICTED, "provider", "change_type"),
        _event("identity.lifecycle.community-joined", ObservabilityLane.IDENTITY_ACCESS,
               "Community membership joined", "Measure membership lifecycle without raw platform IDs", 2,
               DataClassification.CONFIDENTIAL, "community_hmac", "membership_type"),

        _event("operations.http.error", ObservabilityLane.RELIABILITY,
               "Application error", "Detect repeated application failures", 6,
               DataClassification.CONFIDENTIAL, "route_name", "error_fingerprint"),
        _event("operations.http.slow", ObservabilityLane.RELIABILITY,
               "Slow application response", "Detect sustained latency degradation", 4,
               DataClassification.INTERNAL, "route_name", "duration_bucket"),
        _event("operations.queue.backlog", ObservabilityLane.RELIABILITY,
               "Queue backlog", "Detect delayed background work", 5,
               DataClassification.INTERNAL, "queue_name", "depth_bucket"),
        _event("operations.worker.failed", ObservabilityLane.RELIABILITY,
               "Worker job failed", "Detect repeated worker failures", 6,
               DataClassification.CONFIDENTIAL, "worker_name", "error_fingerprint"),
        _event("operations.service.unhealthy", ObservabilityLane.RELIABILITY,
               "Service health check failed", "Create an immediate service review case", 8,
               DataClassification.CONFIDENTIAL, "service_name", "check_name"),
        _event("operations.capacity.threshold", ObservabilityLane.RELIABILITY,
               "Capacity threshold crossed", "Detect disk, memory, or CPU pressure", 7,
               DataClassification.INTERNAL, "resource", "threshold_bucket"),

        _event("integration.oauth.failed", ObservabilityLane.INTEGRATION,
               "OAuth operation failed", "Detect provider authentication failures", 6,
               DataClassification.CONFIDENTIAL, "provider", "operation", "error_code"),
        _event("integration.sync.failed", ObservabilityLane.INTEGRATION,
               "Integration sync failed", "Detect Twitch, YouTube, and calendar sync failures", 5,
               DataClassification.CONFIDENTIAL, "provider", "sync_type", "error_code"),
        _event("integration.webhook.rejected", ObservabilityLane.INTEGRATION,
               "Webhook rejected", "Record signature or schema validation failures", 7,
               DataClassification.CONFIDENTIAL, "provider", "reason_code"),
        _event("integration.permission.changed", ObservabilityLane.INTEGRATION,
               "Provider permission changed", "Detect connector permission drift", 7,
               DataClassification.CONFIDENTIAL, "provider", "permission_digest"),

        _event("agent.request.created", ObservabilityLane.AGENT_BEHAVIOR,
               "Agent request created", "Measure isolated agent demand", 2,
               DataClassification.CONFIDENTIAL, "agent_id", "workflow_id", "policy_version"),
        _event("agent.request.completed", ObservabilityLane.AGENT_BEHAVIOR,
               "Agent request completed", "Measure cost, latency, and grounded completion", 2,
               DataClassification.CONFIDENTIAL, "agent_id", "model_id", "input_token_bucket",
               "output_token_bucket", "cost_bucket", "grounding_status"),
        _event("agent.request.failed", ObservabilityLane.AGENT_BEHAVIOR,
               "Agent request failed", "Detect model and workflow failure patterns", 6,
               DataClassification.CONFIDENTIAL, "agent_id", "failure_code"),
        _event("agent.guardrail.blocked", ObservabilityLane.AGENT_BEHAVIOR,
               "Agent guardrail blocked a request", "Review policy enforcement behavior", 6,
               DataClassification.CONFIDENTIAL, "agent_id", "policy_rule"),
        _event("agent.budget.blocked", ObservabilityLane.AGENT_BEHAVIOR,
               "Agent budget blocked a request", "Prevent unapproved model spending", 5,
               DataClassification.INTERNAL, "agent_id", "budget_scope"),
        _event("model.output.validation-failed", ObservabilityLane.AGENT_BEHAVIOR,
               "Model output failed validation", "Detect unsafe or ungrounded model behavior", 7,
               DataClassification.CONFIDENTIAL, "agent_id", "validation_rule"),

        _event("amp.instance.state-changed", ObservabilityLane.GAME_SERVER,
               "AMP instance state changed", "Track one approved instance lifecycle", 3,
               DataClassification.CONFIDENTIAL, "instance_hmac", "previous_state", "new_state"),
        _event("game-server.process.crashed", ObservabilityLane.GAME_SERVER,
               "Game server process crashed", "Detect crash loops by isolated server", 8,
               DataClassification.CONFIDENTIAL, "instance_hmac", "game_key", "error_fingerprint"),
        _event("game-server.mod.load-failed", ObservabilityLane.GAME_SERVER,
               "Game server mod failed to load", "Detect mod and game version conflicts", 7,
               DataClassification.CONFIDENTIAL, "instance_hmac", "game_key", "mod_hmac"),
        _event("game-server.player.joined", ObservabilityLane.GAME_SERVER,
               "Player joined a game server", "Measure joins without storing player identifiers", 1,
               DataClassification.CONFIDENTIAL, "instance_hmac", "game_key", "player_hmac"),

        _event("approval.review.requested", ObservabilityLane.GOVERNANCE,
               "Human review requested", "Record work waiting for an authority decision", 4,
               DataClassification.RESTRICTED, "proposal_id", "action"),
        _event("approval.review.recorded", ObservabilityLane.GOVERNANCE,
               "Human decision recorded", "Bind a decision to its verified approval receipt", 5,
               DataClassification.RESTRICTED, "proposal_id", "approval_id", "decision"),
        _event("governance.policy.changed", ObservabilityLane.GOVERNANCE,
               "Monitoring policy changed", "Record a reviewed policy version transition", 6,
               DataClassification.RESTRICTED, "previous_digest", "new_digest", "approval_id"),
    )
}


@dataclass(frozen=True)
class DeterministicRule:
    rule_id: str
    title: str
    lane: ObservabilityLane
    event_types: tuple[str, ...]
    threshold: int
    window_seconds: int
    case_type: str
    case_severity: int
    group_by: str = "subject_id"
    creates_review_only: bool = True
    executes_action: bool = False

    def __post_init__(self) -> None:
        if not self.rule_id or not self.title or not self.case_type:
            raise WardenContractError("deterministic rule identity is required")
        if self.threshold <= 0 or self.window_seconds <= 0:
            raise WardenContractError("rule threshold and window must be positive")
        if not 0 <= self.case_severity <= 10:
            raise WardenContractError("rule case severity is invalid")
        if not self.creates_review_only or self.executes_action:
            raise WardenContractError("monitoring rules may create review cases only")
        for event_type in self.event_types:
            definition = MONITORING_EVENTS.get(event_type)
            if not definition or definition.lane is not self.lane:
                raise WardenContractError("rule event type is outside its lane")
        if self.group_by not in {"actor_id", "subject_id", "request_id", "global"}:
            raise WardenContractError("rule group_by field is not approved")


def _rule(rule_id, title, lane, event_types, threshold, window, case_type, severity,
          group_by="subject_id"):
    return DeterministicRule(
        rule_id, title, lane, tuple(event_types), threshold, window, case_type,
        severity, group_by
    )


DETERMINISTIC_RULES = {
    item.rule_id: item
    for item in (
        _rule("security.failed-login-five", "Five failed logins", ObservabilityLane.SECURITY,
              ("identity.authentication.failed",), 5, 900, "authentication-review", 7),
        _rule("security.refresh-reuse", "Refresh key reuse", ObservabilityLane.SECURITY,
              ("security.refresh-token.reuse",), 1, 3600, "credential-review", 9),
        _rule("security.cross-lane", "Cross-lane access attempt", ObservabilityLane.SECURITY,
              ("security.cross-lane.denied",), 1, 3600, "isolation-review", 9),
        _rule("security.forbidden-repeat", "Repeated forbidden requests", ObservabilityLane.SECURITY,
              ("security.authorization.denied",), 10, 900, "authorization-review", 7),
        _rule("traffic.server-errors", "Route server errors", ObservabilityLane.TRAFFIC,
              ("traffic.route.server-error",), 10, 300, "route-health-review", 7, "global"),
        _rule("identity.access-request", "Access request awaiting review",
              ObservabilityLane.IDENTITY_ACCESS, ("identity.entitlement.requested",), 1,
              86_400, "access-review", 4),
        _rule("reliability.application-errors", "Repeated application errors",
              ObservabilityLane.RELIABILITY, ("operations.http.error",), 5, 300,
              "application-health-review", 7, "global"),
        _rule("reliability.worker-failures", "Repeated worker failures",
              ObservabilityLane.RELIABILITY, ("operations.worker.failed",), 3, 600,
              "worker-health-review", 7, "global"),
        _rule("reliability.service-unhealthy", "Service health failure",
              ObservabilityLane.RELIABILITY, ("operations.service.unhealthy",), 1, 300,
              "service-health-review", 8, "global"),
        _rule("integration.sync-failures", "Repeated integration sync failures",
              ObservabilityLane.INTEGRATION, ("integration.sync.failed",), 3, 3600,
              "integration-health-review", 6, "subject_id"),
        _rule("agent.validation-failure", "Agent output validation failure",
              ObservabilityLane.AGENT_BEHAVIOR, ("model.output.validation-failed",), 1,
              3600, "agent-behavior-review", 8, "request_id"),
        _rule("agent.failure-burst", "Agent failure burst", ObservabilityLane.AGENT_BEHAVIOR,
              ("agent.request.failed",), 5, 600, "agent-health-review", 7, "global"),
        _rule("game-server.crash-loop", "Game server crash loop",
              ObservabilityLane.GAME_SERVER, ("game-server.process.crashed",), 2, 900,
              "game-server-health-review", 9, "subject_id"),
    )
}


@dataclass(frozen=True)
class ReviewCandidate:
    rule_id: str
    lane: ObservabilityLane
    case_type: str
    severity: int
    group_key: str
    event_ids: tuple[str, ...]
    observed_count: int
    window_started_ms: int
    window_ended_ms: int
    requires_human_decision: bool = True


def evaluate_deterministic_rules(
    observations: Iterable[ObservationEnvelope], *, now_ms: int
) -> tuple[ReviewCandidate, ...]:
    """Evaluate reviewed count rules without changing any platform state."""
    events = tuple(observations)
    candidates = []
    for rule in DETERMINISTIC_RULES.values():
        window_start = now_ms - (rule.window_seconds * 1_000)
        grouped = {}
        for observation in events:
            event = observation.event
            if observation.lane is not rule.lane or event.event_type not in rule.event_types:
                continue
            if event.observed_at_ms < window_start or event.observed_at_ms > now_ms:
                continue
            group_key = "global" if rule.group_by == "global" else str(
                getattr(event, rule.group_by) or "unknown"
            )
            grouped.setdefault(group_key, []).append(event)
        for group_key, matching in grouped.items():
            if len(matching) < rule.threshold:
                continue
            ordered = sorted(matching, key=lambda item: (item.observed_at_ms, item.event_id))
            candidates.append(ReviewCandidate(
                rule_id=rule.rule_id,
                lane=rule.lane,
                case_type=rule.case_type,
                severity=rule.case_severity,
                group_key=group_key,
                event_ids=tuple(item.event_id for item in ordered),
                observed_count=len(ordered),
                window_started_ms=window_start,
                window_ended_ms=now_ms,
            ))
    return tuple(sorted(candidates, key=lambda item: (-item.severity, item.rule_id, item.group_key)))


def validate_monitoring_catalog() -> None:
    if len(MONITORING_EVENTS) != len(set(MONITORING_EVENTS)):
        raise WardenContractError("monitoring event types must be unique")
    if len(DETERMINISTIC_RULES) != len(set(DETERMINISTIC_RULES)):
        raise WardenContractError("monitoring rule IDs must be unique")
    for definition in MONITORING_EVENTS.values():
        if event_lane(definition.event_type) is not definition.lane:
            raise WardenContractError("monitoring event lane validation failed")
    for rule in DETERMINISTIC_RULES.values():
        if rule.executes_action or not rule.creates_review_only:
            raise WardenContractError("monitoring rule has unauthorized execution authority")


validate_monitoring_catalog()


def build_catalog_observation(
    *,
    event_type: str,
    privacy_key: bytes,
    attributes: Mapping[str, Any],
    **event_values: Any,
) -> ObservationEnvelope:
    """Build only a code-reviewed monitoring event with its assigned lane."""
    definition = MONITORING_EVENTS.get(event_type)
    if not definition:
        raise WardenContractError("event type is not in the approved monitoring catalog")
    missing = sorted(set(definition.required_attributes) - set(attributes))
    if missing:
        raise WardenContractError("event is missing required attributes: " + ", ".join(missing))
    if event_type.startswith("identity.entitlement."):
        entitlement = str(attributes.get("entitlement") or "").strip().lower()
        if entitlement not in ACCESS_REVIEW_ENTITLEMENTS:
            raise WardenContractError("entitlement is not approved for access review")
    return build_observation(
        lane=definition.lane,
        privacy_key=privacy_key,
        event_type=event_type,
        attributes=attributes,
        severity=definition.default_severity,
        classification=definition.classification,
        **event_values,
    )


def validate_catalog_observation(observation: ObservationEnvelope) -> None:
    definition = MONITORING_EVENTS.get(observation.event.event_type)
    if not definition or definition.lane is not observation.lane:
        raise WardenContractError("observation is outside the approved monitoring catalog")
    if observation.event.severity != definition.default_severity:
        raise WardenContractError("observation severity does not match the approved catalog")
    if observation.event.classification is not definition.classification:
        raise WardenContractError("observation classification does not match the approved catalog")
    attributes = json.loads(observation.event.attributes_json)
    missing = sorted(set(definition.required_attributes) - set(attributes))
    if missing:
        raise WardenContractError("observation is missing required catalog attributes")
    if observation.event.event_type.startswith("identity.entitlement."):
        entitlement = str(attributes.get("entitlement") or "").strip().lower()
        if entitlement not in ACCESS_REVIEW_ENTITLEMENTS:
            raise WardenContractError("observation entitlement is not approved")
