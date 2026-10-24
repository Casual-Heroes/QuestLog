"""Private, read-only Warden Operations Center."""

from __future__ import annotations

import os
import time
from datetime import datetime, timezone

from django.shortcuts import render
from sqlalchemy import text

from app.db import get_engine
from app.warden import (
    EncryptedEnvelope,
    decrypt_payload,
    load_master_key,
    webauthn_approvals_available,
)
from app.warden.monitoring_catalog import DETERMINISTIC_RULES, MONITORING_EVENTS
from app.warden.observability import (
    ObservabilityLane,
    RETENTION_POLICIES,
    observability_capture_enabled,
)
from app.warden.platform_observers import (
    INITIAL_PLATFORM_OBSERVERS,
    platform_observers_available,
)

from app.questlog_web.helpers import web_admin_required


def _owner_ids() -> frozenset[int]:
    values = set()
    for value in os.environ.get("WARDEN_OPERATIONS_OWNER_IDS", "").split(","):
        try:
            parsed = int(value.strip())
        except (TypeError, ValueError):
            continue
        if parsed > 0:
            values.add(parsed)
    return frozenset(values)


def _is_operations_owner(web_user) -> bool:
    try:
        return bool(web_user and int(web_user.id) in _owner_ids())
    except (TypeError, ValueError):
        return False


def _storage_snapshot():
    result = {
        "installed": False,
        "lane_counts": {},
        "high_severity_24h": 0,
        "events_24h": 0,
        "recent_events": (),
        "storage_error": None,
    }
    try:
        with get_engine().connect() as connection:
            tables = connection.execute(text("""
                SELECT table_name FROM information_schema.tables
                WHERE table_schema=DATABASE()
                  AND table_name IN ('warden_events', 'warden_event_ledger')
            """)).scalars().all()
            if set(tables) != {"warden_events", "warden_event_ledger"}:
                return result
            result["installed"] = True
            since_ms = int(time.time() * 1_000) - 86_400_000
            rows = connection.execute(text("""
                SELECT l.lane, COUNT(*) AS event_count,
                       SUM(CASE WHEN e.severity >= 7 THEN 1 ELSE 0 END) AS high_count
                FROM warden_event_ledger l
                JOIN warden_events e ON e.event_id=l.event_id
                WHERE e.observed_at_ms >= :since_ms
                GROUP BY l.lane
            """), {"since_ms": since_ms}).mappings().all()
            result["lane_counts"] = {
                str(row["lane"]): int(row["event_count"] or 0) for row in rows
            }
            result["events_24h"] = sum(result["lane_counts"].values())
            result["high_severity_24h"] = sum(int(row["high_count"] or 0) for row in rows)
            recent = connection.execute(text("""
                SELECT l.lane, e.event_type, e.severity, e.outcome,
                       e.reason_code, e.observed_at_ms, e.event_digest
                FROM warden_event_ledger l
                JOIN warden_events e ON e.event_id=l.event_id
                ORDER BY e.observed_at_ms DESC, e.id DESC
                LIMIT 30
            """)).mappings().all()
            result["recent_events"] = tuple(dict(row) for row in recent)
    except Exception:
        result["storage_error"] = "Observability storage could not be read safely."
    return result


