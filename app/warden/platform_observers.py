"""Isolated deterministic observers for the first platform monitoring lanes.

Observers read one lane, apply reviewed count rules, and create review cases.
They cannot invoke a model, execute a tool, or change protected platform state.
"""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from dataclasses import dataclass
from typing import Iterable, Mapping

from sqlalchemy import text

from .contracts import WardenContractError
from .monitoring_catalog import DETERMINISTIC_RULES, ReviewCandidate
from .observability import ObservabilityLane


INITIAL_PLATFORM_OBSERVERS = {
    ObservabilityLane.TRAFFIC: "traffic-intelligence-observer:v1",
    ObservabilityLane.SECURITY: "security-investigator-observer:v1",
    ObservabilityLane.RELIABILITY: "reliability-observer:v1",
}

PLATFORM_OBSERVER_EVENT_QUERIES = {
    ObservabilityLane.TRAFFIC: text("""
        SELECT event_id,event_type,observed_at_ms,actor_id,subject_id,request_id
        FROM warden_observer_traffic_events
        WHERE observed_at_ms BETWEEN :earliest_ms AND :now_ms
        ORDER BY observed_at_ms ASC,event_id ASC
    """),
    ObservabilityLane.SECURITY: text("""
        SELECT event_id,event_type,observed_at_ms,actor_id,subject_id,request_id
        FROM warden_observer_security_events
        WHERE observed_at_ms BETWEEN :earliest_ms AND :now_ms
        ORDER BY observed_at_ms ASC,event_id ASC
    """),
    ObservabilityLane.RELIABILITY: text("""
        SELECT event_id,event_type,observed_at_ms,actor_id,subject_id,request_id
        FROM warden_observer_reliability_events
        WHERE observed_at_ms BETWEEN :earliest_ms AND :now_ms
        ORDER BY observed_at_ms ASC,event_id ASC
    """),
}

INITIAL_PLATFORM_RULE_EVENT_TYPES = frozenset(
    event_type
    for rule in DETERMINISTIC_RULES.values()
    if rule.lane in INITIAL_PLATFORM_OBSERVERS
    for event_type in rule.event_types
)


@dataclass(frozen=True)
class PlatformObserverResult:
    observer_id: str
    lane: ObservabilityLane
    evaluated_event_count: int
    candidate_count: int
    created_case_ids: tuple[str, ...]
    dry_run: bool


def platform_observers_available() -> bool:
    return os.environ.get(
        "WARDEN_PLATFORM_OBSERVERS_AVAILABLE", "false"
    ).lower() == "true"


def initial_platform_lane(value: str | ObservabilityLane) -> ObservabilityLane:
    try:
        lane = value if isinstance(value, ObservabilityLane) else ObservabilityLane(str(value))
    except ValueError as error:
        raise WardenContractError("platform observer lane is invalid") from error
    if lane not in INITIAL_PLATFORM_OBSERVERS:
        raise WardenContractError("platform observer lane is not approved for this phase")
    return lane


def _rules_for_lane(lane: ObservabilityLane):
    return tuple(
        rule for rule in DETERMINISTIC_RULES.values() if rule.lane is lane
    )


def _load_lane_events(connection, lane: ObservabilityLane, *, now_ms: int):
    rules = _rules_for_lane(lane)
    if not rules:
        return ()
    earliest_ms = now_ms - max(rule.window_seconds for rule in rules) * 1_000
    rows = connection.execute(PLATFORM_OBSERVER_EVENT_QUERIES[lane], {
        "earliest_ms": earliest_ms,
        "now_ms": now_ms,
    }).mappings().all()
    return tuple(dict(row) for row in rows)


def evaluate_lane_rows(
    rows: Iterable[Mapping[str, object]],
    *,
    lane: ObservabilityLane,
    now_ms: int,
) -> tuple[ReviewCandidate, ...]:
    """Evaluate metadata from exactly one lane without reading event attributes."""
    approved_lane = initial_platform_lane(lane)
    events = tuple(dict(row) for row in rows)
    candidates = []
    for rule in _rules_for_lane(approved_lane):
        window_start = now_ms - rule.window_seconds * 1_000
        grouped = {}
        for event in events:
            observed_at_ms = int(event.get("observed_at_ms") or 0)
            if event.get("event_type") not in rule.event_types:
                continue
            if observed_at_ms < window_start or observed_at_ms > now_ms:
                continue
            if rule.group_by == "global":
                group_key = "global"
            else:
                group_key = str(event.get(rule.group_by) or "").strip()
                if not group_key:
                    continue
            grouped.setdefault(group_key, []).append(event)
        for group_key, matching in grouped.items():
            if len(matching) < rule.threshold:
                continue
            candidates.append(ReviewCandidate(
                rule_id=rule.rule_id,
                lane=approved_lane,
                case_type=rule.case_type,
                severity=rule.case_severity,
                group_key=group_key,
                event_ids=tuple(str(item["event_id"]) for item in matching),
                observed_count=len(matching),
                window_started_ms=window_start,
                window_ended_ms=now_ms,
            ))
    return tuple(sorted(
        candidates,
        key=lambda item: (-item.severity, item.rule_id, item.group_key),
    ))


