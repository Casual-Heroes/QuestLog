"""QuestLink's game-independent signed action and receipt contracts.

This module deliberately contains no transport, process, filesystem, Lua, or
game-memory access.  It is the fail-closed authority boundary that both the
local simulator and future game adapters must satisfy.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
import base64
import hashlib
import hmac
import json
import math
from pathlib import Path
import re
import time
from typing import Any, Mapping

from .ms2_settings_mayhem import SETTINGS_BY_ID
from .ms2_action_catalog import load_ms2_action_catalog


ACTION_TICKET_SCHEMA_VERSION = 1
EXECUTION_RECEIPT_SCHEMA_VERSION = 1
DEFAULT_TICKET_TTL_SECONDS = 20
MAX_TICKET_TTL_SECONDS = 60
MAX_CLOCK_SKEW_SECONDS = 5
DEVICE_REQUEST_SCHEMA = "QL1"
DEVICE_REQUEST_CLOCK_SKEW_SECONDS = 30

MORTAL_SHELL_2_GAME_ID = "mortal_shell_2"
MORTAL_SHELL_2_ADAPTER_ID = "questlog.ms2.ue4ss"
MORTAL_SHELL_2_SIMULATOR_ADAPTER_VERSION = "simulator-1"
MORTAL_SHELL_2_LIVE_ADAPTER_VERSION = "native-last-stand-1"
MORTAL_SHELL_2_WITHDRAWN_ACTIONS_PATH = (
    Path(__file__).resolve().parents[2]
    / "questlink/contracts/ms2_withdrawn_actions_v1.json"
)


def _load_ms2_withdrawn_capabilities() -> frozenset[str]:
    document = json.loads(
        MORTAL_SHELL_2_WITHDRAWN_ACTIONS_PATH.read_text(encoding="utf-8")
    )
    actions = document.get("actions")
    if (
        document.get("schema_version") != 1
        or document.get("contract_id") != "questlink.ms2.withdrawn-actions.v1"
        or document.get("game_id") != MORTAL_SHELL_2_GAME_ID
        or not isinstance(actions, list)
        or not actions
        or any(
            not isinstance(action, dict)
            or not str(action.get("capability_id") or "").startswith("ms2.")
            or action.get("status") != "withdrawn_failed"
            for action in actions
        )
    ):
        raise RuntimeError("Invalid Mortal Shell II withdrawn-action tombstone")
    capability_ids = [action["capability_id"] for action in actions]
    if len(capability_ids) != len(set(capability_ids)):
        raise RuntimeError("Duplicate Mortal Shell II withdrawn-action tombstone")
    return frozenset(capability_ids)


# Legacy desktop builds may still send retired IDs until they are upgraded.
# Withdrawn failures are rejected; compatibility-only retirements are erased.
# Neither kind may enter a catalog, entitlement, ticket, or receipt path.
MORTAL_SHELL_2_WITHDRAWN_CAPABILITY_IDS = _load_ms2_withdrawn_capabilities()
MORTAL_SHELL_2_RETIRED_CAPABILITY_IDS = frozenset({"ms2.harden_refresh"}) | (
    MORTAL_SHELL_2_WITHDRAWN_CAPABILITY_IDS
)
MORTAL_SHELL_2_SERVER_ALLOWLIST_PATH = (
    Path(__file__).resolve().parents[2]
    / "questlink/contracts/ms2_active_76_server_allowlist_v1.json"
)
MORTAL_SHELL_2_HEARTBEAT_ALLOWLIST_PATH = (
    Path(__file__).resolve().parents[2]
    / "questlink/contracts/ms2_r24_server_heartbeat_allowlist.json"
)
MORTAL_SHELL_2_CAPABILITY_TIERS_PATH = (
    Path(__file__).resolve().parents[2]
    / "questlink/contracts/ms2_capability_tiers_v1.json"
)
MORTAL_SHELL_2_FULL_LIVE_TEST_CONTRACT_PATH = (
    Path(__file__).resolve().parents[2]
    / "questlink/contracts/ms2_active_76_live_test_contract.json"
)
MORTAL_SHELL_2_SIGNED_BATCH_CONTRACT_PATH = (
    Path(__file__).resolve().parents[2]
    / "questlink/contracts/ms2_active_76_signed_batch_verification_v1.json"
)


def _load_ms2_server_allowlist():
    document = json.loads(
        MORTAL_SHELL_2_SERVER_ALLOWLIST_PATH.read_text(encoding="utf-8")
    )
    expected_metadata = {
        "schema_version": 2,
        "contract_id": "questlink.ms2.active-76-server-allowlist.v1",
        "adapter_version": MORTAL_SHELL_2_LIVE_ADAPTER_VERSION,
        "capability_count": 76,
    }
    if any(document.get(key) != value for key, value in expected_metadata.items()):
        raise RuntimeError("Invalid Mortal Shell II active server allowlist metadata")
    capabilities = document.get("capabilities")
    heartbeat = json.loads(
        MORTAL_SHELL_2_HEARTBEAT_ALLOWLIST_PATH.read_text(encoding="utf-8")
    )
    heartbeat_ids = heartbeat.get("capabilities")
    if (
        not isinstance(capabilities, dict)
        or len(capabilities) != 76
        or any(
            capability_id in MORTAL_SHELL_2_RETIRED_CAPABILITY_IDS
            for capability_id in capabilities
        )
        or any(
            not isinstance(capability_id, str)
            or not capability_id.startswith("ms2.")
            for capability_id in capabilities
        )
        or any(
            not isinstance(parameters, dict)
            or any(
                not isinstance(name, str)
                or not isinstance(allowed, list)
                or not allowed
                or len(allowed) != len({(type(value).__name__, repr(value)) for value in allowed})
                for name, allowed in parameters.items()
            )
            for parameters in capabilities.values()
        )
        or heartbeat.get("contract_id")
        != "questlink.ms2.active-76-server-heartbeat-allowlist.v1"
        or heartbeat.get("release_roster_count") != 76
        or not isinstance(heartbeat_ids, list)
        or len(heartbeat_ids) != len(set(heartbeat_ids))
        or set(heartbeat_ids) != set(capabilities)
        or any(
            capability_id in MORTAL_SHELL_2_RETIRED_CAPABILITY_IDS
            for capability_id in heartbeat_ids
        )
    ):
        raise RuntimeError("Invalid Mortal Shell II active server capability map")
    choices = {
        capability_id: {
            name: tuple(allowed) for name, allowed in parameters.items()
        }
        for capability_id, parameters in capabilities.items()
    }
    return document, choices


MORTAL_SHELL_2_SERVER_ALLOWLIST, MORTAL_SHELL_2_LIVE_PARAMETER_CHOICES = (
    _load_ms2_server_allowlist()
)
MORTAL_SHELL_2_HEARTBEAT_CAPABILITY_IDS = frozenset(
    MORTAL_SHELL_2_LIVE_PARAMETER_CHOICES
)


def _load_ms2_validated_capabilities() -> frozenset[str]:
    document = json.loads(
        MORTAL_SHELL_2_CAPABILITY_TIERS_PATH.read_text(encoding="utf-8")
    )
    expected_metadata = {
        "schema_version": 1,
        "contract_id": "questlink.ms2.capability-tiers.v1",
        "game_id": MORTAL_SHELL_2_GAME_ID,
        "game_build": "25478144",
        "adapter_id": MORTAL_SHELL_2_ADAPTER_ID,
        "adapter_version": MORTAL_SHELL_2_LIVE_ADAPTER_VERSION,
    }
    capabilities = document.get("validated_capabilities")
    expected_capabilities = {
        "ms2.gloom_annihilation", "ms2.gloom_tax", "ms2.harden_lock",
        "ms2.heavy_feet", "ms2.instant_fate", "ms2.iron_skin",
        "ms2.lock_on_block", "ms2.poise_drought", "ms2.seal_silence",
        "ms2.second_wind", "ms2.shell_eject", "ms2.shell_silence",
        "ms2.sidearm_lockdown", "ms2.sprint_lock",
    }
    if (
        any(document.get(key) != value for key, value in expected_metadata.items())
        or not isinstance(capabilities, list)
        or set(capabilities) != expected_capabilities
        or len(set(capabilities)) != len(capabilities)
        or any(
            capability_id not in MORTAL_SHELL_2_HEARTBEAT_CAPABILITY_IDS
            for capability_id in capabilities
        )
    ):
        raise RuntimeError("Invalid Mortal Shell II validated capability tier")
    return frozenset(capabilities)


MORTAL_SHELL_2_VALIDATED_CAPABILITY_IDS = _load_ms2_validated_capabilities()


# The current roster makes all 76 allowlisted bindings available for zero-cost
# live testing. Retired products are not part of any roster.
# Applied receipts remain fail-closed through the per-action validators below.
MORTAL_SHELL_2_LIVE_TEST_CAPABILITY_IDS = MORTAL_SHELL_2_HEARTBEAT_CAPABILITY_IDS
_MS2_SITE_ACTIONS = load_ms2_action_catalog()["actions"]
MORTAL_SHELL_2_NATIVE_ACTION_PARAMETERS = {
    action["capability_id"]: dict(action["parameters"])
    for action in _MS2_SITE_ACTIONS
    if action["capability_id"] not in SETTINGS_BY_ID
}
MORTAL_SHELL_2_PRODUCTION_CAPABILITY_IDS = frozenset(
    action["capability_id"] for action in _MS2_SITE_ACTIONS
)


def _load_ms2_full_live_test_contract():
    document = json.loads(
        MORTAL_SHELL_2_FULL_LIVE_TEST_CONTRACT_PATH.read_text(encoding="utf-8")
    )
    expected_metadata = {
        "schema_version": 1,
        "contract_id": "questlink.ms2.active-76-live-test.v1",
        "game_id": MORTAL_SHELL_2_GAME_ID,
        "game_build": "25478144",
        "adapter_id": MORTAL_SHELL_2_ADAPTER_ID,
        "adapter_version": MORTAL_SHELL_2_LIVE_ADAPTER_VERSION,
        "test_economy_uses_live_execution": True,
        "test_economy_hero_point_cost": 0,
        "production_economy_uses_live_execution": True,
        "production_economy_charges_configured_price": True,
        "capability_count": 76,
    }
    actions = document.get("actions")
    if (
        any(document.get(key) != value for key, value in expected_metadata.items())
        or not isinstance(actions, list)
        or len(actions) != 76
    ):
        raise RuntimeError("Invalid Mortal Shell II active live-test contract")
    by_id = {}
    receipt_fields = {
        "bottomless_resolve": {
            "resolve_before", "resolve_after", "maximum_resolve",
            "duration_seconds", "active_until",
        },
        "gloom_annihilation": {
            "gloom_before", "gloom_after", "gloom_removed",
        },
        "gloom_tax": {
            "current_gloom_percent", "gloom_before", "gloom_after",
            "gloom_removed", "rounding",
        },
        "health": {
            "health_before", "health_after", "maximum_health", "health_restored",
        },
        "instant_effect": {"capability_id", "effect_count", "native_effects"},
        "instant_fate": {
            "activation_accepted", "death_event", "death_state_after",
            "death_state_before", "health_after", "health_before",
            "is_dead_or_dying", "shell_severed_before",
        },
        "last_stand": {
            "capability_id", "duration_seconds", "effect_count", "effect_level",
            "expires_at", "min_shell_health_after", "min_shell_health_before",
            "native_effects", "native_path", "state_prevent_shell_death_after",
            "state_prevent_shell_death_before",
        },
        "recover_lost_gloom": {
            "loss_scope", "gloom_before", "gloom_after", "gloom_restored",
        },
        "resource": {
            "capability_id", "maximum", "resource_after", "resource_before",
            "resource_changed",
        },
        "settings_lease": {
            "capability_id", "duration_seconds", "expires_at", "lease_id",
            "setting_group", "previous_values", "applied_values", "restore_values",
        },
        "shell_eject": {
            "shell_severed_before", "shell_severed_after", "activation_accepted",
            "player_dead",
        },
        "tarstone_infusion": {
            "capability_id", "critical_hits_only", "duration_seconds",
            "element", "expires_at", "family", "level", "native_effects",
            "resolve_cost_bypassed", "tarstone_name", "use_unit", "uses",
        },
        "shell_ability_refresh": {
            "ability", "cooldown_count_before", "cooldown_count_after",
            "native_effect",
        },
        "timed_effect": {
            "capability_id", "duration_seconds", "expires_at", "effect_count",
            "native_effects", "magnitude_percent",
        },
    }
    for action in actions:
        capability_id = action.get("capability_id") if isinstance(action, dict) else None
        fields = action.get("receipt_result_exact_fields") if isinstance(action, dict) else None
        if (
            not isinstance(capability_id, str)
            or capability_id in by_id
            or capability_id not in MORTAL_SHELL_2_HEARTBEAT_CAPABILITY_IDS
            or not isinstance(action.get("parameters"), dict)
            or action.get("receipt_contract") not in receipt_fields
            or not isinstance(fields, list)
            or len(fields) != len(set(fields))
            or set(fields) != receipt_fields.get(action.get("receipt_contract"))
            or action.get("expected_rejection_code") is not None
            or action.get("parameters") != {
                name: list(allowed)
                for name, allowed in MORTAL_SHELL_2_LIVE_PARAMETER_CHOICES.get(
                    capability_id, {}
                ).items()
            }
        ):
            raise RuntimeError("Invalid Mortal Shell II active action contract")
        by_id[capability_id] = action
    if set(by_id) != set(MORTAL_SHELL_2_PRODUCTION_CAPABILITY_IDS):
        raise RuntimeError("Mortal Shell II site catalog and active roster differ")
    return document, by_id


MORTAL_SHELL_2_FULL_LIVE_TEST_CONTRACT, MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS = (
    _load_ms2_full_live_test_contract()
)


def _load_ms2_signed_batch_contract():
    document = json.loads(
        MORTAL_SHELL_2_SIGNED_BATCH_CONTRACT_PATH.read_text(encoding="utf-8")
    )
    expected_metadata = {
        "schema_version": 1,
        "contract_id": "questlink.ms2.signed-batch-active-76-verification.v1",
        "economy_mode": "test",
        "hero_point_cost": 0,
        "execution_mode": "live_game",
        "capability_count": 76,
    }
    policy = document.get("queue_policy")
    phases = document.get("phases")
    expected_phase_names = [
        "frozen_working_roster", "non_destructive_candidates",
        "settings_leases", "destructive_native_flows",
    ]
    phase_capabilities = []
    if isinstance(phases, list):
        for phase in phases:
            if isinstance(phase, dict) and isinstance(phase.get("capabilities"), list):
                phase_capabilities.extend(phase["capabilities"])
    if (
        any(document.get(key) != value for key, value in expected_metadata.items())
        or not isinstance(policy, dict)
        or policy.get("maximum_in_flight") != 1
        or policy.get("require_fresh_heartbeat_before_each_ticket") is not True
        or policy.get("require_capability_in_testable_roster") is not True
        or policy.get("wait_for_terminal_signed_receipt") is not True
        or policy.get("never_retry_same_ticket") is not True
        or policy.get("continue_after_binding_rejection") is not True
        or policy.get("wait_for_lease_cleanup_before_same_group") is not True
        or policy.get("emit_meld_only_for_applied_receipts") is not True
        or set(policy.get("abort_immediately_on", [])) != {
            "performance_budget_exceeded", "emergency_stop", "game_closed",
            "player_unavailable", "loading", "world_travel",
        }
        or not isinstance(phases, list)
        or [phase.get("name") for phase in phases if isinstance(phase, dict)]
        != expected_phase_names
        or len(phase_capabilities) != 76
        or len(set(phase_capabilities)) != 76
        or set(phase_capabilities) != set(MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS)
        or set(phases[-1].get("capabilities", []))
        != {"ms2.sheep_shift", "ms2.shell_eject", "ms2.instant_fate"}
        or not isinstance(document.get("preconditions"), dict)
        or any(
            capability_id not in MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS
            or not isinstance(description, str)
            or not description
            for capability_id, description in document["preconditions"].items()
        )
    ):
        raise RuntimeError("Invalid Mortal Shell II signed batch verification contract")
    return document


MORTAL_SHELL_2_SIGNED_BATCH_CONTRACT = _load_ms2_signed_batch_contract()


MORTAL_SHELL_2_PILOT_RUNTIME_TARGET = {
    "steam_app_id": "2584270",
    "steam_build_id": "25478144",
    "install_directory": "Sparta",
    "executable_path": "MortalShell2/Binaries/Win64/MortalShell2-Win64-Shipping.exe",
    "executable_sha256": "c39cc4cc65fa71b64a837c2ebecd5868312c47f5fda4c4c53a9b64ea61994f94",
    "executable_version": "++Sparta-Depot+Main+CL93241+1511-CL-0",
    # The Windows audit could not establish an exact engine patch version.
    # Loader admission must remain closed until this is independently proven.
    "unreal_engine_version": None,
}

# Runtime loaders are native code inside the game process.  QuestLink does not
# infer trust from an archive name, a Nexus version label, or a compatible UE
# major/minor version.  A loader archive is admitted only after its exact hash
# has been reviewed and tested against the pinned executable above.
MORTAL_SHELL_2_APPROVED_LOADER_ARCHIVES: dict[str, dict[str, str]] = {}
MORTAL_SHELL_2_BLOCKED_LOADER_ARCHIVES = {
    "a2068714708fa7d8e66aecfc75a38eb32e63295c9fade662206f474b46067f39": {
        "filename": "UE4SS For MS2 - NO AOB.zip",
        "reason": (
            "The archive has no embedded provenance/license manifest, enables "
            "debug and cheat-oriented modules by default, and contains a "
            "FastTravelAnywhere native plugin targeting older CL92935+1279."
        ),
        "audited_ue4ss_version": "3.0.1",
        "audited_ue4ss_commit": "d7e7826d",
        "incompatible_plugin_build": "CL92935+1279",
    },
}

# Only the purpose-built adapter may be enabled during the first controlled
# pilot. Loader-bundled diagnostics are useful for reverse engineering, but
# they are not part of a minimal production runtime and expand the attack and
# failure surface unnecessarily.
MORTAL_SHELL_2_PILOT_ALLOWED_MODS = frozenset({"QuestLinkMS2"})

_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,100}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_DEVICE_ID_RE = re.compile(r"^windows-[a-f0-9]{32}$")
_NONCE_RE = re.compile(r"^[A-Za-z0-9_-]{22,86}$")
_HEX_SHA256_RE = re.compile(r"^[a-f0-9]{64}$")


MORTAL_SHELL_2_CAPABILITIES = {
    "ms2.second_wind": {
        "category": "mercy",
        "parameters": {
            "health_percent": {"type": int, "minimum": 1, "maximum": 20},
        },
    },
    "ms2.cruel_fate": {
        "category": "challenge",
        "parameters": {
            "duration_seconds": {"type": int, "minimum": 10, "maximum": 30},
        },
    },
    "ms2.hide_damage_numbers": {
        "category": "challenge",
        "parameters": {
            "duration_seconds": {"type": int, "minimum": 30, "maximum": 30},
        },
    },
}
for _capability_id, _parameters in MORTAL_SHELL_2_NATIVE_ACTION_PARAMETERS.items():
    MORTAL_SHELL_2_CAPABILITIES[_capability_id] = {
        "category": "native_gameplay_effect",
        "parameters": {
            key: {
                "type": type(value), "minimum": value, "maximum": value,
                "allowed": (value,),
            }
            for key, value in _parameters.items()
        },
    }
for _capability_id, _definition in SETTINGS_BY_ID.items():
    MORTAL_SHELL_2_CAPABILITIES[_capability_id] = {
        "category": "settings_mayhem",
        "parameters": {
            "duration_seconds": {
                "type": int,
                "minimum": min(_definition["allowed_durations"]),
                "maximum": max(_definition["allowed_durations"]),
                "allowed": _definition["allowed_durations"],
            },
        },
    }


def validate_mortal_shell_2_live_capability(
    capability_id: Any, parameters: Any,
) -> dict[str, Any]:
    """Enforce the deliberately narrow first live-game capability contract."""
    rules = MORTAL_SHELL_2_LIVE_PARAMETER_CHOICES.get(capability_id)
    if rules is None:
        raise QuestLinkValidationError(
            "capability_not_allowed",
            "That capability is not enabled for live Mortal Shell II execution.",
        )
    if not isinstance(parameters, Mapping) or set(parameters) != set(rules):
        raise QuestLinkValidationError(
            "invalid_capability_parameters",
            "The capability parameters do not match the verified live contract.",
        )
    for name, allowed in rules.items():
        value = parameters[name]
        if not any(type(value) is type(choice) and value == choice for choice in allowed):
            raise QuestLinkValidationError(
                "invalid_capability_parameters",
                "The capability parameters do not match the verified live contract.",
            )
    return dict(parameters)


class QuestLinkValidationError(ValueError):
    """Stable, non-sensitive validation failure for a ticket or receipt."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def assess_mortal_shell_2_runtime(
    *,
    steam_build_id: Any,
    executable_version: Any,
    executable_sha256: Any,
    loader_archive_sha256: Any,
    enabled_mods: list[str] | tuple[str, ...] | set[str] | frozenset[str] = (),
) -> dict[str, Any]:
    """Return a deterministic, fail-closed admission decision for the pilot.

    This is deliberately an inventory check, not a malware verdict.  Passing
    means only that the exact game and loader hashes were explicitly approved
    and no unapproved modules were reported as enabled.
    """
    blockers: list[dict[str, str]] = []
    target = MORTAL_SHELL_2_PILOT_RUNTIME_TARGET

    supplied_build = str(steam_build_id or "").strip()
    supplied_version = str(executable_version or "").strip()
    supplied_executable_hash = str(executable_sha256 or "").strip().casefold()
    supplied_loader_hash = str(loader_archive_sha256 or "").strip().casefold()

    if supplied_build != target["steam_build_id"]:
        blockers.append({
            "code": "game_build_mismatch",
            "message": "The installed Steam build is not the approved pilot build.",
        })
    if supplied_version != target["executable_version"]:
        blockers.append({
            "code": "executable_version_mismatch",
            "message": "The game executable version is not the approved pilot version.",
        })
    if supplied_executable_hash != target["executable_sha256"]:
        blockers.append({
            "code": "executable_hash_mismatch",
            "message": "The game executable hash is not the approved pilot hash.",
        })

    blocked_loader = MORTAL_SHELL_2_BLOCKED_LOADER_ARCHIVES.get(
        supplied_loader_hash
    )
    if blocked_loader:
        blockers.append({
            "code": "blocked_loader_archive",
            "message": blocked_loader["reason"],
        })
    elif supplied_loader_hash not in MORTAL_SHELL_2_APPROVED_LOADER_ARCHIVES:
        blockers.append({
            "code": "unapproved_loader_archive",
            "message": "The loader archive hash has not been reviewed and approved.",
        })

    normalized_mods = sorted({
        str(mod or "").strip()
        for mod in enabled_mods
        if str(mod or "").strip()
    }, key=str.casefold)
    allowed = {name.casefold() for name in MORTAL_SHELL_2_PILOT_ALLOWED_MODS}
    unapproved_mods = [name for name in normalized_mods if name.casefold() not in allowed]
    if unapproved_mods:
        blockers.append({
            "code": "unapproved_enabled_mods",
            "message": "Disable every mod except QuestLinkMS2 for the controlled pilot.",
        })

    return {
        "eligible": not blockers,
        "game_id": MORTAL_SHELL_2_GAME_ID,
        "adapter_id": MORTAL_SHELL_2_ADAPTER_ID,
        "target_steam_build_id": target["steam_build_id"],
        "loader_archive_sha256": supplied_loader_hash,
        "enabled_mods": normalized_mods,
        "unapproved_enabled_mods": unapproved_mods,
        "blockers": blockers,
    }