def _review_case_snapshot():
    result = {
        "installed": False,
        "open_count": 0,
        "high_severity_count": 0,
        "recent": (),
        "storage_error": None,
    }
    try:
        with get_engine().connect() as connection:
            installed = connection.execute(text("""
                SELECT COUNT(*) FROM information_schema.tables
                WHERE table_schema=DATABASE()
                  AND table_name IN (
                    'warden_review_cases',
                    'warden_review_case_state_events',
                    'warden_review_case_open_keys'
                  )
            """)).scalar()
            if int(installed or 0) != 3:
                return result
            result["installed"] = True
            totals = connection.execute(text("""
                SELECT COUNT(*) AS open_count,
                       SUM(CASE WHEN c.severity >= 7 THEN 1 ELSE 0 END)
                           AS high_severity_count
                FROM warden_review_cases c
                JOIN warden_review_case_state_events s ON s.id=(
                    SELECT MAX(latest.id)
                    FROM warden_review_case_state_events latest
                    WHERE latest.case_id=c.case_id
                )
                WHERE s.state='open'
            """)).mappings().one()
            result["open_count"] = int(totals["open_count"] or 0)
            result["high_severity_count"] = int(
                totals["high_severity_count"] or 0
            )
            rows = connection.execute(text("""
                SELECT c.case_id,c.observer_id,c.lane,c.rule_id,c.case_type,
                       c.severity,c.observed_count,c.created_at,s.state
                FROM warden_review_cases c
                JOIN warden_review_case_state_events s ON s.id=(
                    SELECT MAX(latest.id)
                    FROM warden_review_case_state_events latest
                    WHERE latest.case_id=c.case_id
                )
                ORDER BY c.created_at DESC,c.id DESC
                LIMIT 50
            """)).mappings().all()
            recent = tuple(dict(row) for row in rows)
            result["recent"] = recent
    except Exception:
        result["storage_error"] = "Review case storage could not be read safely."
    return result


def _access_request_snapshot():
    result = {"installed": False, "pending": (), "storage_error": None}
    try:
        with get_engine().connect() as connection:
            installed = connection.execute(text("""
                SELECT COUNT(*) FROM information_schema.tables
                WHERE table_schema=DATABASE()
                  AND table_name IN (
                    'warden_access_requests','warden_access_request_state_events',
                    'warden_access_request_open_keys'
                  )
            """)).scalar()
            if int(installed or 0) != 3:
                return result
            result["installed"] = True
            rows = connection.execute(text("""
                SELECT r.request_id,r.subject_id,r.entitlement,r.reason_digest,
                       r.request_digest,r.created_at,r.expires_at,s.state,
                       r.isolation_partition,r.encrypted_request,r.encryption_key_id,
                       r.encrypted_payload_digest,
                       (SELECT p.proposal_id FROM warden_proposals p
                        WHERE JSON_CONTAINS(
                          CAST(p.evidence_ids_json AS JSON),JSON_QUOTE(r.request_id)
                        ) ORDER BY p.id DESC LIMIT 1) AS proposal_id
                FROM warden_access_requests r
                JOIN warden_access_request_state_events s ON s.id=(
                  SELECT s2.id FROM warden_access_request_state_events s2
                  WHERE s2.request_id=r.request_id ORDER BY s2.id DESC LIMIT 1
                )
                WHERE s.state IN ('requested','under-review')
                ORDER BY r.created_at ASC,r.id ASC LIMIT 100
            """)).mappings().all()
            pending = []
            master_key = load_master_key() if rows else None
            for row in rows:
                item = dict(row)
                envelope = EncryptedEnvelope(
                    ciphertext=bytes(item.pop("encrypted_request")),
                    key_id=item.pop("encryption_key_id"),
                    plaintext_digest=item.pop("encrypted_payload_digest"),
                )
                reason = decrypt_payload(
                    envelope,
                    isolation_partition=item.pop("isolation_partition"),
                    master_key=master_key,
                ).get("reason", "")
                item["reason"] = reason
                pending.append(item)
            result["pending"] = tuple(pending)
    except Exception:
        result["storage_error"] = "Access request storage could not be read safely."
    return result


def _passkey_snapshot(owner_id: int):
    result = {
        "installed": False, "credentials": (), "active_count": 0,
        "storage_error": None,
    }
    try:
        with get_engine().connect() as connection:
            installed = connection.execute(text("""
                SELECT COUNT(*) FROM information_schema.tables
                WHERE table_schema=DATABASE()
                  AND table_name='warden_webauthn_credentials'
            """)).scalar()
            if int(installed or 0) != 1:
                return result
            result["installed"] = True
            rows = connection.execute(text("""
                SELECT credential_id_hash,label,device_type,backed_up,status,
                       created_at,last_used_at
                FROM warden_webauthn_credentials
                WHERE human_actor_id=:actor_id ORDER BY id ASC
            """), {"actor_id": "human:" + str(int(owner_id))}).mappings().all()
            result["credentials"] = tuple(dict(row) for row in rows)
            result["active_count"] = sum(
                1 for row in rows if row["status"] == "active"
            )
    except Exception:
        result["storage_error"] = "Passkey storage could not be read safely."
    return result


