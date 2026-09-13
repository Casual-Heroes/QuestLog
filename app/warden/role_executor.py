"""Deterministic single-use executor for approved user entitlement permits."""

from __future__ import annotations

import hashlib
import json
import os
import secrets
import time
from dataclasses import dataclass

from sqlalchemy import text

from .contracts import (
    ExecutionAttempt,
    ExecutionPermit,
    WardenContractError,
    chained_receipt_digest,
    validate_execution_attempt,
)
from .webauthn_approvals import verify_receipt_signature


EXECUTABLE_USER_ENTITLEMENTS = frozenset({"contributor", "guide-writer"})


@dataclass(frozen=True)
class RoleExecutionResult:
    execution_id: str
    permit_id: str
    subject_id: str
    entitlement: str
    before_digest: str
    after_digest: str


def role_execution_available() -> bool:
    return os.environ.get("WARDEN_ROLE_EXECUTION_AVAILABLE", "false").lower() == "true"


def _digest_entitlements(values) -> str:
    payload = json.dumps(sorted(set(values)), separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _current_entitlements(connection, *, subject_id: str, user_row) -> tuple[str, ...]:
    values = {"member"}
    if user_row["is_admin"]:
        values.add("administrator")
    if user_row["is_mod"]:
        values.add("moderator")
    if user_row["is_contributor"]:
        values.add("contributor")
    rows = connection.execute(text("""
        SELECT e.entitlement,e.state FROM warden_user_entitlement_state_events e
        WHERE e.subject_id=:subject_id AND e.id=(
          SELECT e2.id FROM warden_user_entitlement_state_events e2
          WHERE e2.subject_id=e.subject_id AND e2.entitlement=e.entitlement
          ORDER BY e2.id DESC LIMIT 1
        )
    """), {"subject_id": subject_id}).mappings().all()
    for row in rows:
        if row["state"] == "granted":
            values.add(row["entitlement"])
        else:
            values.discard(row["entitlement"])
    return tuple(sorted(values))


def _validate_approved_authority(connection, permit: ExecutionPermit) -> None:
    approval = connection.execute(text("""
        SELECT * FROM warden_approvals
        WHERE approval_id=:approval_id AND proposal_id=:proposal_id
          AND proposal_digest=:proposal_digest AND decision='approve'
          AND authentication_method IN ('webauthn-hardware','webauthn-passkey')
    """), {
        "approval_id": permit.approval_id, "proposal_id": permit.proposal_id,
        "proposal_digest": permit.proposal_digest,
    }).mappings().first()
    if not approval or approval["human_actor_id"] != permit.human_actor_id:
        raise WardenContractError("permit lacks matching WebAuthn approval")
    proposal_state = connection.execute(text("""
        SELECT state FROM warden_proposal_state_events
        WHERE proposal_id=:proposal_id ORDER BY id DESC LIMIT 1
    """), {"proposal_id": permit.proposal_id}).scalar()
    if proposal_state != "approved":
        raise WardenContractError("approved proposal state is missing")
    receipts = connection.execute(text("""
        SELECT r.*,k.public_key FROM warden_receipts r
        JOIN warden_receipt_signing_keys k ON k.signing_key_id=r.signing_key_id
        WHERE r.receipt_type='human-approval' AND r.subject_id=:proposal_id
        ORDER BY r.id DESC LIMIT 10
    """), {"proposal_id": permit.proposal_id}).mappings().all()
    for receipt in receipts:
        try:
            payload = json.loads(receipt["receipt_json"])
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if (
            payload.get("approval_id") != permit.approval_id
            or payload.get("permit_id") != permit.permit_id
            or payload.get("proposal_digest") != permit.proposal_digest
            or chained_receipt_digest(receipt["previous_digest"], payload) != receipt["receipt_digest"]
            or not verify_receipt_signature(
                public_key_bytes=bytes(receipt["public_key"]),
                receipt_digest=receipt["receipt_digest"],
                server_signature=receipt["server_signature"],
            )
        ):
            continue
        return
    raise WardenContractError("permit lacks a valid signed approval receipt")


def execute_role_permit(connection, *, permit_id: str, now: int | None = None) -> RoleExecutionResult:
    """Consume one exact permit and grant one allowlisted entitlement."""
    if not role_execution_available():
        raise WardenContractError("role execution is disabled")
    executed_at = int(now or time.time())
    row = connection.execute(text("""
        SELECT * FROM warden_execution_permits
        WHERE permit_id=:permit_id FOR UPDATE
    """), {"permit_id": permit_id}).mappings().first()
    consumed = connection.execute(text("""
        SELECT 1 FROM warden_permit_consumptions
        WHERE permit_id=:permit_id LIMIT 1
    """), {"permit_id": permit_id}).scalar() if row else None
    if not row or consumed:
        raise WardenContractError("execution permit is invalid or already used")
    permit = ExecutionPermit(
        permit_id=row["permit_id"], proposal_id=row["proposal_id"],
        proposal_digest=row["proposal_digest"], approval_id=row["approval_id"],
        human_actor_id=row["human_actor_id"], action=row["action"],
        target_type=row["target_type"], target_id=row["target_id"],
        parameters_json=row["parameters_json"], preconditions_json=row["preconditions_json"],
        issued_at=int(row["issued_at"]), expires_at=int(row["expires_at"]),
    )
    _validate_approved_authority(connection, permit)
    parameters = json.loads(permit.parameters_json)
    preconditions = json.loads(permit.preconditions_json)
    subject_id = str(parameters.get("subject_id") or "")
    entitlement = str(parameters.get("entitlement") or "")
    if (
        permit.action != "role.grant"
        or permit.target_type != "user-entitlement"
        or permit.target_id != f"{subject_id}:{entitlement}"
        or entitlement not in EXECUTABLE_USER_ENTITLEMENTS
    ):
        raise WardenContractError("permit is outside the role executor allowlist")
    if not subject_id.startswith("human:") or not subject_id[6:].isdigit():
        raise WardenContractError("permit subject is invalid")
    subject_number = int(subject_id[6:])
    user = connection.execute(text("""
        SELECT id,is_admin,is_mod,is_contributor FROM web_users
        WHERE id=:subject_number FOR UPDATE
    """), {"subject_number": subject_number}).mappings().first()
    if not user:
        raise WardenContractError("permit subject does not exist")
    current = _current_entitlements(connection, subject_id=subject_id, user_row=user)
    expected = tuple(sorted(set(preconditions.get("current_entitlements") or ())))
    if current != expected:
        raise WardenContractError("role preconditions changed after approval")
    if entitlement in current:
        raise WardenContractError("entitlement is already granted")
    evidence_json = connection.execute(text("""
        SELECT evidence_ids_json FROM warden_proposals
        WHERE proposal_id=:proposal_id AND proposal_digest=:proposal_digest
    """), {
        "proposal_id": permit.proposal_id, "proposal_digest": permit.proposal_digest,
    }).scalar()
    try:
        request_ids = [
            value for value in json.loads(evidence_json)
            if str(value).startswith("access-request:")
        ]
    except (TypeError, ValueError, json.JSONDecodeError) as error:
        raise WardenContractError("proposal evidence is invalid") from error
    if len(request_ids) != 1:
        raise WardenContractError("role permit requires exactly one access request")
    request_id = request_ids[0]
    access_request = connection.execute(text("""
        SELECT r.request_digest,s.state FROM warden_access_requests r
        JOIN warden_access_request_state_events s ON s.id=(
          SELECT s2.id FROM warden_access_request_state_events s2
          WHERE s2.request_id=r.request_id ORDER BY s2.id DESC LIMIT 1
        )
        WHERE r.request_id=:request_id FOR UPDATE
    """), {"request_id": request_id}).mappings().first()
    if (
        not access_request
        or access_request["state"] != "approved"
        or access_request["request_digest"] != preconditions.get("request_digest")
    ):
        raise WardenContractError("approved access request no longer matches")
    attempt = ExecutionAttempt.create(
        executor_id="executor:user-entitlements", action=permit.action,
        target_type=permit.target_type, target_id=permit.target_id,
        parameters=parameters, preconditions=preconditions, attempted_at=executed_at,
    )
    validate_execution_attempt(permit, attempt, permit_already_used=False)
    execution_id = "execution:" + secrets.token_urlsafe(18)
    before_digest = _digest_entitlements(current)
    after_digest = _digest_entitlements(set(current) | {entitlement})
    connection.execute(text("""
        INSERT INTO warden_permit_consumptions
          (permit_id,execution_id,executor_id,consumed_at)
        VALUES (:permit_id,:execution_id,'executor:user-entitlements',:consumed_at)
    """), {"permit_id": permit.permit_id, "execution_id": execution_id, "consumed_at": executed_at})
    connection.execute(text("""
        INSERT INTO warden_user_entitlement_state_events
          (subject_id,entitlement,state,approval_id,permit_id,execution_id,actor_id,created_at)
        VALUES
          (:subject_id,:entitlement,'granted',:approval_id,:permit_id,:execution_id,
           'executor:user-entitlements',:created_at)
    """), {
        "subject_id": subject_id, "entitlement": entitlement,
        "approval_id": permit.approval_id, "permit_id": permit.permit_id,
        "execution_id": execution_id, "created_at": executed_at,
    })
    if entitlement == "contributor":
        connection.execute(text("""
            UPDATE web_users SET is_contributor=1,updated_at=:updated_at
            WHERE id=:subject_number AND is_contributor=0
        """), {"updated_at": executed_at, "subject_number": subject_number})
    connection.execute(text("""
        INSERT INTO warden_access_request_state_events
          (request_id,state,actor_id,reason_code,created_at)
        VALUES (:request_id,'fulfilled','executor:user-entitlements',:reason_code,:created_at)
    """), {
        "request_id": request_id, "reason_code": "approved-permit-executed",
        "created_at": executed_at,
    })
    connection.execute(text("""
        DELETE FROM warden_access_request_open_keys
        WHERE subject_id=:subject_id AND entitlement=:entitlement AND request_id=:request_id
    """), {"subject_id": subject_id, "entitlement": entitlement, "request_id": request_id})
    connection.execute(text("""
        INSERT INTO warden_executions
          (execution_id,permit_id,executor_id,action,target_type,target_id,before_digest,
           after_digest,outcome,error_code,started_at,finished_at)
        VALUES
          (:execution_id,:permit_id,'executor:user-entitlements',:action,:target_type,
           :target_id,:before_digest,:after_digest,'succeeded',NULL,:started_at,:finished_at)
    """), {
        "execution_id": execution_id, "permit_id": permit.permit_id,
        "action": permit.action, "target_type": permit.target_type,
        "target_id": permit.target_id, "before_digest": before_digest,
        "after_digest": after_digest, "started_at": executed_at, "finished_at": executed_at,
    })
    return RoleExecutionResult(
        execution_id=execution_id, permit_id=permit.permit_id,
        subject_id=subject_id, entitlement=entitlement,
        before_digest=before_digest, after_digest=after_digest,
    )