def _canonical_json(value: Mapping[str, Any]) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _signature(value: Mapping[str, Any], secret: str | bytes) -> str:
    key = secret.encode("utf-8") if isinstance(secret, str) else secret
    if len(key) < 32:
        raise QuestLinkValidationError(
            "weak_secret", "QuestLink signing secrets must contain at least 32 bytes."
        )
    digest = hmac.new(key, _canonical_json(value), hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")


def base64url_encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def base64url_decode(value: str) -> bytes:
    normalized = str(value or "").strip()
    if not normalized or not re.fullmatch(r"[A-Za-z0-9_-]+", normalized):
        raise QuestLinkValidationError(
            "invalid_credential", "Credential encoding is invalid."
        )
    try:
        return base64.urlsafe_b64decode(
            normalized + "=" * (-len(normalized) % 4)
        )
    except (ValueError, TypeError) as exc:
        raise QuestLinkValidationError(
            "invalid_credential", "Credential encoding is invalid."
        ) from exc


def validate_device_id(value: Any) -> str:
    normalized = str(value or "").strip()
    if not _DEVICE_ID_RE.fullmatch(normalized):
        raise QuestLinkValidationError(
            "invalid_device_id",
            "QuestLink device IDs must be random Windows installation IDs.",
        )
    return normalized


def pkce_s256_challenge(verifier: str) -> str:
    normalized = str(verifier or "")
    if not re.fullmatch(r"[A-Za-z0-9._~-]{43,128}", normalized):
        raise QuestLinkValidationError(
            "invalid_pkce_verifier", "The PKCE verifier is invalid."
        )
    return base64url_encode(hashlib.sha256(normalized.encode("ascii")).digest())


def device_body_sha256(body: bytes) -> str:
    if not isinstance(body, bytes):
        raise QuestLinkValidationError(
            "invalid_body", "Signed request bodies must be bytes."
        )
    return hashlib.sha256(body).hexdigest()


def canonical_device_request(
    *, method: str, path: str, query: str, timestamp: int,
    nonce: str, device_id: str, body_sha256: str,
) -> bytes:
    normalized_method = str(method or "").upper()
    normalized_path = str(path or "")
    normalized_query = str(query or "")
    normalized_nonce = str(nonce or "")
    normalized_device = validate_device_id(device_id)
    normalized_hash = str(body_sha256 or "").casefold()
    if normalized_method != "POST":
        raise QuestLinkValidationError(
            "invalid_method", "QuestLink device requests must use POST."
        )
    if not normalized_path.startswith("/") or "\n" in normalized_path:
        raise QuestLinkValidationError(
            "invalid_path", "The signed request path is invalid."
        )
    if normalized_query:
        raise QuestLinkValidationError(
            "query_not_allowed", "Signed QuestLink endpoints do not accept queries."
        )
    if isinstance(timestamp, bool) or not isinstance(timestamp, int):
        raise QuestLinkValidationError(
            "invalid_timestamp", "The request timestamp is invalid."
        )
    if not _NONCE_RE.fullmatch(normalized_nonce):
        raise QuestLinkValidationError(
            "invalid_nonce", "The request nonce is invalid."
        )
    if not _HEX_SHA256_RE.fullmatch(normalized_hash):
        raise QuestLinkValidationError(
            "invalid_body_hash", "The request body hash is invalid."
        )
    return (
        f"{DEVICE_REQUEST_SCHEMA}\n{normalized_method}\n{normalized_path}\n"
        f"{normalized_query}\n{timestamp}\n{normalized_nonce}\n"
        f"{normalized_device}\n{normalized_hash}\n"
    ).encode("utf-8")


def sign_device_request(
    *, secret: bytes, method: str, path: str, query: str = "",
    timestamp: int, nonce: str, device_id: str, body: bytes,
) -> dict[str, str]:
    if not isinstance(secret, bytes) or len(secret) < 32:
        raise QuestLinkValidationError(
            "weak_secret", "QuestLink signing secrets must contain 32 bytes."
        )
    body_hash = device_body_sha256(body)
    canonical = canonical_device_request(
        method=method, path=path, query=query, timestamp=timestamp,
        nonce=nonce, device_id=device_id, body_sha256=body_hash,
    )
    signature = base64url_encode(hmac.new(secret, canonical, hashlib.sha256).digest())
    return {"body_sha256": body_hash, "signature": signature}


def verify_device_request_signature(
    *, secret: bytes, method: str, path: str, query: str,
    timestamp: int, nonce: str, device_id: str, body: bytes,
    body_sha256: str, signature: str, now: int | None = None,
) -> None:
    current_time = int(time.time()) if now is None else int(now)
    if abs(current_time - timestamp) > DEVICE_REQUEST_CLOCK_SKEW_SECONDS:
        raise QuestLinkValidationError(
            "clock_skew", "The signed request timestamp is outside the allowed window."
        )
    actual_hash = device_body_sha256(body)
    if not hmac.compare_digest(actual_hash, str(body_sha256 or "").casefold()):
        raise QuestLinkValidationError(
            "body_hash_mismatch", "The signed request body hash does not match."
        )
    expected = sign_device_request(
        secret=secret, method=method, path=path, query=query,
        timestamp=timestamp, nonce=nonce, device_id=device_id, body=body,
    )["signature"]
    if not signature or not hmac.compare_digest(str(signature), expected):
        raise QuestLinkValidationError(
            "invalid_request_signature", "The device request signature failed."
        )


def _unsigned(document: Mapping[str, Any]) -> dict[str, Any]:
    value = deepcopy(dict(document))
    value.pop("signature", None)
    return value


def _validated_identifier(name: str, value: Any) -> str:
    normalized = str(value or "").strip()
    if not _IDENTIFIER_RE.fullmatch(normalized):
        raise QuestLinkValidationError(
            "invalid_identifier", f"{name} is not a valid QuestLink identifier."
        )
    return normalized


def _validated_display_name(value: Any) -> str:
    normalized = " ".join(str(value or "").split()).strip()
    if not normalized or len(normalized) > 80 or _CONTROL_RE.search(normalized):
        raise QuestLinkValidationError(
            "invalid_display_name", "The viewer display name is invalid."
        )
    return normalized


def validate_capability_parameters(
    capability_id: str, parameters: Mapping[str, Any] | None
) -> dict[str, int]:
    definition = MORTAL_SHELL_2_CAPABILITIES.get(capability_id)
    if definition is None:
        raise QuestLinkValidationError(
            "unsupported_capability", "The requested capability is not allowlisted."
        )
    if not isinstance(parameters, Mapping):
        raise QuestLinkValidationError(
            "invalid_parameters", "Capability parameters must be an object."
        )

    expected = definition["parameters"]
    if set(parameters) != set(expected):
        raise QuestLinkValidationError(
            "invalid_parameters", "Capability parameters do not match the allowlist."
        )

    validated: dict[str, int] = {}
    for key, rule in expected.items():
        value = parameters[key]
        # bool is an int subclass and must not pass a numeric action schema.
        if isinstance(value, bool) or type(value) is not rule["type"]:
            raise QuestLinkValidationError(
                "invalid_parameters", f"{key} has the wrong value type."
            )
        if value < rule["minimum"] or value > rule["maximum"]:
            raise QuestLinkValidationError(
                "invalid_parameters", f"{key} is outside its safe range."
            )
        if "allowed" in rule and value not in rule["allowed"]:
            raise QuestLinkValidationError(
                "invalid_parameters", f"{key} is not an approved fixed value."
            )
        validated[key] = value
    return validated


def build_action_ticket(
    *,
    secret: str | bytes,
    ticket_id: str,
    creator_id: str,
    session_id: str,
    device_id: str,
    adapter_id: str,
    game_id: str,
    game_build: str,
    capability_id: str,
    parameters: Mapping[str, Any],
    viewer_identity_id: str,
    viewer_display_name: str,
    hero_points_reserved: int,
    idempotency_key: str,
    now: int | None = None,
    ttl_seconds: int = DEFAULT_TICKET_TTL_SECONDS,
) -> dict[str, Any]:
    issued_at = int(time.time()) if now is None else int(now)
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int):
        raise QuestLinkValidationError("invalid_ttl", "Ticket TTL must be an integer.")
    if ttl_seconds < 1 or ttl_seconds > MAX_TICKET_TTL_SECONDS:
        raise QuestLinkValidationError("invalid_ttl", "Ticket TTL is outside its safe range.")
    if isinstance(hero_points_reserved, bool) or not isinstance(hero_points_reserved, int):
        raise QuestLinkValidationError(
            "invalid_reservation", "Reserved Hero Points must be an integer."
        )
    if hero_points_reserved < 0 or hero_points_reserved > 100_000:
        raise QuestLinkValidationError(
            "invalid_reservation", "Reserved Hero Points are outside the safe range."
        )

    ticket = {
        "schema_version": ACTION_TICKET_SCHEMA_VERSION,
        "ticket_id": _validated_identifier("ticket_id", ticket_id),
        "creator_id": _validated_identifier("creator_id", creator_id),
        "session_id": _validated_identifier("session_id", session_id),
        "device_id": _validated_identifier("device_id", device_id),
        "adapter_id": _validated_identifier("adapter_id", adapter_id),
        "game_id": _validated_identifier("game_id", game_id),
        "game_build": _validated_identifier("game_build", game_build),
        "capability_id": _validated_identifier("capability_id", capability_id),
        "parameters": validate_capability_parameters(capability_id, parameters),
        "viewer_identity_id": _validated_identifier(
            "viewer_identity_id", viewer_identity_id
        ),
        "viewer_display_name": _validated_display_name(viewer_display_name),
        "hero_points_reserved": hero_points_reserved,
        "issued_at": issued_at,
        "expires_at": issued_at + ttl_seconds,
        "idempotency_key": _validated_identifier("idempotency_key", idempotency_key),
    }
    ticket["signature"] = _signature(ticket, secret)
    return ticket


