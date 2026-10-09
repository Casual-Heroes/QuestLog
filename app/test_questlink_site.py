import hashlib
import json
import os
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.test import RequestFactory, SimpleTestCase
from django.urls import resolve

from app.questlog_web.questlink_schema import DDL, SCHEMA_VERSION
from app.questlog_web.questlink_service import (
    QUESTLINK_CLIENT,
    QUESTLINK_CLIENT_VERSION,
    QuestLinkServiceError,
    authenticate_device_request,
    decrypt_signing_secret,
    encrypt_signing_secret,
    exchange_auth_grant,
    queue_simulator_ticket,
    validate_auth_request,
)
from app.questlog_web.questlink_protocol import (
    MORTAL_SHELL_2_HEARTBEAT_CAPABILITY_IDS,
    MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS,
    MORTAL_SHELL_2_LIVE_TEST_CAPABILITY_IDS,
    MORTAL_SHELL_2_SIGNED_BATCH_CONTRACT,
    MORTAL_SHELL_2_VALIDATED_CAPABILITY_IDS,
    QuestLinkValidationError,
    sign_device_request,
    validate_mortal_shell_2_live_capability,
)
from app.questlog_web.ms2_action_catalog import load_ms2_action_catalog
from app.questlog_web.views_pages import listener_auth_page
from app.questlog_web.views_questlink import (
    _terminal_receipt_acknowledgement,
    _validate_live_gloom_result,
    _validate_live_life_state_result,
    _validate_live_shell_last_stand_result,
    _validate_receipt,
    _validated_runtime,
    _ticket_delivery,
    _validated_revoke_payload,
    api_questlink_auth_exchange,
)


class _Result:
    def __init__(self, *, row=None, mapping=None, rowcount=1):
        self._row = row
        self._mapping = mapping
        self.rowcount = rowcount

    def fetchone(self):
        return self._row

    class _Mappings:
        def __init__(self, value):
            self.value = value

        def first(self):
            return self.value

    def mappings(self):
        return self._Mappings(self._mapping)


class _ExchangeDB:
    def __init__(self, grant, existing=None):
        self.grant = grant
        self.existing = existing
        self.calls = []

    def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        self.calls.append((sql, params or {}))
        if "FROM web_questlink_auth_grants" in sql:
            return _Result(mapping=self.grant)
        if "UPDATE web_questlink_auth_grants" in sql:
            return _Result(rowcount=1)
        if "SELECT id FROM web_questlink_devices" in sql:
            return _Result(row=self.existing)
        return _Result(rowcount=1)


class _DeviceDB:
    def __init__(self, encrypted_secret):
        self.encrypted_secret = encrypted_secret
        self.nonces = set()
        self.calls = []

    def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        params = params or {}
        self.calls.append((sql, params))
        if "FROM web_questlink_devices d JOIN web_users" in sql:
            mapping = {
                "id": 9,
                "user_id": 42,
                "device_id": "windows-00112233445566778899aabbccddeeff",
                "client_version": 5,
                "signing_secret_encrypted": self.encrypted_secret,
                "username": "Ryven",
            }
            return _Result(mapping=mapping)
        if "INSERT IGNORE INTO web_questlink_request_nonces" in sql:
            key = (params["device_id"], params["nonce_hash"])
            if key in self.nonces:
                return _Result(rowcount=0)
            self.nonces.add(key)
            return _Result(rowcount=1)
        return _Result(rowcount=1)


class _QueueDB:
    def __init__(self, encrypted_secret):
        self.encrypted_secret = encrypted_secret
        self.insert = None

    def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        if "SELECT d.id, d.user_id, d.device_id" in sql:
            return _Result(mapping={
                "id": 9,
                "user_id": 42,
                "device_id": "windows-00112233445566778899aabbccddeeff",
                "signing_secret_encrypted": self.encrypted_secret,
            })
        if "INSERT INTO web_questlink_tickets" in sql:
            self.insert = dict(params or {})
        return _Result(rowcount=1)


class QuestLinkSiteFoundationTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.state = "s" * 43
        self.challenge = "c" * 43

    def test_schema_defines_all_foundation_tables(self):
        joined = "\n".join(DDL)
        self.assertEqual(SCHEMA_VERSION, 8)
        for table in (
            "web_questlink_auth_grants",
            "web_questlink_devices",
            "web_questlink_request_nonces",
            "web_questlink_tickets",
            "web_questlink_receipts",
            "web_questlink_ticket_settlements",
        ):
            self.assertIn(table, joined)
        self.assertIn("required_runtime_mode", joined)
        self.assertIn("required_adapter_version", joined)
        self.assertIn("last_runtime_at", joined)
        self.assertIn("last_adapter_version", joined)
        self.assertIn("last_verified_capabilities_json", joined)
        self.assertIn("last_testable_capabilities_json", joined)
        self.assertIn("last_life_state_json", joined)
        self.assertIn("required_capability_tier", joined)
        self.assertIn("receipt_failure_count", joined)
        self.assertIn("last_receipt_error", joined)

    def test_live_runtime_requires_the_native_last_stand_adapter(self):
        runtime = {
            "protocol_version": 1,
            "client_version": QUESTLINK_CLIENT_VERSION,
            "game_id": "mortal_shell_2",
            "game_build": "25478144",
            "adapter_id": "questlog.ms2.ue4ss",
            "adapter_version": "native-last-stand-1",
            "runtime_mode": "live",
            "verified_capabilities": [],
        }
        self.assertEqual(_validated_runtime(runtime), {
            **runtime, "testable_capabilities": [],
        })
        for old_version in ("audit-ready-1-6", "audit-ready-1-4"):
            with self.subTest(old_version=old_version):
                with self.assertRaises(QuestLinkServiceError) as raised:
                    _validated_runtime({
                        **runtime, "adapter_version": old_version,
                    })
                self.assertEqual(
                    raised.exception.code, "adapter_version_mismatch"
                )

    def test_runtime_accepts_optional_verified_capabilities(self):
        runtime = {
            "protocol_version": 1,
            "client_version": QUESTLINK_CLIENT_VERSION,
            "game_id": "mortal_shell_2",
            "game_build": "25478144",
            "adapter_id": "questlog.ms2.ue4ss",
            "adapter_version": "native-last-stand-1",
            "runtime_mode": "live",
            "verified_capabilities": [
                "ms2.second_wind",
                "ms2.hide_damage_numbers",
                "ms2.shell_eject",
                "ms2.gloom_tax",
                "ms2.gloom_annihilation",
                "ms2.harden_refresh",
            ],
        }
        validated = _validated_runtime(runtime)
        self.assertEqual(validated["adapter_version"], "native-last-stand-1")
        self.assertEqual(validated["verified_capabilities"], [
            "ms2.gloom_annihilation",
            "ms2.gloom_tax",
            "ms2.second_wind",
            "ms2.shell_eject",
        ])
        self.assertEqual(
            validated["testable_capabilities"],
            sorted(
                capability_id for capability_id in runtime["verified_capabilities"]
                if capability_id != "ms2.harden_refresh"
            ),
        )
        self.assertEqual(len(MORTAL_SHELL_2_HEARTBEAT_CAPABILITY_IDS), 76)
        self.assertEqual(len(MORTAL_SHELL_2_LIVE_TEST_CAPABILITY_IDS), 76)
        expected_active_roster = frozenset(
            action["capability_id"]
            for action in json.loads(
                (
                    Path(__file__).resolve().parents[1]
                    / "questlink/contracts/ms2_active_76_live_test_contract.json"
                ).read_text(encoding="utf-8")
            )["actions"]
        )
        self.assertEqual(
            MORTAL_SHELL_2_HEARTBEAT_CAPABILITY_IDS,
            expected_active_roster,
        )
        self.assertEqual(
            MORTAL_SHELL_2_LIVE_TEST_CAPABILITY_IDS,
            expected_active_roster,
        )
        self.assertEqual(
            MORTAL_SHELL_2_HEARTBEAT_CAPABILITY_IDS
            - MORTAL_SHELL_2_LIVE_TEST_CAPABILITY_IDS,
            set(),
        )
        self.assertIn(
            "ms2.shell_last_stand", MORTAL_SHELL_2_HEARTBEAT_CAPABILITY_IDS
        )
        self.assertTrue({
            "ms2.bottomless_resolve", "ms2.unbroken", "ms2.sprint_lock",
            "ms2.lock_on_block", "ms2.sidearm_lockdown", "ms2.seal_silence",
            "ms2.poise_drought",
        }.issubset(MORTAL_SHELL_2_HEARTBEAT_CAPABILITY_IDS))

    def test_r24_10_accepts_severed_as_a_live_state_without_erasing_rosters(self):
        runtime = {
            "protocol_version": 1,
            "client_version": QUESTLINK_CLIENT_VERSION,
            "game_id": "mortal_shell_2",
            "game_build": "25478144",
            "adapter_id": "questlog.ms2.ue4ss",
            "adapter_version": "native-last-stand-1",
            "runtime_mode": "live",
            "verified_capabilities": ["ms2.second_wind"],
            "testable_capabilities": ["ms2.second_wind", "ms2.shell_eject"],
            "game_state": "severed",
            "player_object_available": True,
            "current_health": 0,
            "maximum_health": 105,
            "shell_severed": True,
        }
        validated = _validated_runtime(runtime)
        self.assertEqual(validated["life_state"]["game_state"], "severed")
        self.assertEqual(validated["verified_capabilities"], ["ms2.second_wind"])
        self.assertEqual(
            validated["testable_capabilities"],
            ["ms2.second_wind", "ms2.shell_eject"],
        )

    def test_r24_10_rejects_incoherent_or_partial_life_state(self):
        runtime = {
            "protocol_version": 1,
            "client_version": QUESTLINK_CLIENT_VERSION,
            "game_id": "mortal_shell_2",
            "game_build": "25478144",
            "adapter_id": "questlog.ms2.ue4ss",
            "adapter_version": "native-last-stand-1",
            "runtime_mode": "live",
            "verified_capabilities": [],
        }
        invalid = (
            {"game_state": "severed"},
            {
                "game_state": "severed", "player_object_available": True,
                "current_health": 0, "maximum_health": 105,
                "shell_severed": False,
            },
            {
                "game_state": "playing", "player_object_available": True,
                "current_health": 105, "maximum_health": 105,
                "shell_severed": True,
            },
        )
        for evidence in invalid:
            with self.subTest(evidence=evidence):
                with self.assertRaises(QuestLinkServiceError) as raised:
                    _validated_runtime({**runtime, **evidence})
                self.assertEqual(raised.exception.code, "invalid_life_state")

    def test_r24_9_runtime_separates_validated_and_testable_rosters(self):
        runtime = {
            "protocol_version": 1,
            "client_version": QUESTLINK_CLIENT_VERSION,
            "game_id": "mortal_shell_2",
            "game_build": "25478144",
            "adapter_id": "questlog.ms2.ue4ss",
            "adapter_version": "native-last-stand-1",
            "runtime_mode": "live",
            "verified_capabilities": ["ms2.second_wind"],
            "testable_capabilities": [
                "ms2.second_wind", "ms2.bottomless_resolve",
            ],
        }
        self.assertEqual(_validated_runtime(runtime), {
            **runtime,
            "testable_capabilities": sorted(runtime["testable_capabilities"]),
        })
        for invalid in (
            "ms2.bottomless_resolve",
            ["ms2.second_wind", "ms2.second_wind"],
            ["ms2.not_a_real_action"],
            ["ms2.gloom_guard"],
        ):
            with self.subTest(invalid=invalid):
                with self.assertRaises(QuestLinkServiceError) as raised:
                    _validated_runtime({
                        **runtime, "testable_capabilities": invalid,
                    })
                self.assertEqual(
                    raised.exception.code, "invalid_testable_capabilities"
                )

    def test_r26_12_active_heartbeat_allowlist_is_installed(self):
        contracts = Path(__file__).resolve().parents[1] / "questlink/contracts"
        manifest = json.loads(
            (contracts / "ms2-r25-release-manifest.json").read_text(
                encoding="utf-8"
            )
        )
        allowlist_bytes = (
            contracts / "ms2_r24_server_heartbeat_allowlist.json"
        ).read_bytes()
        allowlist = json.loads(allowlist_bytes)
        self.assertEqual(manifest["release"], "QuestLink-MS2-v5-r25")
        self.assertEqual(manifest["capability_count"], 71)
        self.assertEqual(allowlist["adapter_version"], "native-last-stand-1")
        self.assertEqual(
            allowlist["contract_id"],
            "questlink.ms2.active-76-server-heartbeat-allowlist.v1",
        )
        self.assertEqual(len(allowlist["capabilities"]), 76)
        self.assertNotIn("ms2.gloom_guard", allowlist["capabilities"])

    def test_r26_manifest_and_parameter_allowlist_are_installed(self):
        contracts = Path(__file__).resolve().parents[1] / "questlink/contracts"
        manifest = json.loads(
            (contracts / "ms2-r26-release-manifest.json").read_text(
                encoding="utf-8"
            )
        )
        allowlist = json.loads(
            (contracts / "ms2_full_70_server_allowlist_v1.json").read_text(
                encoding="utf-8"
            )
        )
        live_contract = json.loads(
            (contracts / "ms2_full_70_live_test_contract.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(manifest["release"], "QuestLink-MS2-v5-r26")
        self.assertEqual(manifest["capability_count"], 71)
        manifest_files = {entry["path"]: entry for entry in manifest["files"]}
        self.assertEqual(
            manifest_files["app/QuestLink-MS2-v5-r26.exe"]["sha256"],
            "26bc4a21804f18b98aac7eee5470ef6cef7a821876c9177be8ca8646328f30f3",
        )
        self.assertEqual(
            manifest_files[
                "source/questlink/adapters/ms2/QuestLinkMS2/Scripts/main.lua"
            ]["sha256"],
            "2811ce009ef801b68227ca38aac6e62a7d1dad31589af23f092a2cefc882d5c2",
        )
        self.assertEqual(allowlist["schema_version"], 2)
        self.assertEqual(
            allowlist["contract_id"],
            "questlink.ms2.full-70-server-allowlist.v1",
        )
        self.assertEqual(allowlist["adapter_version"], "native-last-stand-1")
        self.assertEqual(len(allowlist["capabilities"]), 70)
        self.assertEqual(
            allowlist["capabilities"],
            {
                action["capability_id"]: action["parameters"]
                for action in live_contract["actions"]
            },
        )

    def test_r26_1_native_effects_hotfix_manifest_is_installed(self):
        contracts = Path(__file__).resolve().parents[1] / "questlink/contracts"
        manifest = json.loads(
            (contracts / "ms2-r26.1-release-manifest.json").read_text(
                encoding="utf-8"
            )
        )
        files = {entry["path"]: entry for entry in manifest["files"]}
        self.assertEqual(manifest["release"], "QuestLink-MS2-v5-r26.1")
        self.assertEqual(manifest["game_build"], "25478144")
        self.assertEqual(manifest["capability_count"], 71)
        self.assertEqual(
            files["app/QuestLink-MS2-v5-r26.1.exe"]["sha256"],
            "451cbe71b3d76a4b3a29d1102bc8796b5647b0f8a5ccace71decb799819df3cd",
        )
        self.assertEqual(
            files[
                "source/questlink/adapters/ms2/QuestLinkMS2/Scripts/main.lua"
            ]["sha256"],
            "02538e7589e8d61c30a04dd74c01c29993aa3d3f7a60286ab08e7e7ad432a30c",
        )

    def test_r26_2_warden_frost_manifest_and_site_delta_are_installed(self):
        contracts = Path(__file__).resolve().parents[1] / "questlink/contracts"
        manifest = json.loads(
            (contracts / "ms2-r26.2-release-manifest.json").read_text(
                encoding="utf-8"
            )
        )
        delta = json.loads(
            (contracts / "ms2_r26_2_site_delta.json").read_text(
                encoding="utf-8"
            )
        )
        files = {entry["path"]: entry for entry in manifest["files"]}
        self.assertEqual(manifest["release"], "QuestLink-MS2-v5-r26.2")
        self.assertEqual(manifest["capability_count"], 71)
        self.assertEqual(
            files["app/QuestLink-MS2-v5-r26.2.exe"]["sha256"],
            "8219f08ef78ce6d524c0a5503869be1dddc45702c888ccbae85f5f3359829844",
        )
        frost = delta["actions"]["ms2.frost_infusion"]
        self.assertEqual(frost["native_lifetime"], {"connected_melee_strikes": 4})
        self.assertEqual(frost["resolve_cost"], 0)
        self.assertEqual(
            frost["ticket_duration_seconds_semantics"],
            "safety_cleanup_timeout_only",
        )

    def test_r26_3_fps_isolation_and_signed_batch_contract_are_installed(self):
        contracts = Path(__file__).resolve().parents[1] / "questlink/contracts"
        manifest = json.loads(
            (contracts / "ms2-r26.3-release-manifest.json").read_text(
                encoding="utf-8"
            )
        )
        delta = json.loads(
            (contracts / "ms2_r26_3_site_delta.json").read_text(
                encoding="utf-8"
            )
        )
        files = {entry["path"]: entry for entry in manifest["files"]}
        self.assertEqual(manifest["release"], "QuestLink-MS2-v5-r26.3")
        self.assertEqual(manifest["capability_count"], 71)
        self.assertEqual(
            files["app/QuestLink-MS2-v5-r26.3.exe"]["sha256"],
            "e9b2f09d862b57a9fed1a8a2090f7ac348935f48a514eeddb770e6511ea5f4b8",
        )
        fps = delta["fps_guard"]
        self.assertTrue(fps["validated_roster_survives_experimental_latch"])
        self.assertTrue(fps["martyrs_edge_expensive_operations_are_staged"])
        self.assertEqual(fps["global_ability_scans_per_stage"], 1)
        self.assertTrue(fps["yield_tick_after_potentially_expensive_operation"])
        phases = MORTAL_SHELL_2_SIGNED_BATCH_CONTRACT["phases"]
        capabilities = [
            capability_id
            for phase in phases
            for capability_id in phase["capabilities"]
        ]
        self.assertEqual(len(capabilities), 76)
        self.assertEqual(len(set(capabilities)), 76)
        self.assertEqual(
            set(capabilities), set(MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS)
        )
        self.assertEqual(len(MORTAL_SHELL_2_VALIDATED_CAPABILITY_IDS), 14)

    def test_r26_3_fps_latch_roster_survives_server_normalization(self):
        frozen = sorted(MORTAL_SHELL_2_VALIDATED_CAPABILITY_IDS)
        runtime = _validated_runtime({
            "protocol_version": 1,
            "client_version": QUESTLINK_CLIENT_VERSION,
            "game_id": "mortal_shell_2",
            "game_build": "25478144",
            "adapter_id": "questlog.ms2.ue4ss",
            "adapter_version": "native-last-stand-1",
            "runtime_mode": "live",
            "verified_capabilities": frozen,
            "testable_capabilities": frozen,
        })
        self.assertEqual(runtime["verified_capabilities"], frozen)
        self.assertEqual(runtime["testable_capabilities"], frozen)

    def test_r24_11_manifest_preserves_the_instant_fate_receipt_contract(self):
        contracts = Path(__file__).resolve().parents[1] / "questlink/contracts"
        manifest_bytes = (
            contracts / "ms2-r24.11-release-manifest.json"
        ).read_bytes()
        manifest = json.loads(manifest_bytes)
        receipt_bytes = (
            contracts / "ms2_instant_fate_receipt_v2.json"
        ).read_bytes()
        self.assertEqual(manifest["release"], "r24.11")
        self.assertEqual(manifest["adapter_version"], "native-last-stand-1")
        self.assertFalse(manifest["compatibility"]["receipt_schema_changed"])
        self.assertFalse(
            manifest["compatibility"]["site_validator_change_required"]
        )
        self.assertEqual(
            manifest["fix"]["previous_false_error"],
            "native_death_result_invalid",
        )
        self.assertEqual(
            hashlib.sha256(manifest_bytes).hexdigest(),
            "b2d477636d311f1fed3893b8beebc5e25e56325ad0d6cb6839f4ecab8bd85c64",
        )
        self.assertEqual(
            hashlib.sha256(receipt_bytes).hexdigest(),
            "a9d0780bd488d97108e3741368717f314500e2efa40125e42c1a89ec157c2247",
        )

    def test_r24_1_gloom_actions_can_be_issued_with_canonical_parameters(self):
        for capability_id, parameters in (
            ("ms2.gloom_tax", {"current_gloom_percent": 25}),
            ("ms2.gloom_annihilation", {}),
        ):
            with self.subTest(capability_id=capability_id):
                self.assertEqual(
                    validate_mortal_shell_2_live_capability(
                        capability_id, parameters,
                    ),
                    parameters,
                )

    def test_live_runtime_requires_verified_capability_roster(self):
        with self.assertRaises(QuestLinkServiceError) as raised:
            _validated_runtime({
                "protocol_version": 1,
                "client_version": QUESTLINK_CLIENT_VERSION,
                "game_id": "mortal_shell_2",
                "game_build": "25478144",
                "adapter_id": "questlog.ms2.ue4ss",
                "adapter_version": "native-last-stand-1",
                "runtime_mode": "live",
            })
        self.assertEqual(
            raised.exception.code, "invalid_verified_capabilities"
        )

    def test_r24_shell_eject_requires_exact_living_sever_transition(self):
        proof = {
            "shell_severed_before": False,
            "shell_severed_after": True,
            "activation_accepted": True,
            "player_dead": False,
        }
        _validate_live_life_state_result("ms2.shell_eject", proof, {})
        for field, invalid in (
            ("shell_severed_before", True),
            ("shell_severed_after", False),
            ("activation_accepted", False),
            ("player_dead", True),
        ):
            with self.subTest(field=field):
                with self.assertRaises(QuestLinkServiceError) as raised:
                    _validate_live_life_state_result(
                        "ms2.shell_eject", {**proof, field: invalid}, {},
                    )
                self.assertEqual(raised.exception.code, "invalid_live_result")

    def test_r24_6_last_stand_requires_exact_native_path_proof(self):
        proof = {
            "capability_id": "ms2.shell_last_stand",
            "duration_seconds": 8,
            "effect_count": 1,
            "effect_level": 0,
            "expires_at": 1_790_480_200,
            "min_shell_health_after": 1,
            "min_shell_health_before": 0,
            "native_effects": ["GE_PreventShellDeath"],
            "native_path": "BP_InteractionInfinitySealPrologue.PreventShellDeath",
            "state_prevent_shell_death_after": True,
            "state_prevent_shell_death_before": False,
        }
        _validate_live_shell_last_stand_result(
            proof, {"duration_seconds": 8},
        )
        invalid_proofs = (
            {**proof, "effect_level": 1},
            {**proof, "effect_count": 0},
            {**proof, "min_shell_health_before": 1},
            {**proof, "min_shell_health_after": 0},
            {**proof, "state_prevent_shell_death_before": True},
            {**proof, "state_prevent_shell_death_after": False},
            {**proof, "native_effects": ["GE_PoiseImmunity"]},
            {**proof, "native_path": "BP_ApplyGameplayEffectToSelf"},
            {**proof, "extra": True},
        )
        for invalid in invalid_proofs:
            with self.subTest(invalid=invalid):
                with self.assertRaises(QuestLinkServiceError) as raised:
                    _validate_live_shell_last_stand_result(
                        invalid, {"duration_seconds": 8},
                    )
                self.assertEqual(raised.exception.code, "invalid_live_result")

    def test_r24_6_last_stand_receipt_routes_to_native_validator(self):
        ticket = {
            "ticket_id": "ticket-last-stand",
            "idempotency_key": "last-stand-1",
            "capability_id": "ms2.shell_last_stand",
            "required_runtime_mode": "live",
            "required_adapter_version": "native-last-stand-1",
            "parameters": {"duration_seconds": 8},
        }
        receipt = {
            "schema_version": 1,
            "ticket_id": ticket["ticket_id"],
            "idempotency_key": ticket["idempotency_key"],
            "capability_id": ticket["capability_id"],
            "outcome": "applied",
            "code": "ok",
            "executed_at": 1_800_000_000,
            "safe_state_evidence": {
                "game_id": "mortal_shell_2",
                "game_build": "25478144",
                "adapter_id": "questlog.ms2.ue4ss",
                "single_player": True,
                "offline": True,
                "emergency_stopped": False,
            },
            "result": {
                "capability_id": "ms2.shell_last_stand",
                "duration_seconds": 8,
                "effect_count": 1,
                "effect_level": 0,
                "expires_at": 1_790_480_200,
                "min_shell_health_after": 1,
                "min_shell_health_before": 0,
                "native_effects": ["GE_PreventShellDeath"],
                "native_path": "BP_InteractionInfinitySealPrologue.PreventShellDeath",
                "state_prevent_shell_death_after": True,
                "state_prevent_shell_death_before": False,
            },
            "signature": "verified-before-this-validation-step",
        }
        _validate_receipt(receipt, ticket, {})

    def test_r24_2_instant_fate_requires_corrected_native_death_proof(self):
        proof = {
            "activation_accepted": True,
            "death_event": "Event.Death.Instant",
            "death_state_after": True,
            "death_state_before": False,
            "health_after": 0,
            "health_before": 105,
            "is_dead_or_dying": True,
            "shell_severed_before": False,
        }
        _validate_live_life_state_result("ms2.instant_fate", proof, {})
        invalid_proofs = (
            {
                "death_started": True,
                "is_dead_or_dying": True,
                "shell_severed_before": False,
            },
            {**proof, "death_event": "USpartaHealthComponent.StartDeath"},
            {**proof, "death_state_before": True},
            {**proof, "death_state_after": False},
            {**proof, "health_before": 0},
            {**proof, "health_after": 106},
            {**proof, "is_dead_or_dying": 1},
            {**proof, "extra": True},
        )
        for invalid in invalid_proofs:
            with self.subTest(invalid=invalid):
                with self.assertRaises(QuestLinkServiceError) as raised:
                    _validate_live_life_state_result(
                        "ms2.instant_fate", invalid, {},
                    )
                self.assertEqual(raised.exception.code, "invalid_live_result")

    def test_r24_1_gloom_receipts_require_exact_native_readback(self):
        tax = {
            "current_gloom_percent": 25,
            "gloom_after": 2943,
            "gloom_before": 3924,
            "gloom_removed": 981,
            "rounding": "floor",
        }
        _validate_live_gloom_result(
            "ms2.gloom_tax", tax, {"current_gloom_percent": 25},
        )
        for mutation in (
            {**tax, "gloom_removed": 980},
            {**tax, "gloom_after": 2944},
            {**tax, "rounding": "round"},
            {**tax, "extra": 1},
            {**tax, "gloom_before": True},
        ):
            with self.subTest(mutation=mutation):
                with self.assertRaises(QuestLinkServiceError) as raised:
                    _validate_live_gloom_result(
                        "ms2.gloom_tax", mutation,
                        {"current_gloom_percent": 25},
                    )
                self.assertEqual(raised.exception.code, "invalid_live_result")

        annihilation = {
            "gloom_after": 0,
            "gloom_before": 3924,
            "gloom_removed": 3924,
        }
        _validate_live_gloom_result(
            "ms2.gloom_annihilation", annihilation, {},
        )
        with self.assertRaises(QuestLinkServiceError) as raised:
            _validate_live_gloom_result(
                "ms2.gloom_annihilation",
                {**annihilation, "gloom_after": 1},
                {},
            )
        self.assertEqual(raised.exception.code, "invalid_live_result")

        evidence = {
            "game_id": "mortal_shell_2",
            "game_build": "25478144",
            "adapter_id": "questlog.ms2.ue4ss",
            "single_player": True,
            "offline": True,
            "emergency_stopped": False,
        }
        for capability_id, parameters, result in (
            ("ms2.gloom_tax", {"current_gloom_percent": 25}, tax),
            ("ms2.gloom_annihilation", {}, annihilation),
        ):
            ticket = {
                "ticket_id": f"ticket-{capability_id}",
                "idempotency_key": f"key-{capability_id}",
                "capability_id": capability_id,
                "required_runtime_mode": "live",
                "required_adapter_version": "native-last-stand-1",
                "parameters": parameters,
            }
            _validate_receipt({
                "schema_version": 1,
                "ticket_id": ticket["ticket_id"],
                "idempotency_key": ticket["idempotency_key"],
                "capability_id": capability_id,
                "outcome": "applied",
                "code": "ok",
                "executed_at": 1_800_000_000,
                "safe_state_evidence": evidence,
                "result": result,
                "signature": "verified-before-this-validation-step",
            }, ticket, {})

    def test_terminal_unreserved_ticket_gets_non_replay_success_ack(self):
        acknowledgement = _terminal_receipt_acknowledgement({
            "ticket_id": "ticket-caf94074218f2c42de0969f6c0e786b6",
            "status": "indeterminate",
            "settlement_status": "unreserved",
            "last_receipt_error": "receipt_contract_pending",
        })
        self.assertEqual(acknowledgement, {
            "duplicate": True,
            "settlement": "unreserved",
            "reconciled": True,
            "terminal": True,
            "code": "receipt_contract_pending",
        })
        self.assertIsNone(_terminal_receipt_acknowledgement({
            "status": "queued", "settlement_status": "unreserved",
        }))

    def test_runtime_rejects_invalid_verified_capabilities(self):
        runtime = {
            "protocol_version": 1,
            "client_version": QUESTLINK_CLIENT_VERSION,
            "game_id": "mortal_shell_2",
            "game_build": "25478144",
            "adapter_id": "questlog.ms2.ue4ss",
            "adapter_version": "native-last-stand-1",
            "runtime_mode": "live",
        }
        for capabilities in (
            "ms2.second_wind",
            ["ms2.second_wind", "ms2.second_wind"],
            ["other.arbitrary_command"],
            ["ms2.arbitrary_command"],
            ["ms2.not_in_the_full_70_contract"],
            ["ms2.gloom_guard"],
        ):
            with self.subTest(capabilities=capabilities):
                with self.assertRaises(QuestLinkServiceError) as raised:
                    _validated_runtime({
                        **runtime,
                        "verified_capabilities": capabilities,
                    })
                self.assertEqual(
                    raised.exception.code, "invalid_verified_capabilities"
                )

    def test_current_76_catalog_defaults_match_the_live_ticket_contract(self):
        actions = load_ms2_action_catalog()["actions"]
        self.assertEqual(len(actions), 76)
        self.assertEqual(
            {action["capability_id"] for action in actions},
            set(MORTAL_SHELL_2_LIVE_ACTION_CONTRACTS),
        )
        for action in actions:
            with self.subTest(capability_id=action["capability_id"]):
                self.assertEqual(
                    validate_mortal_shell_2_live_capability(
                        action["capability_id"], action["parameters"],
                    ),
                    action["parameters"],
                )
        self.assertEqual(
            next(
                action["parameters"] for action in actions
                if action["capability_id"] == "ms2.active_pickup_lock"
            ),
            {"slot": "active", "duration_seconds": 120},
        )
        with self.assertRaises(QuestLinkValidationError) as raised:
            validate_mortal_shell_2_live_capability(
                "ms2.harden_refresh", {},
            )
        self.assertEqual(raised.exception.code, "capability_not_allowed")
        with self.assertRaises(QuestLinkValidationError) as raised:
            validate_mortal_shell_2_live_capability(
                "ms2.gloom_guard", {"uses": 1, "duration_seconds": 300},
            )
        self.assertEqual(raised.exception.code, "capability_not_allowed")

    def test_r25_accepts_only_bundled_parameter_choices(self):
        self.assertEqual(
            validate_mortal_shell_2_live_capability(
                "ms2.iron_skin",
                {"damage_reduction_percent": 5, "duration_seconds": 180},
            ),
            {"damage_reduction_percent": 5, "duration_seconds": 180},
        )
        self.assertEqual(
            validate_mortal_shell_2_live_capability(
                "ms2.contextual_hud", {"duration_seconds": 120},
            ),
            {"duration_seconds": 120},
        )
        for parameters in (
            {"damage_reduction_percent": 7, "duration_seconds": 180},
            {"damage_reduction_percent": 5, "duration_seconds": 181},
            {"damage_reduction_percent": 5},
            {"damage_reduction_percent": 5, "duration_seconds": 180, "lua": "x"},
        ):
            with self.subTest(parameters=parameters):
                with self.assertRaises(QuestLinkValidationError) as raised:
                    validate_mortal_shell_2_live_capability(
                        "ms2.iron_skin", parameters,
                    )
                self.assertEqual(
                    raised.exception.code, "invalid_capability_parameters"
                )

    def test_r26_remaining_native_bindings_require_exact_applied_proof(self):
        safe_evidence = {
            "game_id": "mortal_shell_2",
            "game_build": "25478144",
            "adapter_id": "questlog.ms2.ue4ss",
            "single_player": True,
            "offline": True,
            "emergency_stopped": False,
        }
        parameters = {
            "ms2.recover_lost_gloom": {"loss_scope": "most_recent_death"},
            "ms2.shell_ability_refresh": {"ability": "equipped_primary"},
        }
        results = {
            "ms2.recover_lost_gloom": {
                "loss_scope": "most_recent_death",
                "gloom_before": 100,
                "gloom_after": 150,
                "gloom_restored": 50,
            },
            "ms2.shell_ability_refresh": {
                "ability": "equipped_primary",
                "cooldown_count_before": 1,
                "cooldown_count_after": 0,
                "native_effect": "GE_ActiveShellAbilityCooldown",
            },
        }
        invalid_results = {
            "ms2.recover_lost_gloom": {
                **results["ms2.recover_lost_gloom"],
                "gloom_after": 149,
            },
            "ms2.shell_ability_refresh": {
                **results["ms2.shell_ability_refresh"],
                "cooldown_count_after": 1,
            },
        }
        for capability_id, result in results.items():
            ticket = {
                "ticket_id": "ticket-binding",
                "idempotency_key": "binding-1",
                "capability_id": capability_id,
                "parameters": parameters[capability_id],
                "required_runtime_mode": "live",
            }
            receipt = {
                "schema_version": 1,
                "ticket_id": "ticket-binding",
                "idempotency_key": "binding-1",
                "capability_id": capability_id,
                "outcome": "applied",
                "code": "ok",
                "executed_at": 1_800_000_000,
                "safe_state_evidence": safe_evidence,
                "result": result,
                "signature": "verified-before-this-validation-step",
            }
            with self.subTest(capability_id=capability_id):
                _validate_receipt(receipt, ticket, {})
                with self.assertRaises(QuestLinkServiceError) as raised:
                    _validate_receipt({
                        **receipt, "result": {**result, "unexpected": True},
                    }, ticket, {})
                self.assertEqual(raised.exception.code, "invalid_live_result")
                with self.assertRaises(QuestLinkServiceError) as raised:
                    _validate_receipt({
                        **receipt, "result": invalid_results[capability_id],
                    }, ticket, {})
                self.assertEqual(raised.exception.code, "invalid_live_result")

    def test_r25_rejected_admin_action_reenables_only_its_own_button(self):
        template = (
            Path(__file__).resolve().parent
            / "questlog_web/templates/questlog_web/stream_arena_control.html"
        ).read_text(encoding="utf-8")
        self.assertIn(
            "questlinkTestsInFlight.delete(capabilityId)", template,
        )
        self.assertIn(
            "questlinkTestsInFlight.has(button.dataset.questlinkTest)", template,
        )
        self.assertIn(
            "finishQuestlinkTest(capabilityId);", template,
        )
        self.assertNotIn("cruelFateToggle", template)

    def test_r25_generic_applied_receipt_families_are_fail_closed(self):
        def validate(capability_id, parameters, result):
            ticket = {
                "ticket_id": "ticket-r25-family",
                "idempotency_key": "r25-family-1",
                "capability_id": capability_id,
                "parameters": parameters,
                "required_runtime_mode": "live",
            }
            receipt = {
                "schema_version": 1,
                "ticket_id": ticket["ticket_id"],
                "idempotency_key": ticket["idempotency_key"],
                "capability_id": capability_id,
                "outcome": "applied",
                "code": "ok",
                "executed_at": 1_800_000_000,
                "safe_state_evidence": {
                    "game_id": "mortal_shell_2",
                    "game_build": "25478144",
                    "adapter_id": "questlog.ms2.ue4ss",
                    "single_player": True,
                    "offline": True,
                    "emergency_stopped": False,
                },
                "result": result,
                "signature": "verified-before-this-validation-step",
            }
            _validate_receipt(receipt, ticket, {})
            with self.assertRaises(QuestLinkServiceError):
                _validate_receipt({
                    **receipt,
                    "result": {**result, "unexpected_field": True},
                }, ticket, {})

        validate(
            "ms2.iron_skin",
            {"damage_reduction_percent": 10, "duration_seconds": 120},
            {
                "capability_id": "ms2.iron_skin",
                "duration_seconds": 120,
                "expires_at": 1_800_000_120,
                "effect_count": 1,
                "native_effects": ["GE_Generic_DamageReduction"],
                "magnitude_percent": 10,
            },
        )
        validate(
            "ms2.cleanse",
            {"statuses": "all_removable"},
            {
                "capability_id": "ms2.cleanse",
                "effect_count": 1,
                "native_effects": ["GE_ClearAnyStatusEffects"],
            },
        )
        validate(
            "ms2.resolve_surge",
            {"resolve_percent": 50},
            {
                "capability_id": "ms2.resolve_surge",
                "maximum": 100,
                "resource_after": 75,
                "resource_before": 25,
                "resource_changed": 50,
            },
        )
        validate(
            "ms2.greater_second_wind",
            {"health_percent": 25},
            {
                "health_before": 40,
                "health_after": 65,
                "maximum_health": 100,
                "health_restored": 25,
            },
        )

    def test_r26_12_warden_stone_receipt_proves_exact_four_strike_native_flow(self):
        ticket = {
            "ticket_id": "ticket-warden-frost",
            "idempotency_key": "warden-frost-1",
            "capability_id": "ms2.frost_infusion",
            "parameters": {"element": "frost", "duration_seconds": 120},
            "required_runtime_mode": "live",
        }
        result = {
            "capability_id": "ms2.frost_infusion",
            "critical_hits_only": False,
            "duration_seconds": 120,
            "element": "frost",
            "expires_at": 1_800_000_120,
            "family": "melee",
            "level": 1,
            "native_effects": [
                "GE_Unlock_Elemental_Weapon_Frost",
                "GE_Unlock_WeaponBuff",
                "GA_Melee_InflictElemental",
            ],
            "resolve_cost_bypassed": 30,
            "tarstone_name": "Warden's Stone",
            "use_unit": "strikes",
            "uses": 4,
        }
        receipt = {
            "schema_version": 1,
            "ticket_id": ticket["ticket_id"],
            "idempotency_key": ticket["idempotency_key"],
            "capability_id": ticket["capability_id"],
            "outcome": "applied",
            "code": "ok",
            "executed_at": 1_800_000_000,
            "safe_state_evidence": {
                "game_id": "mortal_shell_2",
                "game_build": "25478144",
                "adapter_id": "questlog.ms2.ue4ss",
                "single_player": True,
                "offline": True,
                "emergency_stopped": False,
            },
            "result": result,
            "signature": "verified-before-this-validation-step",
        }
        _validate_receipt(receipt, ticket, {})
        for invalid in (
            {**result, "uses": 3},
            {**result, "resolve_cost_bypassed": 0},
            {**result, "native_effects": result["native_effects"][:2]},
            {**result, "native_effects": list(reversed(result["native_effects"]))},
        ):
            with self.subTest(result=invalid):
                with self.assertRaises(QuestLinkServiceError) as raised:
                    _validate_receipt({**receipt, "result": invalid}, ticket, {})
                self.assertEqual(raised.exception.code, "invalid_live_result")

    def test_live_second_wind_receipt_proves_the_exact_heal(self):
        ticket = {
            "ticket_id": "ticket-live",
            "idempotency_key": "live-1",
            "capability_id": "ms2.second_wind",
            "parameters": {"health_percent": 15},
            "required_runtime_mode": "live",
            "required_adapter_version": "native-last-stand-1",
        }
        receipt = {
            "schema_version": 1,
            "ticket_id": "ticket-live",
            "idempotency_key": "live-1",
            "capability_id": "ms2.second_wind",
            "outcome": "applied",
            "code": "ok",
            "executed_at": 1_800_000_000,
            "safe_state_evidence": {
                "game_id": "mortal_shell_2",
                "game_build": "25478144",
                "adapter_id": "questlog.ms2.ue4ss",
                "adapter_version": "second-wind-1",
                "single_player": True,
                "offline": True,
                "emergency_stopped": False,
            },
            "result": {
                "health_before": 40,
                "health_after": 48.1,
                "maximum_health": 54,
                "health_restored": 8.1,
            },
            "signature": "verified-before-this-validation-step",
        }
        _validate_receipt(receipt, ticket, {})
        with self.assertRaises(QuestLinkServiceError) as raised:
            _validate_receipt({
                **receipt,
                "client_build": "v17",
                "result": {**receipt["result"], "binding_revision": 2},
            }, ticket, {})
        self.assertEqual(raised.exception.code, "invalid_live_result")
        with self.assertRaises(QuestLinkServiceError) as raised:
            _validate_receipt({
                **receipt,
                "result": {**receipt["result"], "health_after": 49},
            }, ticket, {})
        self.assertEqual(raised.exception.code, "invalid_live_result")

        rejected = {
            **receipt,
            "outcome": "rejected",
            "code": "execution_failed",
            "safe_state_evidence": {
                **receipt["safe_state_evidence"],
                "adapter_version": "client-reported-version",
            },
            "result": {},
        }
        _validate_receipt(rejected, ticket, {})

        _validate_receipt({
            **receipt,
            "safe_state_evidence": {
                **receipt["safe_state_evidence"],
                "adapter_version": "client-internal-r12",
            },
        }, ticket, {})
        _validate_receipt({
            **receipt,
            "safe_state_evidence": {
                key: value
                for key, value in receipt["safe_state_evidence"].items()
                if key != "adapter_version"
            },
        }, ticket, {})

        historical = {
            **receipt,
            "safe_state_evidence": {"adapter_version": "immutable-old-value"},
            "result": {},
        }
        _validate_receipt(
            historical, ticket, {}, terminal_refund=True,
        )

    def test_hide_damage_numbers_uses_a_strict_settings_lease(self):
        self.assertEqual(
            validate_mortal_shell_2_live_capability(
                "ms2.hide_damage_numbers", {"duration_seconds": 60},
            ),
            {"duration_seconds": 60},
        )
        with self.assertRaises(QuestLinkValidationError):
            validate_mortal_shell_2_live_capability(
                "ms2.hide_damage_numbers", {"duration_seconds": 45},
            )

        ticket = {
            "ticket_id": "ticket-hide-numbers",
            "idempotency_key": "hide-numbers-1",
            "capability_id": "ms2.hide_damage_numbers",
            "required_runtime_mode": "live",
            "required_adapter_version": "native-last-stand-1",
            "parameters": {"duration_seconds": 60},
        }
        receipt = {
            "schema_version": 1,
            "ticket_id": ticket["ticket_id"],
            "idempotency_key": ticket["idempotency_key"],
            "capability_id": ticket["capability_id"],
            "outcome": "applied",
            "code": "ok",
            "executed_at": 1_800_000_000,
            "safe_state_evidence": {
                "game_id": "mortal_shell_2",
                "game_build": "25478144",
                "adapter_id": "questlog.ms2.ue4ss",
                "single_player": True,
                "offline": True,
                "emergency_stopped": False,
            },
            "result": {
                "capability_id": "ms2.hide_damage_numbers",
                "duration_seconds": 60,
                "expires_at": 12345.5,
                "lease_id": "0123456789abcdef0123456789abcdef",
                "setting_group": "damage_numbers",
                "previous_values": {"DamageNumbers": 2},
                "applied_values": {"DamageNumbers": 0},
                "restore_values": {"DamageNumbers": 2},
            },
            "signature": "verified-before-this-validation-step",
        }
        _validate_receipt(receipt, ticket, {})
        with self.assertRaises(QuestLinkServiceError) as raised:
            _validate_receipt({
                **receipt,
                "result": {**receipt["result"], "duration_seconds": 30},
            }, ticket, {})
        self.assertEqual(raised.exception.code, "invalid_live_result")
        with self.assertRaises(QuestLinkServiceError):
            _validate_receipt({
                **receipt,
                "result": {
                    **receipt["result"],
                    "applied_values": {"DamageNumbers": False},
                },
            }, ticket, {})

    def test_questlink_routes_are_registered(self):
        expected = {
            "/api/questlink/auth/exchange/": "api_questlink_auth_exchange",
            "/api/questlink/devices/": "api_questlink_devices",
            "/api/questlink/devices/revoke-all/": "api_questlink_devices_revoke_all",
            "/api/questlink/devices/windows-00112233445566778899aabbccddeeff/revoke/": "api_questlink_account_device_revoke",
            "/v1/questlink/tickets/next": "api_questlink_ticket_next",
            "/v1/questlink/receipts": "api_questlink_receipts",
            "/v1/questlink/devices/revoke": "api_questlink_device_revoke",
        }
        for path, name in expected.items():
            with self.subTest(path=path):
                self.assertEqual(resolve(path).url_name, name)

    def test_auth_request_requires_questlink_and_pkce_s256(self):
        self.assertEqual(
            validate_auth_request(
                state=self.state,
                code_challenge=self.challenge,
                code_challenge_method="S256",
                client=QUESTLINK_CLIENT,
            ),
            (self.state, self.challenge),
        )
        with self.assertRaises(QuestLinkServiceError):
            validate_auth_request(
                state=self.state,
                code_challenge=self.challenge,
                code_challenge_method="plain",
                client=QUESTLINK_CLIENT,
            )

    def test_revoke_payload_is_versioned_and_bound_to_authenticated_device(self):
        device_id = "windows-00112233445566778899aabbccddeeff"
        payload = {
            "protocol_version": 1,
            "client_version": QUESTLINK_CLIENT_VERSION,
            "device_id": device_id,
        }
        self.assertEqual(
            _validated_revoke_payload(
                payload, authenticated_device_id=device_id
            ),
            payload,
        )
        for invalid in (
            {},
            {**payload, "unknown": True},
            {**payload, "protocol_version": 2},
            {**payload, "client_version": QUESTLINK_CLIENT_VERSION + 1},
            {**payload, "device_id": "windows-ffeeddccbbaa99887766554433221100"},
        ):
            with self.subTest(payload=invalid):
                with self.assertRaises(QuestLinkServiceError):
                    _validated_revoke_payload(
                        invalid, authenticated_device_id=device_id
                    )

    def test_poll_delivery_uses_the_exact_client_envelope(self):
        response = _ticket_delivery({"ticket_id": "ticket-001"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            __import__("json").loads(response.content),
            {"ticket": {"ticket_id": "ticket-001"}},
        )
        self.assertEqual(response["Cache-Control"], "no-store")

    def test_logged_out_questlink_auth_preserves_pkce_parameters(self):
        request = self.factory.get("/listener/auth/", {
            "client": QUESTLINK_CLIENT,
            "state": self.state,
            "code_challenge": self.challenge,
            "code_challenge_method": "S256",
        })
        request.session = {}
        response = listener_auth_page(request)

        self.assertEqual(response.status_code, 302)
        self.assertIn("client%3Dquestlink-windows", response.url)
        self.assertIn("code_challenge%3D", response.url)

    def test_unknown_desktop_client_cannot_fall_back_to_listener_auth(self):
        request = self.factory.get("/listener/auth/", {
            "client": "unknown-desktop",
            "state": self.state,
            "code_challenge": self.challenge,
            "code_challenge_method": "S256",
        })
        request.session = {"web_user_id": 42}
        response = listener_auth_page(request)

        self.assertEqual(response.status_code, 409)
        self.assertEqual(
            __import__("json").loads(response.content)["error"],
            "unsupported_client",
        )

    def test_credential_encryption_round_trip(self):
        key = Fernet.generate_key().decode("ascii")
        secret = b"z" * 32
        with patch.dict(os.environ, {
            "QUESTLINK_CREDENTIAL_ENCRYPTION_KEY": key,
        }):
            encrypted = encrypt_signing_secret(secret)
            self.assertNotIn(secret.decode("ascii"), encrypted)
            self.assertEqual(decrypt_signing_secret(encrypted), secret)

    def test_exchange_consumes_grant_and_returns_bound_credentials(self):
        from app.questlog_web.questlink_protocol import pkce_s256_challenge

        verifier = "V" * 43
        grant = {
            "id": 7,
            "user_id": 42,
            "state_hash": __import__("hashlib").sha256(
                self.state.encode("utf-8")
            ).hexdigest(),
            "pkce_challenge": pkce_s256_challenge(verifier),
            "client": QUESTLINK_CLIENT,
            "expires_at": 1_800_000_060,
            "consumed_at": None,
            "username": "Ryven",
        }
        db = _ExchangeDB(grant)
        key = Fernet.generate_key().decode("ascii")
        with patch.dict(os.environ, {
            "QUESTLINK_CREDENTIAL_ENCRYPTION_KEY": key,
        }):
            result = exchange_auth_grant(
                db,
                code="A" * 43,
                code_verifier=verifier,
                state=self.state,
                device_id="windows-00112233445566778899aabbccddeeff",
                device_name="QuestLink Windows",
                client=QUESTLINK_CLIENT,
                client_version=QUESTLINK_CLIENT_VERSION,
                now=1_800_000_000,
            )
        self.assertTrue(result["ok"])
        self.assertEqual(result["username"], "Ryven")
        self.assertEqual(
            result["device_id"],
            "windows-00112233445566778899aabbccddeeff",
        )
        self.assertTrue(result["device_token"].startswith("qlt_"))
        self.assertTrue(result["signing_secret"])
        self.assertTrue(any(
            "UPDATE web_questlink_auth_grants" in sql for sql, _ in db.calls
        ))

    def test_exchange_endpoint_rejects_non_json_without_database_access(self):
        request = self.factory.post(
            "/api/questlink/auth/exchange/", data="not-json",
            content_type="text/plain",
        )
        response = api_questlink_auth_exchange(request)
        self.assertEqual(response.status_code, 415)
        self.assertEqual(
            __import__("json").loads(response.content)["error"],
            "unsupported_media_type",
        )

    def test_signed_device_request_is_authenticated_once(self):
        secret = b"q" * 32
        key = Fernet.generate_key().decode("ascii")
        body = b'{"protocol_version":1}'
        signed = sign_device_request(
            secret=secret,
            method="POST",
            path="/v1/questlink/tickets/next",
            timestamp=1_800_000_000,
            nonce="bm9uY2Utbm9uY2Utbm9uY2U",
            device_id="windows-00112233445566778899aabbccddeeff",
            body=body,
        )
        request = self.factory.post(
            "/v1/questlink/tickets/next",
            data=body,
            content_type="application/json",
            HTTP_AUTHORIZATION="Bearer qlt_" + "A" * 43,
            HTTP_X_QUESTLINK_DEVICE=(
                "windows-00112233445566778899aabbccddeeff"
            ),
            HTTP_X_QUESTLINK_TIMESTAMP="1800000000",
            HTTP_X_QUESTLINK_NONCE="bm9uY2Utbm9uY2Utbm9uY2U",
            HTTP_X_QUESTLINK_BODY_SHA256=signed["body_sha256"],
            HTTP_X_QUESTLINK_SIGNATURE=signed["signature"],
        )
        with patch.dict(os.environ, {
            "QUESTLINK_CREDENTIAL_ENCRYPTION_KEY": key,
        }):
            encrypted = encrypt_signing_secret(secret)
            db = _DeviceDB(encrypted)
            device = authenticate_device_request(
                db, request, now=1_800_000_000,
            )
            self.assertEqual(device["id"], 9)
            with self.assertRaises(QuestLinkServiceError) as raised:
                authenticate_device_request(db, request, now=1_800_000_000)
        self.assertEqual(raised.exception.code, "request_replayed")

    def test_zero_cost_simulator_ticket_is_signed_and_queued(self):
        secret = b"q" * 32
        key = Fernet.generate_key().decode("ascii")
        with patch.dict(os.environ, {
            "QUESTLINK_CREDENTIAL_ENCRYPTION_KEY": key,
        }):
            db = _QueueDB(encrypt_signing_secret(secret))
            ticket = queue_simulator_ticket(
                db,
                device_id="windows-00112233445566778899aabbccddeeff",
                capability_id="ms2.second_wind",
                parameters={"health_percent": 15},
                now=1_800_000_000,
            )
        self.assertEqual(ticket["hero_points_reserved"], 0)
        self.assertEqual(ticket["expires_at"], 1_800_000_060)
        self.assertIsNotNone(db.insert)
        self.assertEqual(db.insert["device_record_id"], 9)
        self.assertIn('"signature"', db.insert["ticket_json"])
