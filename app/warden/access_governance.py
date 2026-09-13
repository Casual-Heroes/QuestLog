"""Fail-closed access request and role proposal contracts.

This module does not verify WebAuthn assertions and does not mutate user roles.
It prepares an encrypted request queue and an exact proposal for later human
approval by a separately configured verifier and deterministic executor.
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from .catalog import AGENT_CATALOG
from .contracts import Proposal, WardenContractError
from .encryption import encrypt_payload


ACCESS_GOVERNANCE_POLICY_VERSION = "access-governance-v1"
REQUESTABLE_ENTITLEMENTS = frozenset({"contributor", "guide-writer"})
OPEN_REQUEST_STATES = frozenset({"requested", "under-review"})


class AccessRequestState(str, Enum):
    REQUESTED = "requested"
    UNDER_REVIEW = "under-review"
    APPROVED = "approved"
    FULFILLED = "fulfilled"
    REJECTED = "rejected"
    WITHDRAWN = "withdrawn"
    EXPIRED = "expired"


_STATE_TRANSITIONS = {
    AccessRequestState.REQUESTED: frozenset({
        AccessRequestState.UNDER_REVIEW,
        AccessRequestState.WITHDRAWN,
        AccessRequestState.EXPIRED,
    }),
    AccessRequestState.UNDER_REVIEW: frozenset({
        AccessRequestState.APPROVED,
        AccessRequestState.REJECTED,
        AccessRequestState.WITHDRAWN,
        AccessRequestState.EXPIRED,
    }),
    AccessRequestState.APPROVED: frozenset({AccessRequestState.FULFILLED}),
    AccessRequestState.FULFILLED: frozenset(),
    AccessRequestState.REJECTED: frozenset(),
    AccessRequestState.WITHDRAWN: frozenset(),
    AccessRequestState.EXPIRED: frozenset(),
}


def access_requests_available() -> bool:
    return os.environ.get("WARDEN_ACCESS_REQUESTS_AVAILABLE", "false").lower() == "true"


def access_governance_enforced() -> bool:
    return os.environ.get("WARDEN_ACCESS_GOVERNANCE_ENFORCED", "false").lower() == "true"


def webauthn_approvals_available() -> bool:
    from .webauthn_approvals import webauthn_approvals_available as available
    return available()


def _human_id(value: Any, field_name: str) -> str:
    normalized = str(value or "").strip()
    if not normalized.startswith("human:") or not normalized[6:].isdigit():
        raise WardenContractError(f"{field_name} must be a human account reference")
    return normalized


def _canonical_json(value: dict[str, Any]) -> str:
    return json.dumps(
        value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False,
    )


@dataclass(frozen=True)
class AccessRequest:
    request_id: str
    requester_id: str
    subject_id: str
    entitlement: str
    reason_digest: str
    created_at: int
    expires_at: int
    policy_version: str = ACCESS_GOVERNANCE_POLICY_VERSION

    def __post_init__(self) -> None:
        if not str(self.request_id).startswith("access-request:"):
            raise WardenContractError("access request ID is invalid")
        requester = _human_id(self.requester_id, "requester_id")
        subject = _human_id(self.subject_id, "subject_id")
        if requester != subject:
            raise WardenContractError("self-service access requests cannot target another user")
        if self.entitlement not in REQUESTABLE_ENTITLEMENTS:
            raise WardenContractError("entitlement is not available for self-service request")
        if len(self.reason_digest) != 64 or any(c not in "0123456789abcdef" for c in self.reason_digest):
            raise WardenContractError("reason_digest must be a SHA-256 digest")
        if self.expires_at <= self.created_at:
            raise WardenContractError("access request expiration must follow creation")
        if self.policy_version != ACCESS_GOVERNANCE_POLICY_VERSION:
            raise WardenContractError("access request policy version is invalid")

    @property
    def digest(self) -> str:
        payload = {
            "created_at": self.created_at,
            "entitlement": self.entitlement,
            "expires_at": self.expires_at,
            "policy_version": self.policy_version,
            "reason_digest": self.reason_digest,
            "request_id": self.request_id,
            "requester_id": self.requester_id,
            "subject_id": self.subject_id,
        }
        return hashlib.sha256(_canonical_json(payload).encode("utf-8")).hexdigest()


def create_access_request(
    *, requester_id: str, subject_id: str, entitlement: str, reason: str,
    created_at: int | None = None, expires_at: int | None = None,
) -> tuple[AccessRequest, str]:
    normalized_reason = " ".join(str(reason or "").split())
    if not 20 <= len(normalized_reason) <= 2_000:
        raise WardenContractError("request reason must contain 20 to 2000 characters")
    now = int(created_at or time.time())
    request = AccessRequest(
        request_id=f"access-request:{secrets.token_urlsafe(18)}",
        requester_id=_human_id(requester_id, "requester_id"),
        subject_id=_human_id(subject_id, "subject_id"),
        entitlement=str(entitlement or "").strip().lower(),
        reason_digest=hashlib.sha256(normalized_reason.encode("utf-8")).hexdigest(),
        created_at=now,
        expires_at=int(expires_at or now + 30 * 86_400),
    )
    return request, normalized_reason


def validate_access_request_transition(
    current: AccessRequestState, target: AccessRequestState, *, actor_id: str,
    requester_id: str,
) -> None:
    actor = _human_id(actor_id, "actor_id")
    requester = _human_id(requester_id, "requester_id")
    if target not in _STATE_TRANSITIONS[current]:
        raise WardenContractError("access request state transition is not allowed")
    if target is AccessRequestState.WITHDRAWN and actor != requester:
        raise WardenContractError("only the requester can withdraw an access request")
    if target in {AccessRequestState.UNDER_REVIEW, AccessRequestState.APPROVED,
                  AccessRequestState.REJECTED} and actor == requester:
        raise WardenContractError("requesters cannot review or decide their own access")


def build_role_grant_proposal(
    request: AccessRequest, *, current_entitlements: tuple[str, ...],
    created_at: int, expires_at: int,
) -> Proposal:
    """Build the exact role grant for owner review without making a decision."""
    if request.entitlement in current_entitlements:
        raise WardenContractError("subject already has the requested entitlement")
    definition = AGENT_CATALOG["identity-access-governor"]
    return Proposal.create(
        proposal_id=f"proposal:{secrets.token_urlsafe(18)}",
        manifest=definition.manifest,
        action="role.grant",
        target_type="user-entitlement",
        target_id=f"{request.subject_id}:{request.entitlement}",
        parameters={"entitlement": request.entitlement, "subject_id": request.subject_id},
        preconditions={
            "current_entitlements": sorted(set(current_entitlements)),
            "request_digest": request.digest,
            "request_state": AccessRequestState.UNDER_REVIEW.value,
        },
        reason="Human-requested entitlement review",
        rollback="Create a separately approved role.revoke proposal",
        evidence_ids=(request.request_id,),
        created_at=created_at,
        expires_at=expires_at,
    )


def persist_access_request(connection, request: AccessRequest, reason: str, *, master_key: bytes) -> None:
    """Persist one encrypted self-service request and its append-only initial state."""
    if not access_requests_available():
        raise WardenContractError("access requests are not available yet")
    existing = connection.execute(text("""
        SELECT k.request_id,r.expires_at
        FROM warden_access_request_open_keys k
        JOIN warden_access_requests r ON r.request_id=k.request_id
        WHERE k.subject_id=:subject AND k.entitlement=:entitlement
        FOR UPDATE
    """), {"subject": request.subject_id, "entitlement": request.entitlement}).mappings().first()
    if existing and int(existing["expires_at"]) > request.created_at:
        raise WardenContractError("an open request already exists for this entitlement")
    if existing:
        connection.execute(text("""
            INSERT INTO warden_access_request_state_events
              (request_id,state,actor_id,reason_code,created_at)
            VALUES (:request_id,:state,:actor_id,:reason_code,:created_at)
        """), {
            "request_id": existing["request_id"],
            "state": AccessRequestState.EXPIRED.value,
            "actor_id": "system:access-governance",
            "reason_code": "request-expired",
            "created_at": request.created_at,
        })
        connection.execute(text("""
            DELETE FROM warden_access_request_open_keys
            WHERE subject_id=:subject AND entitlement=:entitlement
        """), {"subject": request.subject_id, "entitlement": request.entitlement})

    partition = hashlib.sha256(f"access-request|{request.subject_id}".encode("utf-8")).hexdigest()
    envelope = encrypt_payload(
        {"reason": reason}, isolation_partition=partition, master_key=master_key,
    )
    try:
        connection.execute(text("""
            INSERT INTO warden_access_request_open_keys
              (subject_id,entitlement,request_id,created_at)
            VALUES (:subject,:entitlement,:request_id,:created_at)
        """), {
            "subject": request.subject_id,
            "entitlement": request.entitlement,
            "request_id": request.request_id,
            "created_at": request.created_at,
        })
    except IntegrityError as error:
        raise WardenContractError(
            "an open request already exists for this entitlement"
        ) from error
    connection.execute(text("""
        INSERT INTO warden_access_requests
          (request_id,requester_id,subject_id,entitlement,isolation_partition,
           encrypted_request,encryption_key_id,reason_digest,request_digest,
           encrypted_payload_digest,policy_version,created_at,expires_at)
        VALUES
          (:request_id,:requester_id,:subject_id,:entitlement,:partition,
           :encrypted,:key_id,:reason_digest,:request_digest,:payload_digest,
           :policy_version,:created_at,:expires_at)
    """), {
        "request_id": request.request_id, "requester_id": request.requester_id,
        "subject_id": request.subject_id, "entitlement": request.entitlement,
        "partition": partition, "encrypted": envelope.ciphertext, "key_id": envelope.key_id,
        "payload_digest": envelope.plaintext_digest,
        "reason_digest": request.reason_digest, "request_digest": request.digest,
        "policy_version": request.policy_version, "created_at": request.created_at,
        "expires_at": request.expires_at,
    })
    connection.execute(text("""
        INSERT INTO warden_access_request_state_events
          (request_id,state,actor_id,reason_code,created_at)
        VALUES (:request_id,:state,:actor_id,:reason_code,:created_at)
    """), {
        "request_id": request.request_id, "state": AccessRequestState.REQUESTED.value,
        "actor_id": request.requester_id, "reason_code": "self-service-request",
        "created_at": request.created_at,
    })


def list_access_requests(connection, *, subject_id: str | None = None, limit: int = 100):
    limit = max(1, min(int(limit), 100))
    where = "WHERE r.subject_id=:subject" if subject_id else ""
    parameters = {"subject": _human_id(subject_id, "subject_id")} if subject_id else {}
    return connection.execute(text(f"""
        SELECT r.request_id,r.requester_id,r.subject_id,r.entitlement,
               r.reason_digest,r.request_digest,r.created_at,r.expires_at,s.state
        FROM warden_access_requests r
        JOIN warden_access_request_state_events s ON s.id=(
          SELECT s2.id FROM warden_access_request_state_events s2
          WHERE s2.request_id=r.request_id ORDER BY s2.id DESC LIMIT 1
        )
        {where}
        ORDER BY r.created_at DESC,r.id DESC LIMIT {limit}
    """), parameters).mappings().all()


def prepare_access_request_proposal(
    connection, *, request_id: str, reviewer_id: str,
    current_entitlements: tuple[str, ...], now: int | None = None,
) -> Proposal:
    """Move one request into review and persist its exact pending proposal."""
    reviewed_at = int(now or time.time())
    row = connection.execute(text("""
        SELECT r.*,s.state
        FROM warden_access_requests r
        JOIN warden_access_request_state_events s ON s.id=(
          SELECT s2.id FROM warden_access_request_state_events s2
          WHERE s2.request_id=r.request_id ORDER BY s2.id DESC LIMIT 1
        )
        WHERE r.request_id=:request_id
        FOR UPDATE
    """), {"request_id": request_id}).mappings().first()
    if not row or row["state"] != AccessRequestState.REQUESTED.value:
        raise WardenContractError("access request is not available for review")
    if int(row["expires_at"]) <= reviewed_at:
        raise WardenContractError("access request has expired")
    reviewer = _human_id(reviewer_id, "reviewer_id")
    validate_access_request_transition(
        AccessRequestState.REQUESTED, AccessRequestState.UNDER_REVIEW,
        actor_id=reviewer, requester_id=row["requester_id"],
    )
    request = AccessRequest(
        request_id=row["request_id"], requester_id=row["requester_id"],
        subject_id=row["subject_id"], entitlement=row["entitlement"],
        reason_digest=row["reason_digest"], created_at=int(row["created_at"]),
        expires_at=int(row["expires_at"]), policy_version=row["policy_version"],
    )
    if request.digest != row["request_digest"]:
        raise WardenContractError("persisted access request digest does not match")
    proposal = build_role_grant_proposal(
        request, current_entitlements=current_entitlements,
        created_at=reviewed_at, expires_at=min(reviewed_at + 900, request.expires_at),
    )
    connection.execute(text("""
        INSERT INTO warden_proposals
          (proposal_id,run_id,agent_id,agent_version,action,target_type,target_id,
           parameters_json,preconditions_json,reason,rollback,evidence_ids_json,
           proposal_digest,created_at,expires_at)
        VALUES
          (:proposal_id,:run_id,:agent_id,:agent_version,:action,:target_type,:target_id,
           :parameters,:preconditions,:reason,:rollback,:evidence_ids,
           :digest,:created_at,:expires_at)
    """), {
        "proposal_id": proposal.proposal_id,
        "run_id": "access-review:" + secrets.token_urlsafe(18),
        "agent_id": proposal.agent_id, "agent_version": proposal.agent_version,
        "action": proposal.action, "target_type": proposal.target_type,
        "target_id": proposal.target_id, "parameters": proposal.parameters_json,
        "preconditions": proposal.preconditions_json, "reason": proposal.reason,
        "rollback": proposal.rollback,
        "evidence_ids": json.dumps(list(proposal.evidence_ids), separators=(",", ":")),
        "digest": proposal.digest, "created_at": proposal.created_at,
        "expires_at": proposal.expires_at,
    })
    connection.execute(text("""
        INSERT INTO warden_proposal_state_events
          (proposal_id,state,actor_id,reason,created_at)
        VALUES (:proposal_id,'pending_review',:actor_id,:reason,:created_at)
    """), {
        "proposal_id": proposal.proposal_id, "actor_id": reviewer,
        "reason": "Owner opened exact entitlement review", "created_at": reviewed_at,
    })
    connection.execute(text("""
        INSERT INTO warden_access_request_state_events
          (request_id,state,actor_id,reason_code,created_at)
        VALUES (:request_id,'under-review',:actor_id,:reason_code,:created_at)
    """), {
        "request_id": request.request_id, "actor_id": reviewer,
        "reason_code": "proposal-prepared", "created_at": reviewed_at,
    })
    return proposal