def verify_action_ticket(
    ticket: Mapping[str, Any],
    *,
    secret: str | bytes,
    expected_creator_id: str,
    expected_session_id: str,
    expected_device_id: str,
    expected_adapter_id: str,
    expected_game_id: str,
    expected_game_build: str,
    now: int | None = None,
) -> dict[str, Any]:
    if not isinstance(ticket, Mapping):
        raise QuestLinkValidationError("invalid_ticket", "Action ticket must be an object.")
    supplied_signature = str(ticket.get("signature") or "")
    unsigned = _unsigned(ticket)
    expected_signature = _signature(unsigned, secret)
    if not supplied_signature or not hmac.compare_digest(
        supplied_signature, expected_signature
    ):
        raise QuestLinkValidationError("invalid_signature", "Action ticket signature failed.")

    required = {
        "schema_version", "ticket_id", "creator_id", "session_id", "device_id",
        "adapter_id", "game_id", "game_build", "capability_id", "parameters",
        "viewer_identity_id", "viewer_display_name", "hero_points_reserved",
        "issued_at", "expires_at", "idempotency_key",
    }
    if set(unsigned) != required:
        raise QuestLinkValidationError("invalid_ticket", "Action ticket fields are invalid.")
    if unsigned["schema_version"] != ACTION_TICKET_SCHEMA_VERSION:
        raise QuestLinkValidationError("unsupported_schema", "Action ticket schema is unsupported.")

    checks = {
        "creator_id": expected_creator_id,
        "session_id": expected_session_id,
        "device_id": expected_device_id,
        "adapter_id": expected_adapter_id,
        "game_id": expected_game_id,
        "game_build": expected_game_build,
    }
    for field_name, expected in checks.items():
        if unsigned[field_name] != expected:
            raise QuestLinkValidationError(
                "binding_mismatch", f"Action ticket {field_name} binding does not match."
            )

    current_time = int(time.time()) if now is None else int(now)
    issued_at = unsigned["issued_at"]
    expires_at = unsigned["expires_at"]
    if isinstance(issued_at, bool) or not isinstance(issued_at, int):
        raise QuestLinkValidationError("invalid_ticket", "issued_at must be an integer.")
    if isinstance(expires_at, bool) or not isinstance(expires_at, int):
        raise QuestLinkValidationError("invalid_ticket", "expires_at must be an integer.")
    if expires_at <= issued_at or expires_at - issued_at > MAX_TICKET_TTL_SECONDS:
        raise QuestLinkValidationError("invalid_ticket", "Action ticket lifetime is invalid.")
    if issued_at > current_time + MAX_CLOCK_SKEW_SECONDS:
        raise QuestLinkValidationError("not_yet_valid", "Action ticket is not yet valid.")
    if expires_at < current_time:
        raise QuestLinkValidationError("expired_ticket", "Action ticket has expired.")

    # Revalidate signed values rather than trusting a valid signature alone.
    for field_name in (
        "ticket_id", "creator_id", "session_id", "device_id", "adapter_id",
        "game_id", "game_build", "capability_id", "viewer_identity_id",
        "idempotency_key",
    ):
        _validated_identifier(field_name, unsigned[field_name])
    _validated_display_name(unsigned["viewer_display_name"])
    unsigned["parameters"] = validate_capability_parameters(
        unsigned["capability_id"], unsigned["parameters"]
    )
    reserved = unsigned["hero_points_reserved"]
    if isinstance(reserved, bool) or not isinstance(reserved, int) or not 0 <= reserved <= 100_000:
        raise QuestLinkValidationError(
            "invalid_reservation", "Reserved Hero Points are outside the safe range."
        )
    unsigned["signature"] = supplied_signature
    return unsigned


