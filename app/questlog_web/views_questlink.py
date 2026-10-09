"""QuestLink v1 authentication, ticket delivery, and receipt endpoints."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import time

from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods
from django_ratelimit.decorators import ratelimit
from sqlalchemy import text

from app.db import get_db_session
from .questlink_economy import (
    QuestLinkEconomyError,
    expire_and_refund_tickets,
    settle_ticket_receipt,
    ticket_settlement_status,
)
from .questlink_protocol import (
    MORTAL_SHELL_2_ADAPTER_ID,
    MORTAL_SHELL_2_HEARTBEAT_CAPABILITY_IDS,
    MORTAL_SHELL_2_GAME_ID,
    MORTAL_SHELL_2_LIVE_ADAPTER_VERSION,
    MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS,
    MORTAL_SHELL_2_PILOT_RUNTIME_TARGET,
    MORTAL_SHELL_2_PRODUCTION_CAPABILITY_IDS,
    MORTAL_SHELL_2_RETIRED_CAPABILITY_IDS,
    MORTAL_SHELL_2_WITHDRAWN_CAPABILITY_IDS,
    MORTAL_SHELL_2_LIVE_TEST_CAPABILITY_IDS,
    MORTAL_SHELL_2_VALIDATED_CAPABILITY_IDS,
    MORTAL_SHELL_2_SIMULATOR_ADAPTER_VERSION,
    QuestLinkValidationError,
    validate_device_id,
    verify_execution_receipt,
)
from .questlink_service import (
    QUESTLINK_CLIENT,
    QUESTLINK_CLIENT_VERSION,
    QuestLinkServiceError,
    authenticate_device_request,
    canonical_json,
    exchange_auth_grant,
)
from .ms2_settings_mayhem import SETTINGS_BY_ID
from .helpers import api_login_required


MAX_JSON_BODY_BYTES = 32 * 1024
MAX_RECEIPT_FAILURES = 5
MAX_VERIFIED_CAPABILITIES = 100
_VERIFIED_CAPABILITY_RE = re.compile(r"^ms2\.[a-z0-9_]{1,95}$")

_MS2_GLOOM_RECEIPT_CONTRACT_PATH = (
    Path(__file__).resolve().parents[2]
    / "questlink/contracts/ms2_gloom_receipts_v1.json"
)
_MS2_INSTANT_FATE_RECEIPT_CONTRACT_PATH = (
    Path(__file__).resolve().parents[2]
    / "questlink/contracts/ms2_instant_fate_receipt_v2.json"
)
_MS2_NATIVE_ACTION_CONTRACT_PATH = (
    Path(__file__).resolve().parents[2]
    / "questlink/contracts/ms2_production_native_actions_v1.json"
)
_MS2_R26_3_SITE_DELTA_PATH = (
    Path(__file__).resolve().parents[2]
    / "questlink/contracts/ms2_r26_3_site_delta.json"
)

_MS2_TARSTONE_INFUSION_PROOFS = {
    "ms2.bleed_infusion": ("melee", "bloodcurse", False, "Arbiter's Prize", 30, 4, "strikes", "GE_Unlock_Elemental_Weapon_Bleed"),
    "ms2.poison_infusion": ("melee", "poison", False, "Serpent Stone", 15, 4, "strikes", "GE_Unlock_Elemental_Weapon_Poison"),
    "ms2.frost_infusion": ("melee", "frost", False, "Warden's Stone", 30, 4, "strikes", "GE_Unlock_Elemental_Weapon_Frost"),
    "ms2.curse_infusion": ("melee", "curse", False, "Curseblood Stone", 30, 4, "strikes", "GE_Unlock_Elemental_Weapon_Curse"),
    "ms2.burn_infusion": ("melee", "burn", False, "Inflamed Clawstone", 30, 4, "strikes", "GE_Unlock_Elemental_Weapon_Burn"),
    "ms2.sidearm_bleed_infusion": ("sidearm", "bloodcurse", True, "Viletongue Hedron", 20, 4, "shots", "GE_Unlock_Elemental_Sidearm_Bleed"),
    "ms2.sidearm_poison_infusion": ("sidearm", "poison", True, "Hag Stone", 20, 15, "shots", "GE_Unlock_Elemental_Sidearm_Poison"),
    "ms2.sidearm_frost_infusion": ("sidearm", "frost", True, "Frostshard Stone", 20, 40, "shots", "GE_Unlock_Elemental_Sidearm_Frost"),
    "ms2.sidearm_curse_infusion": ("sidearm", "curse", True, "Accursed Stone", 20, 15, "shots", "GE_Unlock_Elemental_Sidearm_Curse"),
    "ms2.sidearm_burn_infusion": ("sidearm", "burn", True, "Emberseed Stone", 20, 4, "shots", "GE_Unlock_Elemental_Sidearm_Burn"),
}


def _load_ms2_gloom_receipt_contract():
    document = json.loads(
        _MS2_GLOOM_RECEIPT_CONTRACT_PATH.read_text(encoding="utf-8")
    )
    expected_metadata = {
        "schema_version": 1,
        "contract_id": "questlink.ms2.gloom-receipts.v1",
        "game_id": MORTAL_SHELL_2_GAME_ID,
        "game_build": MORTAL_SHELL_2_PILOT_RUNTIME_TARGET["steam_build_id"],
        "adapter_id": MORTAL_SHELL_2_ADAPTER_ID,
        "adapter_version": MORTAL_SHELL_2_LIVE_ADAPTER_VERSION,
    }
    results = document.get("applied_results")
    expected_fields = {
        "ms2.gloom_tax": {
            "current_gloom_percent", "gloom_after", "gloom_before",
            "gloom_removed", "rounding",
        },
        "ms2.gloom_annihilation": {
            "gloom_after", "gloom_before", "gloom_removed",
        },
    }
    if (
        any(document.get(key) != value for key, value in expected_metadata.items())
        or not isinstance(results, dict)
        or set(results) != set(expected_fields)
        or any(
            not isinstance(results[capability_id], dict)
            or set(results[capability_id].get("exact_fields", [])) != fields
            or set(results[capability_id].get("types", {})) != fields
            for capability_id, fields in expected_fields.items()
        )
    ):
        raise RuntimeError("Invalid Mortal Shell II Gloom receipt contract")
    return results


_MS2_GLOOM_RECEIPT_RESULTS = _load_ms2_gloom_receipt_contract()


def _load_ms2_instant_fate_receipt_contract():
    document = json.loads(
        _MS2_INSTANT_FATE_RECEIPT_CONTRACT_PATH.read_text(encoding="utf-8")
    )
    expected_fields = {
        "activation_accepted", "death_event", "death_state_after",
        "death_state_before", "health_after", "health_before",
        "is_dead_or_dying", "shell_severed_before",
    }
    expected_types = {
        "activation_accepted": "boolean",
        "death_event": "string",
        "death_state_after": "boolean",
        "death_state_before": "boolean",
        "health_after": "number",
        "health_before": "number",
        "is_dead_or_dying": "boolean",
        "shell_severed_before": "boolean",
    }
    expected_invariants = {
        "activation_accepted": True,
        "death_event": "Event.Death.Instant",
        "death_state_before": False,
        "death_state_after": True,
        "is_dead_or_dying": True,
        "health_before_minimum_exclusive": 0,
        "health_after_minimum": 0,
    }
    expected_metadata = {
        "schema_version": 2,
        "contract_id": "questlink.ms2.instant-fate-receipt.v2",
        "game_id": MORTAL_SHELL_2_GAME_ID,
        "game_build": MORTAL_SHELL_2_PILOT_RUNTIME_TARGET["steam_build_id"],
        "adapter_id": MORTAL_SHELL_2_ADAPTER_ID,
        "adapter_version": MORTAL_SHELL_2_LIVE_ADAPTER_VERSION,
        "capability_id": "ms2.instant_fate",
    }
    if (
        any(document.get(key) != value for key, value in expected_metadata.items())
        or set(document.get("exact_result_fields", [])) != expected_fields
        or document.get("types") != expected_types
        or document.get("applied_invariants") != expected_invariants
        or set(document.get("legacy_receipt_invalid", []))
        != {"death_started", "shell_severed_before", "is_dead_or_dying"}
    ):
        raise RuntimeError("Invalid Mortal Shell II Instant Fate receipt contract")
    return document


_MS2_INSTANT_FATE_RECEIPT = _load_ms2_instant_fate_receipt_contract()


def _load_ms2_shell_last_stand_receipt_contract():
    document = json.loads(
        _MS2_NATIVE_ACTION_CONTRACT_PATH.read_text(encoding="utf-8")
    )
    expected_metadata = {
        "schema_version": 1,
        "contract_id": "questlink.ms2.production-native-actions.v1",
        "game_id": MORTAL_SHELL_2_GAME_ID,
        "game_build": MORTAL_SHELL_2_PILOT_RUNTIME_TARGET["steam_build_id"],
        "adapter_id": MORTAL_SHELL_2_ADAPTER_ID,
        "frozen_adapter_version": MORTAL_SHELL_2_LIVE_ADAPTER_VERSION,
    }
    rows = document.get("capabilities")
    matches = [
        row for row in rows if isinstance(row, dict)
        and row.get("capability_id") == "ms2.shell_last_stand"
    ] if isinstance(rows, list) else []
    expected_fields = {
        "capability_id", "duration_seconds", "effect_count", "effect_level",
        "expires_at", "min_shell_health_after", "min_shell_health_before",
        "native_effects", "native_path", "state_prevent_shell_death_after",
        "state_prevent_shell_death_before",
    }
    if (
        any(document.get(key) != value for key, value in expected_metadata.items())
        or len(matches) != 1
        or matches[0].get("parameters") != {"duration_seconds": [5, 8, 10]}
        or set(matches[0].get("result_fields", [])) != expected_fields
        or matches[0].get("native_effects") != ["GE_PreventShellDeath"]
        or matches[0].get("live_status")
        != "testable_request_binding_required"
        or matches[0].get("replacement_binding", {}).get("effect_level") != 0
        or matches[0].get("replacement_binding", {}).get("native_owner")
        != "BP_InteractionInfinitySealPrologue.PreventShellDeath"
    ):
        raise RuntimeError(
            "Invalid Mortal Shell II Shell's Last Stand receipt contract"
        )
    return matches[0]


_MS2_SHELL_LAST_STAND_RECEIPT = (
    _load_ms2_shell_last_stand_receipt_contract()
)


def _load_ms2_r26_3_site_delta():
    document = json.loads(
        _MS2_R26_3_SITE_DELTA_PATH.read_text(encoding="utf-8")
    )
    expected_metadata = {
        "schema_version": 1,
        "release": "QuestLink-MS2-v5-r26.3",
        "adapter_version": MORTAL_SHELL_2_LIVE_ADAPTER_VERSION,
        "site_schema_migration_required": False,
    }
    actions = document.get("actions")
    frost = actions.get("ms2.frost_infusion") if isinstance(actions, dict) else None
    fps_guard = document.get("fps_guard")
    expected_frost_effects = [
        "GE_Unlock_Elemental_Weapon_Frost",
        "GE_Unlock_WeaponBuff",
        "GA_Melee_InflictElemental_WardensStone_Level1_4Strikes",
    ]
    if (
        any(document.get(key) != value for key, value in expected_metadata.items())
        or set(actions or {}) != {
            "ms2.refill_mothers_pulse", "ms2.riposte_rally",
            "ms2.frost_infusion",
        }
        or not isinstance(frost, dict)
        or frost.get("receipt_contract") != "timed_effect_compatibility"
        or frost.get("native_lifetime") != {"connected_melee_strikes": 4}
        or frost.get("resolve_cost") != 0
        or frost.get("ticket_duration_seconds_semantics")
        != "safety_cleanup_timeout_only"
        or frost.get("native_effects") != expected_frost_effects
        or set(frost.get("exact_result_fields", []))
        != {
            "capability_id", "duration_seconds", "expires_at", "effect_count",
            "native_effects", "magnitude_percent",
        }
        or not isinstance(fps_guard, dict)
        or fps_guard.get("validated_roster_survives_experimental_latch") is not True
        or fps_guard.get("martyrs_edge_expensive_operations_are_staged") is not True
        or fps_guard.get("global_ability_scans_per_stage") != 1
        or fps_guard.get("yield_tick_after_potentially_expensive_operation") is not True
    ):
        raise RuntimeError("Invalid Mortal Shell II r26.3 site delta")
    return document


_MS2_R26_3_SITE_DELTA = _load_ms2_r26_3_site_delta()


def _headers(response):
    response["Cache-Control"] = "no-store"
    response["Pragma"] = "no-cache"
    response["Referrer-Policy"] = "no-referrer"
    return response


def _success(data=None, *, status=200):
    return _headers(JsonResponse({"ok": True, **(data or {})}, status=status))


def _ticket_delivery(ticket):
    """Return the strict poll envelope consumed by QuestLink v5."""
    return _headers(JsonResponse({"ticket": ticket}))


def _error(code, message, status=400):
    return _headers(JsonResponse({
        "ok": False,
        "error": str(code),
        "message": str(message),
    }, status=status))


def _json_body(request):
    if request.content_type != "application/json":
        raise QuestLinkServiceError(
            "unsupported_media_type", "Content-Type must be application/json.", 415
        )
    if len(request.body or b"") > MAX_JSON_BODY_BYTES:
        raise QuestLinkServiceError(
            "payload_too_large", "The request body exceeds 32 KiB.", 413
        )
    try:
        value = json.loads((request.body or b"{}").decode("utf-8"))
    except (UnicodeDecodeError, ValueError, TypeError) as exc:
        raise QuestLinkServiceError(
            "invalid_json", "The request body must be valid JSON."
        ) from exc
    if not isinstance(value, dict):
        raise QuestLinkServiceError(
            "invalid_json", "The request body must be a JSON object."
        )
    return value


@csrf_exempt
@ratelimit(key="ip", rate="10/m", block=False)
@require_http_methods(["POST"])
def api_questlink_auth_exchange(request):
    """Consume one PKCE-bound grant and rotate one device credential."""
    if getattr(request, "limited", False):
        return _error("rate_limited", "Try again later.", 429)
    try:
        payload = _json_body(request)
        required = {
            "code", "code_verifier", "state", "device_id", "device_name",
            "client", "client_version",
        }
        if set(payload) != required:
            raise QuestLinkServiceError(
                "invalid_request_fields", "The authentication fields are invalid."
            )
        with get_db_session() as db:
            result = exchange_auth_grant(db, **payload)
        return _headers(JsonResponse(result))
    except QuestLinkServiceError as exc:
        return _error(exc.code, exc.message, exc.status)
    except QuestLinkValidationError as exc:
        return _error(exc.code, exc.message, 400)


def _validated_runtime(payload):
    required = {
        "protocol_version", "client_version", "game_id", "game_build",
        "adapter_id", "adapter_version", "runtime_mode",
    }
    life_state_fields = {
        "game_state", "player_object_available", "current_health",
        "maximum_health", "shell_severed",
    }
    optional = {
        "verified_capabilities", "testable_capabilities", *life_state_fields,
    }
    if not required.issubset(payload) or not set(payload).issubset(required | optional):
        raise QuestLinkServiceError(
            "invalid_runtime_fields", "The runtime fields are invalid."
        )
    if payload["protocol_version"] != 1:
        raise QuestLinkServiceError(
            "unsupported_protocol", "The QuestLink protocol is unsupported.", 409
        )
    if payload["client_version"] != QUESTLINK_CLIENT_VERSION:
        raise QuestLinkServiceError(
            "unsupported_client_version", "This QuestLink version is unsupported.", 409
        )
    expected = {
        "game_id": MORTAL_SHELL_2_GAME_ID,
        "game_build": MORTAL_SHELL_2_PILOT_RUNTIME_TARGET["steam_build_id"],
        "adapter_id": MORTAL_SHELL_2_ADAPTER_ID,
    }
    if any(payload.get(key) != value for key, value in expected.items()):
        raise QuestLinkServiceError(
            "runtime_binding_mismatch", "The QuestLink runtime binding failed.", 409
        )
    if payload["runtime_mode"] not in {"simulator", "live"}:
        raise QuestLinkServiceError(
            "invalid_runtime_mode", "The QuestLink runtime mode is invalid."
        )
    adapter_version = str(payload.get("adapter_version") or "")
    if not adapter_version or len(adapter_version) > 80:
        raise QuestLinkServiceError(
            "invalid_adapter_version", "The adapter version is invalid."
        )
    expected_adapter_version = (
        MORTAL_SHELL_2_LIVE_ADAPTER_VERSION
        if payload["runtime_mode"] == "live"
        else MORTAL_SHELL_2_SIMULATOR_ADAPTER_VERSION
    )
    if adapter_version != expected_adapter_version:
        raise QuestLinkServiceError(
            "adapter_version_mismatch",
            "The QuestLink adapter version is not approved for this runtime mode.",
            409,
        )
    supplied_life_state_fields = life_state_fields & set(payload)
    if supplied_life_state_fields and supplied_life_state_fields != life_state_fields:
        raise QuestLinkServiceError(
            "invalid_life_state",
            "The QuestLink life-state evidence is incomplete.",
        )
    life_state = None
    if supplied_life_state_fields:
        game_state = payload["game_state"]
        player_available = payload["player_object_available"]
        current_health = payload["current_health"]
        maximum_health = payload["maximum_health"]
        shell_severed = payload["shell_severed"]
        allowed_states = {
            "playing", "severed", "dead", "loading", "menu",
            "player_unavailable", "life_state_unavailable",
        }
        numeric_health = all(
            value is None or (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value)
                and value >= 0
            )
            for value in (current_health, maximum_health)
        )
        if (
            payload["runtime_mode"] != "live"
            or game_state not in allowed_states
            or not isinstance(player_available, bool)
            or not isinstance(shell_severed, bool)
            or not numeric_health
            or (game_state in {"playing", "severed"} and not player_available)
            or (
                game_state in {"playing", "severed"}
                and (
                    current_health is None
                    or maximum_health is None
                    or maximum_health <= 0
                )
            )
            or (game_state == "severed" and not shell_severed)
            or (game_state == "playing" and shell_severed)
        ):
            raise QuestLinkServiceError(
                "invalid_life_state",
                "The QuestLink life-state evidence is invalid.",
            )
        life_state = {
            "game_state": game_state,
            "player_object_available": player_available,
            "current_health": current_health,
            "maximum_health": maximum_health,
            "shell_severed": shell_severed,
        }
    verified_capabilities = payload.get("verified_capabilities")
    if (
        isinstance(verified_capabilities, list)
        and any(
            capability_id in MORTAL_SHELL_2_WITHDRAWN_CAPABILITY_IDS
            for capability_id in verified_capabilities
        )
    ):
        raise QuestLinkServiceError(
            "invalid_verified_capabilities",
            "The verified capability list contains a withdrawn action.",
        )
    if isinstance(verified_capabilities, list):
        verified_capabilities = [
            capability_id for capability_id in verified_capabilities
            if capability_id not in MORTAL_SHELL_2_RETIRED_CAPABILITY_IDS
        ]
    if payload["runtime_mode"] == "live" and verified_capabilities is None:
        raise QuestLinkServiceError(
            "invalid_verified_capabilities",
            "The live runtime must advertise its verified capability list.",
        )
    if verified_capabilities is not None:
        if (
            not isinstance(verified_capabilities, list)
            or len(verified_capabilities) > MAX_VERIFIED_CAPABILITIES
            or any(
                not isinstance(capability_id, str)
                or not _VERIFIED_CAPABILITY_RE.fullmatch(capability_id)
                or capability_id not in (
                    MORTAL_SHELL_2_HEARTBEAT_CAPABILITY_IDS
                    if payload["runtime_mode"] == "live"
                    else MORTAL_SHELL_2_PRODUCTION_CAPABILITY_IDS
                )
                for capability_id in verified_capabilities
            )
            or len(set(verified_capabilities)) != len(verified_capabilities)
        ):
            raise QuestLinkServiceError(
                "invalid_verified_capabilities",
                "The verified capability list is invalid.",
            )
        verified_capabilities = sorted(verified_capabilities)
    testable_capabilities = payload.get("testable_capabilities")
    if (
        isinstance(testable_capabilities, list)
        and any(
            capability_id in MORTAL_SHELL_2_WITHDRAWN_CAPABILITY_IDS
            for capability_id in testable_capabilities
        )
    ):
        raise QuestLinkServiceError(
            "invalid_testable_capabilities",
            "The testable capability list contains a withdrawn action.",
        )
    if isinstance(testable_capabilities, list):
        testable_capabilities = [
            capability_id for capability_id in testable_capabilities
            if capability_id not in MORTAL_SHELL_2_RETIRED_CAPABILITY_IDS
        ]
    if testable_capabilities is not None:
        if (
            payload["runtime_mode"] != "live"
            or not isinstance(testable_capabilities, list)
            or len(testable_capabilities) > MAX_VERIFIED_CAPABILITIES
            or any(
                not isinstance(capability_id, str)
                or not _VERIFIED_CAPABILITY_RE.fullmatch(capability_id)
                or capability_id not in MORTAL_SHELL_2_HEARTBEAT_CAPABILITY_IDS
                for capability_id in testable_capabilities
            )
            or len(set(testable_capabilities)) != len(testable_capabilities)
        ):
            raise QuestLinkServiceError(
                "invalid_testable_capabilities",
                "The testable capability list is invalid.",
            )
        testable_capabilities = sorted(testable_capabilities)
    # Live desktop releases report their internal adapter build label here,
    # while tickets bind to the stable public capability contract. The exact
    # signed game/build/adapter/runtime tuple above is the trust boundary;
    # normalize the live build label to the canonical Second Wind contract for
    # delivery instead of conflating two independent version identifiers.
    validated = {
        **payload,
        "adapter_version": expected_adapter_version,
    }
    if life_state is not None:
        validated["life_state"] = life_state
    if verified_capabilities is not None:
        # Before r24.9, verified_capabilities carried the combined test roster.
        # Preserve that roster as the compatibility fallback, but never let it
        # promote an unvalidated binding into Production economy.
        validated["testable_capabilities"] = (
            testable_capabilities
            if testable_capabilities is not None
            else verified_capabilities
        )
        validated["verified_capabilities"] = (
            sorted(
                set(verified_capabilities)
                & MORTAL_SHELL_2_VALIDATED_CAPABILITY_IDS
            )
            if payload["runtime_mode"] == "live"
            else verified_capabilities
        )
    return validated


def _validated_revoke_payload(payload, *, authenticated_device_id):
    required = {"protocol_version", "client_version", "device_id"}
    if set(payload) != required:
        raise QuestLinkServiceError(
            "invalid_request_fields", "The revoke request fields are invalid."
        )
    if payload["protocol_version"] != 1:
        raise QuestLinkServiceError(
            "unsupported_protocol", "The QuestLink protocol is unsupported.", 409
        )
    if payload["client_version"] != QUESTLINK_CLIENT_VERSION:
        raise QuestLinkServiceError(
            "unsupported_client_version", "This QuestLink version is unsupported.", 409
        )
    try:
        supplied_device_id = validate_device_id(payload["device_id"])
    except QuestLinkValidationError as exc:
        raise QuestLinkServiceError(exc.code, exc.message, 409) from exc
    if supplied_device_id != authenticated_device_id:
        raise QuestLinkServiceError(
            "device_binding_mismatch",
            "The revoke request is bound to a different device.",
            409,
        )
    return payload


@csrf_exempt
@ratelimit(key="ip", rate="90/m", block=False)
@require_http_methods(["POST"])
def api_questlink_ticket_next(request):
    """Deliver at most one unexpired, signed ticket to its bound device."""
    if getattr(request, "limited", False):
        return _error("rate_limited", "Try again later.", 429)
    try:
        payload = _json_body(request)
        now = int(time.time())
        with get_db_session() as db:
            device = authenticate_device_request(db, request, now=now)
            runtime = _validated_runtime(payload)
            db.execute(text(
                "UPDATE web_questlink_devices SET last_runtime_at=:now, "
                "last_runtime_mode=:runtime_mode, last_game_build=:game_build, "
                "last_adapter_version=:adapter_version, "
                "last_verified_capabilities_json=:verified_capabilities, "
                "last_testable_capabilities_json=:testable_capabilities, "
                "last_life_state_json=:life_state "
                "WHERE id=:device_id"
            ), {
                "now": now,
                "runtime_mode": runtime["runtime_mode"],
                "game_build": runtime["game_build"],
                "adapter_version": runtime["adapter_version"],
                "verified_capabilities": (
                    canonical_json(runtime["verified_capabilities"])
                    if "verified_capabilities" in runtime else "[]"
                ),
                "testable_capabilities": (
                    canonical_json(runtime["testable_capabilities"])
                    if "testable_capabilities" in runtime else "[]"
                ),
                "life_state": (
                    canonical_json(runtime["life_state"])
                    if "life_state" in runtime else None
                ),
                "device_id": device["id"],
            })
            expire_and_refund_tickets(
                db, device_record_id=device["id"], now=now
            )
            current_game_state = (
                runtime.get("life_state", {}).get("game_state")
                if isinstance(runtime.get("life_state"), dict)
                else None
            )
            if current_game_state and current_game_state not in {
                "playing", "severed",
            }:
                response = HttpResponse(status=204)
                return _headers(response)
            ticket = db.execute(text(
                "SELECT id, capability_id, required_capability_tier, ticket_json "
                "FROM web_questlink_tickets "
                "WHERE device_record_id=:device_id "
                "AND status IN ('queued','delivered') "
                "AND required_runtime_mode=:runtime_mode "
                "AND required_adapter_version=:adapter_version "
                "AND expires_at>=:now ORDER BY queued_at, id LIMIT 1 FOR UPDATE"
            ), {
                "device_id": device["id"], "now": now,
                "runtime_mode": runtime["runtime_mode"],
                "adapter_version": runtime["adapter_version"],
            }).mappings().first()
            if not ticket:
                response = HttpResponse(status=204)
                return _headers(response)
            roster_field = (
                "testable_capabilities"
                if ticket["required_capability_tier"] == "testable"
                else "verified_capabilities"
            )
            advertised = set(runtime.get(roster_field, []))
            if (
                ticket["capability_id"] not in advertised
                or ticket["capability_id"] not in MORTAL_SHELL_2_LIVE_TEST_CAPABILITY_IDS
            ):
                response = HttpResponse(status=204)
                return _headers(response)
            db.execute(text(
                "UPDATE web_questlink_tickets SET status='delivered', "
                "delivered_at=:now WHERE id=:ticket_id AND status='queued'"
            ), {"now": now, "ticket_id": ticket["id"]})
            document = json.loads(ticket["ticket_json"])
        return _ticket_delivery(document)
    except (QuestLinkServiceError, QuestLinkEconomyError) as exc:
        return _error(exc.code, exc.message, exc.status)
    except (QuestLinkValidationError, ValueError, TypeError) as exc:
        code = getattr(exc, "code", "invalid_ticket")
        message = getattr(exc, "message", "The queued ticket is invalid.")
        return _error(code, message, 400)


def _validate_live_health_result(capability_id, result, ticket_parameters):
    required = set(
        MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS[capability_id][
            "receipt_result_exact_fields"
        ]
    )
    if not isinstance(result, dict) or set(result) != required:
        raise QuestLinkServiceError(
            "invalid_live_result",
            "The health action is missing its exact readback proof.",
        )
    values = {}
    for key in required:
        value = result[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise QuestLinkServiceError(
                "invalid_live_result", "Health readback values must be numeric."
            )
        value = float(value)
        if not math.isfinite(value):
            raise QuestLinkServiceError(
                "invalid_live_result", "Health readback values must be finite."
            )
        values[key] = value
    before = values["health_before"]
    after = values["health_after"]
    maximum = values["maximum_health"]
    restored = values["health_restored"]
    if (
        not isinstance(ticket_parameters, dict)
        or set(ticket_parameters) != {"health_percent"}
        or type(ticket_parameters["health_percent"]) is not int
    ):
        raise QuestLinkServiceError(
            "invalid_live_result", "The health proof does not match its ticket.", 409,
        )
    percent = ticket_parameters["health_percent"]
    expected_after = min(maximum, before + (maximum * percent / 100.0))
    if (
        maximum <= 0 or before < 0 or before > maximum
        or after < before or after > maximum
        or abs(after - expected_after) > 0.001
        or abs(restored - (after - before)) > 0.001
    ):
        raise QuestLinkServiceError(
            "invalid_live_result",
            "The health action did not prove its exact ticketed percentage heal.",
            409,
        )


def _validate_live_shell_last_stand_result(result, ticket_parameters):
    expected_duration = (
        ticket_parameters.get("duration_seconds")
        if isinstance(ticket_parameters, dict) else None
    )
    allowed_durations = _MS2_SHELL_LAST_STAND_RECEIPT["parameters"][
        "duration_seconds"
    ]
    required = set(_MS2_SHELL_LAST_STAND_RECEIPT["result_fields"])
    expires_at = result.get("expires_at") if isinstance(result, dict) else None
    if (
        set(ticket_parameters or {}) != {"duration_seconds"}
        or expected_duration not in allowed_durations
        or not isinstance(result, dict)
        or set(result) != required
        or result["capability_id"] != "ms2.shell_last_stand"
        or result["duration_seconds"] != expected_duration
        or type(result["effect_count"]) is not int
        or result["effect_count"] != 1
        or type(result["effect_level"]) is not int
        or result["effect_level"] != 0
        or isinstance(expires_at, bool)
        or not isinstance(expires_at, (int, float))
        or not math.isfinite(float(expires_at))
        or float(expires_at) <= 0
        or type(result["min_shell_health_before"]) not in {int, float}
        or float(result["min_shell_health_before"]) != 0
        or type(result["min_shell_health_after"]) not in {int, float}
        or float(result["min_shell_health_after"]) != 1
        or result["native_effects"] != ["GE_PreventShellDeath"]
        or result["native_path"]
        != "BP_InteractionInfinitySealPrologue.PreventShellDeath"
        or result["state_prevent_shell_death_before"] is not False
        or result["state_prevent_shell_death_after"] is not True
    ):
        raise QuestLinkServiceError(
            "invalid_live_result",
            "Shell's Last Stand did not prove the exact native prevention effect.",
            409,
        )


def _validate_live_native_action_result(capability_id, result, ticket_parameters):
    contract = MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS[capability_id]
    if not isinstance(result, dict):
        raise QuestLinkServiceError(
            "invalid_live_result", "The native action proof does not match its ticket.", 409,
        )
    if capability_id == "ms2.bottomless_resolve":
        required = set(contract["receipt_result_exact_fields"])
        if set(result) != required:
            raise QuestLinkServiceError(
                "invalid_live_result", "Bottomless Resolve is missing its exact resource proof.", 409,
            )
        for field in ("resolve_before", "resolve_after", "maximum_resolve", "active_until"):
            value = result[field]
            if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
                raise QuestLinkServiceError(
                    "invalid_live_result", "Bottomless Resolve resource values must be finite.", 409,
                )
        before = float(result["resolve_before"])
        after = float(result["resolve_after"])
        maximum = float(result["maximum_resolve"])
        if (
            result["duration_seconds"] != 6 or maximum <= 0
            or before < 0 or before > maximum or abs(after - maximum) > 0.001
            or float(result["active_until"]) <= 0
        ):
            raise QuestLinkServiceError(
                "invalid_live_result", "Bottomless Resolve did not prove a bounded six-second fill.", 409,
            )
        return

    required = set(contract["receipt_result_exact_fields"])
    magnitude = result.get("magnitude_percent")
    if (
        set(result) != required
        or result["capability_id"] != capability_id
        or not isinstance(ticket_parameters, dict)
        or result["duration_seconds"] != ticket_parameters.get("duration_seconds")
        or isinstance(result["expires_at"], bool)
        or not isinstance(result["expires_at"], (int, float))
        or not math.isfinite(float(result["expires_at"]))
        or float(result["expires_at"]) <= 0
        or isinstance(result["effect_count"], bool)
        or not isinstance(result["effect_count"], int)
        or result["effect_count"] < 1
        or not isinstance(result["native_effects"], list)
        or result["effect_count"] != len(result["native_effects"])
        or any(
            not isinstance(effect, str) or not effect or len(effect) > 120
            for effect in result["native_effects"]
        )
        or isinstance(magnitude, bool)
        or not isinstance(magnitude, (int, float))
        or not math.isfinite(float(magnitude))
    ):
        raise QuestLinkServiceError(
            "invalid_live_result", "The native action did not prove its exact tracked effects.", 409,
        )
    if capability_id == "ms2.frost_infusion":
        frost = _MS2_R26_3_SITE_DELTA["actions"][capability_id]
        if (
            set(ticket_parameters) != {"element", "duration_seconds"}
            or ticket_parameters["element"] != "frost"
            or result["effect_count"] != 3
            or result["native_effects"] != frost["native_effects"]
            or magnitude != frost["native_lifetime"]["connected_melee_strikes"]
        ):
            raise QuestLinkServiceError(
                "invalid_live_result",
                "Martyr's Edge did not prove the exact four-strike Warden's Stone effect.",
                409,
            )


def _validate_live_tarstone_infusion_result(
    capability_id, result, ticket_parameters,
):
    contract = MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS[capability_id]
    proof = _MS2_TARSTONE_INFUSION_PROOFS.get(capability_id)
    if proof is None or not isinstance(result, dict):
        raise QuestLinkServiceError(
            "invalid_live_result",
            "The Tarstone infusion proof does not match its ticket.",
            409,
        )
    family, element, critical_only, tarstone, resolve_cost, uses, unit, effect = proof
    ticket_element = "bleed" if element == "bloodcurse" else element
    ability = (
        "GA_Melee_InflictElemental"
        if family == "melee" else "GA_Sidearm_InflictElemental"
    )
    unlock = "GE_Unlock_WeaponBuff" if family == "melee" else "GE_Unlock_SidearmBuff"
    expected_effects = [effect, unlock, ability]
    expires_at = result.get("expires_at")
    if (
        set(result) != set(contract["receipt_result_exact_fields"])
        or set(ticket_parameters or {}) != {"element", "duration_seconds"}
        or ticket_parameters["element"] != ticket_element
        or result.get("capability_id") != capability_id
        or result.get("critical_hits_only") is not critical_only
        or result.get("duration_seconds") != ticket_parameters["duration_seconds"]
        or result.get("element") != element
        or isinstance(expires_at, bool)
        or not isinstance(expires_at, (int, float))
        or not math.isfinite(float(expires_at))
        or float(expires_at) <= 0
        or result.get("family") != family
        or result.get("level") != 1
        or result.get("native_effects") != expected_effects
        or result.get("resolve_cost_bypassed") != resolve_cost
        or result.get("tarstone_name") != tarstone
        or result.get("use_unit") != unit
        or result.get("uses") != uses
    ):
        raise QuestLinkServiceError(
            "invalid_live_result",
            "The Tarstone infusion did not prove its exact native level-one path.",
            409,
        )


def _validate_live_instant_effect_result(capability_id, result):
    required = set(
        MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS[capability_id][
            "receipt_result_exact_fields"
        ]
    )
    if (
        not isinstance(result, dict)
        or set(result) != required
        or result.get("capability_id") != capability_id
        or isinstance(result.get("effect_count"), bool)
        or not isinstance(result.get("effect_count"), int)
        or result["effect_count"] < 1
        or not isinstance(result.get("native_effects"), list)
        or result["effect_count"] != len(result["native_effects"])
        or any(
            not isinstance(effect, str) or not effect or len(effect) > 120
            for effect in result["native_effects"]
        )
    ):
        raise QuestLinkServiceError(
            "invalid_live_result",
            "The instant action did not prove its exact native effect.",
            409,
        )


def _validate_live_resource_result(capability_id, result):
    required = set(
        MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS[capability_id][
            "receipt_result_exact_fields"
        ]
    )
    if not isinstance(result, dict) or set(result) != required:
        raise QuestLinkServiceError(
            "invalid_live_result", "The resource action is missing its exact readback proof.", 409,
        )
    values = {}
    for field in ("maximum", "resource_after", "resource_before", "resource_changed"):
        value = result[field]
        if (
            isinstance(value, bool)
            or not isinstance(value, (int, float))
            or not math.isfinite(float(value))
        ):
            raise QuestLinkServiceError(
                "invalid_live_result", "Resource readback values must be finite.", 409,
            )
        values[field] = float(value)
    maximum = values["maximum"]
    before = values["resource_before"]
    after = values["resource_after"]
    changed = values["resource_changed"]
    if (
        result["capability_id"] != capability_id
        or maximum <= 0
        or before < 0
        or after < 0
        or before > maximum + 0.001
        or after > maximum + 0.001
        or abs(changed - (after - before)) > 0.001
        or (
            capability_id == "ms2.resolve_drain" and after > before
        )
        or (
            capability_id != "ms2.resolve_drain" and after < before
        )
    ):
        raise QuestLinkServiceError(
            "invalid_live_result", "The resource action did not prove its bounded change.", 409,
        )


def _validate_live_recover_lost_gloom_result(result, ticket_parameters):
    required = set(
        MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS["ms2.recover_lost_gloom"][
            "receipt_result_exact_fields"
        ]
    )
    if (
        ticket_parameters != {"loss_scope": "most_recent_death"}
        or not isinstance(result, dict)
        or set(result) != required
        or result.get("loss_scope") != "most_recent_death"
    ):
        raise QuestLinkServiceError(
            "invalid_live_result",
            "Call Back the Gloom is missing its exact one-shot recovery proof.",
            409,
        )
    for field in ("gloom_before", "gloom_after", "gloom_restored"):
        value = result[field]
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise QuestLinkServiceError(
                "invalid_live_result",
                "Recovered Gloom values must be non-negative integers.",
                409,
            )
    if (
        result["gloom_restored"] <= 0
        or result["gloom_after"]
        != result["gloom_before"] + result["gloom_restored"]
    ):
        raise QuestLinkServiceError(
            "invalid_live_result",
            "Call Back the Gloom did not prove the recorded loss was restored.",
            409,
        )


def _validate_live_shell_ability_refresh_result(result, ticket_parameters):
    required = set(
        MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS["ms2.shell_ability_refresh"][
            "receipt_result_exact_fields"
        ]
    )
    before = result.get("cooldown_count_before") if isinstance(result, dict) else None
    after = result.get("cooldown_count_after") if isinstance(result, dict) else None
    if (
        ticket_parameters != {"ability": "equipped_primary"}
        or not isinstance(result, dict)
        or set(result) != required
        or result.get("ability") != "equipped_primary"
        or result.get("native_effect") != "GE_ActiveShellAbilityCooldown"
        or isinstance(before, bool)
        or not isinstance(before, int)
        or before <= 0
        or isinstance(after, bool)
        or not isinstance(after, int)
        or after != 0
    ):
        raise QuestLinkServiceError(
            "invalid_live_result",
            "Awaken the Shell did not prove the equipped Shell cooldown was cleared.",
            409,
        )


def _validate_live_life_state_result(capability_id, result, ticket_parameters):
    if ticket_parameters != {} or not isinstance(result, dict):
        raise QuestLinkServiceError(
            "invalid_live_result", "The life-state proof does not match its empty-parameter ticket.", 409,
        )
    if capability_id == "ms2.shell_eject":
        expected = {
            "shell_severed_before": False,
            "shell_severed_after": True,
            "activation_accepted": True,
            "player_dead": False,
        }
        if result != expected:
            raise QuestLinkServiceError(
                "invalid_live_result", "Shell Eject did not prove a living player was severed from the Shell.", 409,
            )
        return
    required = set(_MS2_INSTANT_FATE_RECEIPT["exact_result_fields"])
    invariants = _MS2_INSTANT_FATE_RECEIPT["applied_invariants"]
    if not isinstance(result, dict) or set(result) != required:
        raise QuestLinkServiceError(
            "invalid_live_result",
            "Instant Fate did not provide the exact corrected native-death proof.",
            409,
        )
    before = result["health_before"]
    after = result["health_after"]
    if (
        result["activation_accepted"] is not invariants["activation_accepted"]
        or result["death_event"] != invariants["death_event"]
        or result["death_state_before"] is not invariants["death_state_before"]
        or result["death_state_after"] is not invariants["death_state_after"]
        or result["is_dead_or_dying"] is not invariants["is_dead_or_dying"]
        or not isinstance(result["shell_severed_before"], bool)
        or isinstance(before, bool)
        or not isinstance(before, (int, float))
        or not math.isfinite(float(before))
        or float(before) <= invariants["health_before_minimum_exclusive"]
        or isinstance(after, bool)
        or not isinstance(after, (int, float))
        or not math.isfinite(float(after))
        or float(after) < invariants["health_after_minimum"]
        or float(after) > float(before)
    ):
        raise QuestLinkServiceError(
            "invalid_live_result",
            "Instant Fate did not prove the corrected Event.Death.Instant transition.",
            409,
        )


def _validate_live_gloom_result(capability_id, result, ticket_parameters):
    definition = _MS2_GLOOM_RECEIPT_RESULTS[capability_id]
    required = set(definition["exact_fields"])
    if not isinstance(result, dict) or set(result) != required:
        raise QuestLinkServiceError(
            "invalid_live_result",
            "The Gloom action is missing its exact inventory readback proof.",
            409,
        )
    integer_fields = {
        field for field, value_type in definition["types"].items()
        if value_type == "integer"
    }
    if any(
        isinstance(result[field], bool) or not isinstance(result[field], int)
        for field in integer_fields
    ):
        raise QuestLinkServiceError(
            "invalid_live_result",
            "Gloom inventory values must be non-negative integers.",
            409,
        )
    if any(result[field] < 0 for field in integer_fields):
        raise QuestLinkServiceError(
            "invalid_live_result",
            "Gloom inventory values must be non-negative integers.",
            409,
        )
    before = result["gloom_before"]
    after = result["gloom_after"]
    removed = result["gloom_removed"]
    if before < 1:
        raise QuestLinkServiceError(
            "invalid_live_result", "The Gloom action requires a positive before value.", 409,
        )
    if capability_id == "ms2.gloom_tax":
        percent = result["current_gloom_percent"]
        allowed = definition["validation"]["current_gloom_percent_allowed"]
        if (
            not isinstance(ticket_parameters, dict)
            or set(ticket_parameters) != {"current_gloom_percent"}
            or percent not in allowed
            or ticket_parameters["current_gloom_percent"] != percent
            or result["rounding"] != definition["validation"]["rounding_exact"]
            or removed != (before * percent) // 100
            or removed < 1
            or after != before - removed
        ):
            raise QuestLinkServiceError(
                "invalid_live_result",
                "Gloom Tax did not prove the exact ticketed floor-rounded removal.",
                409,
            )
        return
    if (
        ticket_parameters != {}
        or after != definition["validation"]["gloom_after_exact"]
        or removed != before
    ):
        raise QuestLinkServiceError(
            "invalid_live_result",
            "Devour All Gloom did not prove complete native Gloom removal.",
            409,
        )


def _validate_live_settings_result(capability_id, result, ticket_parameters):
    definition = SETTINGS_BY_ID[capability_id]
    required = {
        "capability_id", "duration_seconds", "expires_at", "lease_id",
        "setting_group", "previous_values", "applied_values", "restore_values",
    }
    if not isinstance(result, dict) or set(result) != required:
        raise QuestLinkServiceError(
            "invalid_live_result",
            "The settings action is missing its exact lease proof.",
        )
    if (
        result["capability_id"] != capability_id
        or not isinstance(ticket_parameters, dict)
        or set(ticket_parameters) != {"duration_seconds"}
        or result["duration_seconds"] != ticket_parameters["duration_seconds"]
        or result["duration_seconds"] not in definition["allowed_durations"]
        or result["setting_group"] != definition["setting_group"]
        or not isinstance(result["lease_id"], str)
        or not re.fullmatch(r"[a-f0-9]{16,64}", result["lease_id"])
        or isinstance(result["expires_at"], bool)
        or not isinstance(result["expires_at"], (int, float))
        or not math.isfinite(float(result["expires_at"]))
        or float(result["expires_at"]) <= 0
    ):
        raise QuestLinkServiceError(
            "invalid_live_result",
            "The settings action did not prove its exact native lease.",
            409,
        )
    keys = set(definition["setting_keys"])
    for field in ("previous_values", "applied_values", "restore_values"):
        if not isinstance(result[field], dict) or set(result[field]) != keys:
            raise QuestLinkServiceError(
                "invalid_live_result", "The settings lease keys do not match.", 409,
            )
    if result["restore_values"] != result["previous_values"]:
        raise QuestLinkServiceError(
            "invalid_live_result", "The settings lease cannot restore its prior values.", 409,
        )
    for key, allowed in definition["allowed_applied_values"].items():
        applied = result["applied_values"].get(key)
        if not any(type(applied) is type(value) and applied == value for value in allowed):
            raise QuestLinkServiceError(
                "invalid_live_result", "The settings lease applied an unapproved value.", 409,
            )


def _validate_receipt(receipt, ticket, device, *, terminal_refund=False):
    required = {
        "schema_version", "ticket_id", "idempotency_key", "capability_id",
        "outcome", "code", "executed_at", "safe_state_evidence", "result",
        "signature",
    }
    if not isinstance(receipt, dict):
        raise QuestLinkServiceError(
            "invalid_receipt_type", "The execution receipt must be an object."
        )
    missing = sorted(required.difference(receipt))
    if missing:
        raise QuestLinkServiceError(
            "invalid_receipt_fields",
            "The execution receipt is missing required fields: "
            + ", ".join(missing),
        )
    if receipt["schema_version"] != 1:
        raise QuestLinkServiceError(
            "unsupported_receipt_schema",
            "The execution receipt schema version is unsupported.",
            409,
        )
    if receipt["outcome"] not in {"applied", "rejected", "indeterminate"}:
        raise QuestLinkServiceError(
            "invalid_receipt_outcome", "The receipt outcome is invalid."
        )
    result_code = str(receipt.get("code") or "")
    if (
        not result_code
        or len(result_code) > 60
        or not all(char.isalnum() or char in "_.-" for char in result_code)
    ):
        raise QuestLinkServiceError(
            "invalid_receipt_code", "The receipt result code is invalid."
        )
    if not isinstance(receipt["executed_at"], int) or isinstance(
        receipt["executed_at"], bool
    ):
        raise QuestLinkServiceError(
            "invalid_receipt_timestamp", "The receipt timestamp is invalid."
        )
    expected = {
        "ticket_id": ticket["ticket_id"],
        "idempotency_key": ticket["idempotency_key"],
        "capability_id": ticket["capability_id"],
    }
    if any(receipt.get(key) != value for key, value in expected.items()):
        raise QuestLinkServiceError(
            "receipt_binding_mismatch", "The receipt binding failed.", 409
        )
    # A manually reconciled terminal refund is already financially final and
    # cannot trigger execution or a charge. After signature and exact ticket
    # binding succeed, acknowledge the client's immutable historical receipt
    # without requiring it to rewrite old runtime evidence.
    if terminal_refund:
        return
    evidence = receipt.get("safe_state_evidence")
    if not isinstance(evidence, dict):
        raise QuestLinkServiceError(
            "invalid_safe_state_evidence", "Safe-state evidence is required."
        )
    if receipt["outcome"] == "applied":
        bindings = {
            "game_id": MORTAL_SHELL_2_GAME_ID,
            "game_build": MORTAL_SHELL_2_PILOT_RUNTIME_TARGET["steam_build_id"],
            "adapter_id": MORTAL_SHELL_2_ADAPTER_ID,
        }
        if any(evidence.get(key) != value for key, value in bindings.items()):
            raise QuestLinkServiceError(
                "receipt_runtime_binding_mismatch",
                "The applied receipt runtime binding failed.",
                409,
            )
        # Ticket delivery already requires this same signed device to poll with
        # the ticket's exact runtime mode and adapter version. The adapter's
        # optional internal build label in safe-state evidence is informational
        # and can be absent or differ from the public protocol version.
        if (
            evidence.get("single_player") is not True
            or evidence.get("offline") is not True
            or evidence.get("emergency_stopped") is not False
        ):
            raise QuestLinkServiceError(
                "unsafe_applied_receipt",
                "An applied receipt must prove the safe single-player state.",
                409,
            )
    if not isinstance(receipt.get("result"), dict):
        raise QuestLinkServiceError(
            "invalid_receipt_result", "The receipt result must be an object."
        )
    capability_id = ticket["capability_id"]
    action_contract = MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS.get(capability_id)
    if action_contract is None:
        raise QuestLinkServiceError(
            "capability_not_allowed", "The receipt capability is not in the full live contract.", 409,
        )
    if receipt["outcome"] == "applied" and result_code != "ok":
        raise QuestLinkServiceError(
            "invalid_applied_receipt",
            "Only an applied receipt with code ok can settle successfully.",
            409,
        )
    if ticket["required_runtime_mode"] == "live":
        if capability_id not in MORTAL_SHELL_2_PRODUCTION_CAPABILITY_IDS:
            raise QuestLinkServiceError(
                "capability_not_allowed",
                "That capability is not enabled for live Mortal Shell II execution.",
                409,
            )
        if receipt["outcome"] == "applied":
            receipt_contract = action_contract["receipt_contract"]
            if receipt_contract == "health":
                _validate_live_health_result(
                    capability_id, receipt["result"], ticket.get("parameters"),
                )
            elif receipt_contract in {"shell_eject", "instant_fate"}:
                _validate_live_life_state_result(
                    capability_id, receipt["result"], ticket.get("parameters"),
                )
            elif receipt_contract in {"gloom_tax", "gloom_annihilation"}:
                _validate_live_gloom_result(
                    capability_id, receipt["result"], ticket.get("parameters"),
                )
            elif receipt_contract == "last_stand":
                _validate_live_shell_last_stand_result(
                    receipt["result"], ticket.get("parameters"),
                )
            elif receipt_contract in {"bottomless_resolve", "timed_effect"}:
                _validate_live_native_action_result(
                    capability_id, receipt["result"], ticket.get("parameters"),
                )
            elif receipt_contract == "tarstone_infusion":
                _validate_live_tarstone_infusion_result(
                    capability_id, receipt["result"], ticket.get("parameters"),
                )
            elif receipt_contract == "instant_effect":
                _validate_live_instant_effect_result(
                    capability_id, receipt["result"],
                )
            elif receipt_contract == "resource":
                _validate_live_resource_result(
                    capability_id, receipt["result"],
                )
            elif receipt_contract == "recover_lost_gloom":
                _validate_live_recover_lost_gloom_result(
                    receipt["result"], ticket.get("parameters"),
                )
            elif receipt_contract == "shell_ability_refresh":
                _validate_live_shell_ability_refresh_result(
                    receipt["result"], ticket.get("parameters"),
                )
            elif receipt_contract == "settings_lease":
                _validate_live_settings_result(
                    capability_id, receipt["result"], ticket.get("parameters"),
                )
            else:
                raise QuestLinkServiceError(
                    "receipt_contract_pending",
                    "This action does not have an applied receipt contract.",
                    409,
                )


def _record_receipt_failure(db, ticket, error, now):
    """Count a signed receipt failure and terminally refund on attempt five."""
    attempts = int(ticket.get("receipt_failure_count") or 0) + 1
    error_code = str(error.code or "receipt_failed")[:60]
    if attempts < MAX_RECEIPT_FAILURES:
        db.execute(text(
            "UPDATE web_questlink_tickets SET receipt_failure_count=:attempts, "
            "last_receipt_error=:error WHERE id=:ticket_id"
        ), {
            "attempts": attempts, "error": error_code,
            "ticket_id": ticket["id"],
        })
        return {
            "terminal": False, "attempts": attempts,
            "max_attempts": MAX_RECEIPT_FAILURES,
        }

    settlement = settle_ticket_receipt(
        db,
        ticket=ticket,
        receipt={"outcome": "indeterminate", "code": "receipt_retry_exhausted"},
        now=now,
    )
    db.execute(text(
        "UPDATE web_questlink_tickets SET status='indeterminate', "
        "settlement_status=:settlement, receipt_failure_count=:attempts, "
        "last_receipt_error=:error, completed_at=:now WHERE id=:ticket_id"
    ), {
        "settlement": settlement["status"], "attempts": attempts,
        "error": error_code, "now": now, "ticket_id": ticket["id"],
    })
    return {
        "terminal": True, "attempts": attempts,
        "max_attempts": MAX_RECEIPT_FAILURES,
        "settlement": settlement["status"],
        "hero_points_refunded": settlement["hero_points_refunded"],
    }


def _terminal_receipt_acknowledgement(ticket):
    """Return the immutable success ACK for an already-final ticket."""
    if (
        ticket.get("status") not in {"reconciled", "indeterminate"}
        or ticket.get("settlement_status") not in {"refunded", "unreserved"}
    ):
        return None
    return {
        "duplicate": True,
        "settlement": ticket["settlement_status"],
        "reconciled": True,
        "terminal": True,
        "code": ticket.get("last_receipt_error")
        or "invalid_runtime_evidence",
    }


@csrf_exempt
@ratelimit(key="ip", rate="120/m", block=False)
@require_http_methods(["POST"])
def api_questlink_receipts(request):
    """Accept one signed, device-bound receipt idempotently."""
    if getattr(request, "limited", False):
        return _error("rate_limited", "Try again later.", 429)
    try:
        payload = _json_body(request)
        if set(payload) != {"receipt"}:
            raise QuestLinkServiceError(
                "invalid_request_fields", "The receipt request fields are invalid."
            )
        receipt = payload["receipt"]
        now = int(time.time())
        with get_db_session() as db:
            device = authenticate_device_request(db, request, now=now)
            try:
                verify_execution_receipt(receipt, device["signing_secret"])
            except QuestLinkValidationError as exc:
                raise QuestLinkServiceError(exc.code, exc.message, 401) from exc
            ticket_row = db.execute(text(
                "SELECT id, ticket_id, idempotency_key, capability_id, status, "
                "user_id, hero_points_reserved, settlement_status, ticket_json, "
                "required_runtime_mode, required_adapter_version, "
                "receipt_failure_count, last_receipt_error, "
                "delivered_at, expires_at "
                "FROM web_questlink_tickets WHERE ticket_id=:ticket_id "
                "AND device_record_id=:device_id LIMIT 1 FOR UPDATE"
            ), {
                "ticket_id": str(receipt.get("ticket_id") or "")[:100],
                "device_id": device["id"],
            }).mappings().first()
            if not ticket_row:
                raise QuestLinkServiceError(
                    "ticket_not_found", "The receipt ticket was not found.", 404
                )
            ticket = dict(ticket_row)
            try:
                ticket_document = json.loads(ticket["ticket_json"])
            except (TypeError, ValueError) as exc:
                raise QuestLinkServiceError(
                    "invalid_ticket", "The stored ticket is invalid.", 500
                ) from exc
            ticket["viewer_display_name"] = str(
                ticket_document.get("viewer_display_name") or "Viewer"
            )[:80]
            ticket["parameters"] = ticket_document.get("parameters")
            terminal_ack = _terminal_receipt_acknowledgement(ticket)
            terminal_refund = terminal_ack is not None
            terminal_status = ticket["status"] if terminal_refund else None
            try:
                _validate_receipt(
                    receipt, ticket, device, terminal_refund=terminal_refund,
                )
                if not terminal_refund and (
                    not ticket["delivered_at"]
                    or receipt["executed_at"] < int(ticket["delivered_at"]) - 30
                    or receipt["executed_at"] > int(ticket["expires_at"]) + 30
                ):
                    raise QuestLinkServiceError(
                        "receipt_time_invalid",
                        "The receipt execution time is outside the ticket window.",
                        409,
                    )
                if terminal_refund:
                    return _success(terminal_ack)
            except QuestLinkServiceError as exc:
                failure = _record_receipt_failure(db, ticket, exc, now)
                if failure["terminal"]:
                    return _success({
                        "duplicate": False,
                        "settlement": failure["settlement"],
                        "hero_points_refunded": failure["hero_points_refunded"],
                        "reconciled": True,
                        "terminal": True,
                        "code": "receipt_retry_exhausted",
                        "attempts": failure["attempts"],
                        "max_attempts": failure["max_attempts"],
                    })
                response = _headers(JsonResponse({
                    "ok": False,
                    "error": str(exc.code),
                    "message": str(exc.message),
                    "retryable": True,
                    "attempts": failure["attempts"],
                    "max_attempts": failure["max_attempts"],
                }, status=exc.status))
                response["X-QuestLink-Attempt"] = str(failure["attempts"])
                response["X-QuestLink-Max-Attempts"] = str(
                    failure["max_attempts"]
                )
                return response
            receipt_json = canonical_json(receipt)
            receipt_hash = hashlib.sha256(receipt_json.encode("utf-8")).hexdigest()
            prior = db.execute(text(
                "SELECT receipt_hash FROM web_questlink_receipts "
                "WHERE ticket_id=:ticket_id LIMIT 1 FOR UPDATE"
            ), {"ticket_id": ticket["ticket_id"]}).fetchone()
            if prior:
                if prior[0] != receipt_hash:
                    raise QuestLinkServiceError(
                        "receipt_collision",
                        "A different receipt already exists for this ticket.",
                        409,
                    )
                settlement_status = ticket_settlement_status(
                    db, ticket["id"], ticket["settlement_status"]
                )
                manually_reconciled = (
                    ticket["status"] in {"reconciled", "indeterminate"}
                    and settlement_status == "refunded"
                )
                return _success({
                    "duplicate": True,
                    "settlement": settlement_status,
                    "reconciled": manually_reconciled,
                    "terminal": manually_reconciled,
                    "code": (
                        "invalid_runtime_evidence"
                        if manually_reconciled else "ok"
                    ),
                })
            db.execute(text(
                "INSERT INTO web_questlink_receipts "
                "(ticket_record_id, ticket_id, device_record_id, "
                "idempotency_key, capability_id, outcome, result_code, "
                "receipt_hash, receipt_json, received_at) VALUES "
                "(:ticket_record_id, :ticket_id, :device_id, :idempotency_key, "
                ":capability_id, :outcome, :result_code, :receipt_hash, "
                ":receipt_json, :received_at)"
            ), {
                "ticket_record_id": ticket["id"],
                "ticket_id": ticket["ticket_id"],
                "device_id": device["id"],
                "idempotency_key": ticket["idempotency_key"],
                "capability_id": ticket["capability_id"],
                "outcome": receipt["outcome"],
                "result_code": str(receipt["code"] or "")[:60],
                "receipt_hash": receipt_hash,
                "receipt_json": receipt_json,
                "received_at": now,
            })
            db.execute(text(
                "UPDATE web_questlink_tickets SET status=:status, "
                "completed_at=:now WHERE id=:ticket_id"
            ), {
                "status": receipt["outcome"],
                "now": now,
                "ticket_id": ticket["id"],
            })
            settlement = settle_ticket_receipt(
                db, ticket=ticket, receipt=receipt, now=now
            )
            if settlement.get("reconciled"):
                db.execute(text(
                    "UPDATE web_questlink_tickets SET status=:status, "
                    "settlement_status='refunded' WHERE id=:ticket_id"
                ), {
                    "status": terminal_status or "indeterminate",
                    "ticket_id": ticket["id"],
                })
        return _success({
            "duplicate": False,
            "settlement": settlement["status"],
            "hero_points_refunded": settlement["hero_points_refunded"],
            "reconciled": bool(settlement.get("reconciled")),
            "terminal": bool(settlement.get("reconciled")),
            "code": (
                "invalid_runtime_evidence"
                if settlement.get("reconciled") else "ok"
            ),
        })
    except (QuestLinkServiceError, QuestLinkEconomyError) as exc:
        return _error(exc.code, exc.message, exc.status)


@csrf_exempt
@ratelimit(key="ip", rate="10/m", block=False)
@require_http_methods(["POST"])
def api_questlink_device_revoke(request):
    """Revoke the calling device before the desktop deletes local DPAPI data."""
    if getattr(request, "limited", False):
        return _error("rate_limited", "Try again later.", 429)
    try:
        payload = _json_body(request)
        now = int(time.time())
        with get_db_session() as db:
            device = authenticate_device_request(db, request, now=now)
            _validated_revoke_payload(
                payload, authenticated_device_id=device["device_id"]
            )
            db.execute(text(
                "UPDATE web_questlink_devices SET revoked_at=:now "
                "WHERE id=:device_id AND revoked_at IS NULL"
            ), {"now": now, "device_id": device["id"]})
        return _success({"revoked": True})
    except QuestLinkServiceError as exc:
        return _error(exc.code, exc.message, exc.status)


@api_login_required
@require_http_methods(["GET"])
def api_questlink_devices(request):
    """List non-secret QuestLink device metadata for the signed-in account."""
    with get_db_session() as db:
        rows = db.execute(text(
            "SELECT device_id, device_name, client, client_version, created_at, "
            "rotated_at, last_seen_at, revoked_at FROM web_questlink_devices "
            "WHERE user_id=:uid ORDER BY created_at DESC"
        ), {"uid": request.web_user.id}).mappings().all()
    return _success({"devices": [dict(row) for row in rows]})


@api_login_required
@require_http_methods(["POST"])
def api_questlink_account_device_revoke(request, device_id):
    """Revoke one account-owned device from the QuestLog security UI."""
    try:
        from .questlink_protocol import validate_device_id

        normalized_device_id = validate_device_id(device_id)
    except QuestLinkValidationError as exc:
        return _error(exc.code, exc.message, 400)
    now = int(time.time())
    with get_db_session() as db:
        result = db.execute(text(
            "UPDATE web_questlink_devices SET revoked_at=:now "
            "WHERE user_id=:uid AND device_id=:device_id AND revoked_at IS NULL"
        ), {
            "now": now,
            "uid": request.web_user.id,
            "device_id": normalized_device_id,
        })
    if result.rowcount != 1:
        return _error("device_not_found", "An active device was not found.", 404)
    return _success({"device_id": normalized_device_id, "revoked": True})


@api_login_required
@require_http_methods(["POST"])
def api_questlink_account_devices_revoke_all(request):
    """Revoke every active QuestLink credential owned by the account."""
    now = int(time.time())
    with get_db_session() as db:
        result = db.execute(text(
            "UPDATE web_questlink_devices SET revoked_at=:now "
            "WHERE user_id=:uid AND revoked_at IS NULL"
        ), {"now": now, "uid": request.web_user.id})
    return _success({"revoked": int(result.rowcount or 0)})