def _digest(value: object) -> str:
    encoded = json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=True
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _persist_candidate(connection, candidate: ReviewCandidate, *, observer_id: str):
    group_key_digest = _digest({
        "lane": candidate.lane.value,
        "rule_id": candidate.rule_id,
        "group_key": candidate.group_key,
    })
    case_id = "case:" + uuid.uuid4().hex
    created_at = candidate.window_ended_ms // 1_000
    claimed = connection.execute(text("""
        INSERT IGNORE INTO warden_review_case_open_keys
        (lane,rule_id,group_key_digest,case_id,created_at)
        VALUES (:lane,:rule_id,:group_key_digest,:case_id,:created_at)
    """), {
        "lane": candidate.lane.value,
        "rule_id": candidate.rule_id,
        "group_key_digest": group_key_digest,
        "case_id": case_id,
        "created_at": created_at,
    })
    if claimed.rowcount != 1:
        return None
    event_ids = tuple(sorted(set(candidate.event_ids)))
    evidence_digest = _digest({"event_ids": event_ids})
    candidate_digest = _digest({
        "case_type": candidate.case_type,
        "evidence_digest": evidence_digest,
        "group_key_digest": group_key_digest,
        "lane": candidate.lane.value,
        "rule_id": candidate.rule_id,
        "window_started_ms": candidate.window_started_ms,
        "window_ended_ms": candidate.window_ended_ms,
    })
    connection.execute(text("""
        INSERT INTO warden_review_cases
        (case_id,observer_id,lane,rule_id,case_type,severity,group_key_digest,
         evidence_digest,observed_count,window_started_ms,window_ended_ms,
         requires_human_decision,candidate_digest,created_at)
        VALUES
        (:case_id,:observer_id,:lane,:rule_id,:case_type,:severity,
         :group_key_digest,:evidence_digest,:observed_count,:window_started_ms,
         :window_ended_ms,TRUE,:candidate_digest,:created_at)
    """), {
        "case_id": case_id,
        "observer_id": observer_id,
        "lane": candidate.lane.value,
        "rule_id": candidate.rule_id,
        "case_type": candidate.case_type,
        "severity": candidate.severity,
        "group_key_digest": group_key_digest,
        "evidence_digest": evidence_digest,
        "observed_count": candidate.observed_count,
        "window_started_ms": candidate.window_started_ms,
        "window_ended_ms": candidate.window_ended_ms,
        "candidate_digest": candidate_digest,
        "created_at": created_at,
    })
    for event_id in event_ids:
        connection.execute(text("""
            INSERT INTO warden_review_case_events
            (case_id,event_id,created_at)
            VALUES (:case_id,:event_id,:created_at)
        """), {
            "case_id": case_id,
            "event_id": event_id,
            "created_at": created_at,
        })
    connection.execute(text("""
        INSERT INTO warden_review_case_state_events
        (case_id,state,reason_code,actor_type,actor_id,human_actor_id,
         approval_id,created_at)
        VALUES
        (:case_id,'open','deterministic-rule-threshold','observer',
         :observer_id,NULL,NULL,:created_at)
    """), {
        "case_id": case_id,
        "observer_id": observer_id,
        "created_at": created_at,
    })
    return case_id


def run_platform_observer(
    connection,
    *,
    lane: str | ObservabilityLane,
    now_ms: int,
    dry_run: bool = False,
) -> PlatformObserverResult:
    approved_lane = initial_platform_lane(lane)
    observer_id = INITIAL_PLATFORM_OBSERVERS[approved_lane]
    if not dry_run and not platform_observers_available():
        raise WardenContractError("platform observers are disabled")
    rows = _load_lane_events(connection, approved_lane, now_ms=now_ms)
    candidates = evaluate_lane_rows(rows, lane=approved_lane, now_ms=now_ms)
    created = () if dry_run else tuple(
        case_id
        for candidate in candidates
        if (case_id := _persist_candidate(
            connection, candidate, observer_id=observer_id
        )) is not None
    )
    return PlatformObserverResult(
        observer_id=observer_id,
        lane=approved_lane,
        evaluated_event_count=len(rows),
        candidate_count=len(candidates),
        created_case_ids=created,
        dry_run=dry_run,
    )