def sign_execution_receipt(receipt: Mapping[str, Any], secret: str | bytes) -> dict[str, Any]:
    signed = _unsigned(receipt)
    signed["signature"] = _signature(signed, secret)
    return signed


def verify_execution_receipt(
    receipt: Mapping[str, Any], secret: str | bytes
) -> dict[str, Any]:
    if not isinstance(receipt, Mapping):
        raise QuestLinkValidationError("invalid_receipt", "Execution receipt must be an object.")
    supplied_signature = str(receipt.get("signature") or "")
    unsigned = _unsigned(receipt)
    if not supplied_signature or not hmac.compare_digest(
        supplied_signature, _signature(unsigned, secret)
    ):
        raise QuestLinkValidationError("invalid_signature", "Execution receipt signature failed.")
    if unsigned.get("schema_version") != EXECUTION_RECEIPT_SCHEMA_VERSION:
        raise QuestLinkValidationError("unsupported_schema", "Receipt schema is unsupported.")
    return dict(receipt)


@dataclass
class MortalShell2Simulator:
    """A deterministic safe-state adapter used before touching the real game."""

    creator_id: str
    session_id: str
    device_id: str
    game_build: str
    adapter_version: str = "simulator-1"
    max_health: int = 1000
    current_health: int = 500
    max_resolve: int = 5
    current_resolve: int = 2
    single_player: bool = True
    offline: bool = True
    emergency_stopped: bool = False
    healing_disabled_until: int = 0
    _receipts: dict[str, dict[str, Any]] = field(default_factory=dict, init=False)

    def _evidence(self) -> dict[str, Any]:
        return {
            "game_id": MORTAL_SHELL_2_GAME_ID,
            "game_build": self.game_build,
            "adapter_id": MORTAL_SHELL_2_ADAPTER_ID,
            "adapter_version": self.adapter_version,
            "single_player": self.single_player,
            "offline": self.offline,
            "emergency_stopped": self.emergency_stopped,
        }

    def execute(
        self, ticket: Mapping[str, Any], *, secret: str | bytes, now: int | None = None
    ) -> dict[str, Any]:
        current_time = int(time.time()) if now is None else int(now)
        verified = verify_action_ticket(
            ticket,
            secret=secret,
            expected_creator_id=self.creator_id,
            expected_session_id=self.session_id,
            expected_device_id=self.device_id,
            expected_adapter_id=MORTAL_SHELL_2_ADAPTER_ID,
            expected_game_id=MORTAL_SHELL_2_GAME_ID,
            expected_game_build=self.game_build,
            now=current_time,
        )
        prior = self._receipts.get(verified["idempotency_key"])
        if prior is not None:
            if (
                prior["ticket_id"] != verified["ticket_id"]
                or prior["capability_id"] != verified["capability_id"]
            ):
                raise QuestLinkValidationError(
                    "idempotency_collision",
                    "The idempotency key is already bound to another action.",
                )
            return deepcopy(prior)

        if self.emergency_stopped:
            return self._receipt(
                verified, secret, current_time, "rejected", "emergency_stopped", {}
            )
        if not self.single_player or not self.offline:
            return self._receipt(
                verified, secret, current_time, "rejected", "unsafe_game_mode", {}
            )

        if verified["capability_id"] == "ms2.second_wind":
            if current_time < self.healing_disabled_until:
                return self._receipt(
                    verified, secret, current_time, "rejected", "healing_disabled", {}
                )
            requested = math.ceil(
                self.max_health * verified["parameters"]["health_percent"] / 100
            )
            applied = min(requested, max(0, self.max_health - self.current_health))
            if applied <= 0:
                return self._receipt(
                    verified, secret, current_time, "rejected", "health_full", {}
                )
            self.current_health += applied
            result = {
                "effect": "health_restored",
                "applied_health": applied,
                "current_health": self.current_health,
                "max_health": self.max_health,
            }
            return self._receipt(verified, secret, current_time, "applied", "ok", result)

        if verified["capability_id"] == "ms2.cruel_fate":
            duration = verified["parameters"]["duration_seconds"]
            self.healing_disabled_until = max(
                self.healing_disabled_until, current_time + duration
            )
            result = {
                "effect": "healing_disabled",
                "duration_seconds": duration,
                "ends_at": self.healing_disabled_until,
            }
            return self._receipt(verified, secret, current_time, "applied", "ok", result)

        # validate_capability_parameters should make this unreachable.
        return self._receipt(
            verified, secret, current_time, "rejected", "unsupported_capability", {}
        )

    def _receipt(
        self,
        ticket: Mapping[str, Any],
        secret: str | bytes,
        executed_at: int,
        outcome: str,
        code: str,
        result: Mapping[str, Any],
    ) -> dict[str, Any]:
        receipt = sign_execution_receipt(
            {
                "schema_version": EXECUTION_RECEIPT_SCHEMA_VERSION,
                "ticket_id": ticket["ticket_id"],
                "idempotency_key": ticket["idempotency_key"],
                "capability_id": ticket["capability_id"],
                "outcome": outcome,
                "code": code,
                "executed_at": executed_at,
                "safe_state_evidence": self._evidence(),
                "result": dict(result),
            },
            secret,
        )
        self._receipts[ticket["idempotency_key"]] = deepcopy(receipt)
        return receipt