def _utc_timestamp(seconds):
    try:
        return datetime.fromtimestamp(int(seconds), tz=timezone.utc).strftime(
            "%Y-%m-%d %H:%M:%S UTC"
        )
    except (TypeError, ValueError, OverflowError):
        return "Unknown"


def _platform_monitoring_context():
    snapshot = _storage_snapshot()
    observers_enabled = platform_observers_available()
    capture_enabled = observability_capture_enabled()
    lanes = []
    for lane in ObservabilityLane:
        definitions = [item for item in MONITORING_EVENTS.values() if item.lane is lane]
        rules = [item for item in DETERMINISTIC_RULES.values() if item.lane is lane]
        observer_ready = lane in INITIAL_PLATFORM_OBSERVERS
        lanes.append({
            "id": lane.value,
            "title": lane.value.replace("-", " ").title(),
            "event_count": len(definitions),
            "rule_count": len(rules),
            "observed_count": snapshot["lane_counts"].get(lane.value, 0),
            "retention_days": RETENTION_POLICIES[lane].days,
            "definitions": definitions,
            "rules": rules,
            "observer_ready": observer_ready,
            "observer_active": bool(
                capture_enabled and observers_enabled and observer_ready
            ),
        })
    review_cases = _review_case_snapshot()
    for item in review_cases["recent"]:
        item["created_at_display"] = _utc_timestamp(item.get("created_at"))
    for item in snapshot["recent_events"]:
        item["observed_at_display"] = _utc_timestamp(
            int(item.get("observed_at_ms") or 0) // 1_000
        )
    try:
        routine_sample_percent = max(
            0, min(int(os.environ.get("WARDEN_TRAFFIC_CAPTURE_PERCENT", "0")), 100)
        )
    except (TypeError, ValueError):
        routine_sample_percent = 0
    return {
        "capture_enabled": capture_enabled,
        "storage": snapshot,
        "lanes": lanes,
        "catalog_event_count": len(MONITORING_EVENTS),
        "catalog_rule_count": len(DETERMINISTIC_RULES),
        "platform_observers_enabled": observers_enabled,
        "review_cases": review_cases,
        "monitoring_environment": os.environ.get(
            "WARDEN_OBSERVABILITY_ENVIRONMENT", "not configured"
        ),
        "routine_sample_percent": routine_sample_percent,
        "ai_token_usage": 0,
        "ai_enabled": False,
        "automated_actions_enabled": False,
    }


@web_admin_required
def platform_monitoring(request):
    """Read-only, redacted monitoring dashboard for full site admins."""
    context = _platform_monitoring_context()
    context.update({
        "web_user": request.web_user,
        "active_page": "admin",
        "operations_owner": _is_operations_owner(request.web_user),
    })
    return render(request, "questlog_web/platform_monitoring.html", context)


@web_admin_required
def operations_center(request):
    if not _is_operations_owner(request.web_user):
        return render(request, "questlog_web/operations_access_required.html", {
            "web_user": request.web_user,
            "active_page": "admin",
            "operations_actor_id": int(request.web_user.id),
        }, status=403)
    context = _platform_monitoring_context()
    access_requests = _access_request_snapshot()
    passkeys = _passkey_snapshot(int(request.web_user.id))
    context.update({
        "web_user": request.web_user,
        "active_page": "admin",
        "access_requests": access_requests,
        "webauthn_approvals_enabled": webauthn_approvals_available(),
        "passkeys": passkeys,
    })
    return render(request, "questlog_web/operations_center.html", context)
