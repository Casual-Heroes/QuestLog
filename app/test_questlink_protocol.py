from django.test import SimpleTestCase

from app.questlog_web.questlink_protocol import (
    MORTAL_SHELL_2_ADAPTER_ID,
    MORTAL_SHELL_2_BLOCKED_LOADER_ARCHIVES,
    MORTAL_SHELL_2_GAME_ID,
    MORTAL_SHELL_2_PILOT_RUNTIME_TARGET,
    MortalShell2Simulator,
    QuestLinkValidationError,
    assess_mortal_shell_2_runtime,
    build_action_ticket,
    device_body_sha256,
    pkce_s256_challenge,
    sign_device_request,
    sign_execution_receipt,
    verify_action_ticket,
    verify_device_request_signature,
    verify_execution_receipt,
    validate_mortal_shell_2_live_capability,
)


class QuestLinkProtocolTests(SimpleTestCase):
    secret = "test-only-questlink-secret-that-is-long-enough"
    now = 1_800_000_000

    def test_pilot_runtime_is_pinned_separately_from_reference_data(self):
        self.assertEqual(
            MORTAL_SHELL_2_PILOT_RUNTIME_TARGET["steam_build_id"], "25478144"
        )
        self.assertIsNone(
            MORTAL_SHELL_2_PILOT_RUNTIME_TARGET["unreal_engine_version"]
        )
        self.assertEqual(len(MORTAL_SHELL_2_PILOT_RUNTIME_TARGET["executable_sha256"]), 64)

    def test_live_contract_allows_only_fixed_canonical_parameters(self):
        self.assertEqual(
            validate_mortal_shell_2_live_capability(
                "ms2.second_wind", {"health_percent": 15},
            ),
            {"health_percent": 15},
        )
        self.assertEqual(
            validate_mortal_shell_2_live_capability(
                "ms2.shell_last_stand", {"duration_seconds": 8},
            ),
            {"duration_seconds": 8},
        )
        self.assertEqual(
            validate_mortal_shell_2_live_capability(
                "ms2.gloom_rush",
                {"gloom_gain_percent": 20, "duration_seconds": 120},
            ),
            {"gloom_gain_percent": 20, "duration_seconds": 120},
        )
        for capability_id in ("ms2.shell_eject", "ms2.instant_fate"):
            self.assertEqual(
                validate_mortal_shell_2_live_capability(capability_id, {}),
                {},
            )
        for capability_id, parameters in (
            ("ms2.second_wind", {"health_percent": 14}),
            ("ms2.bottomless_resolve", {"duration_seconds": 7}),
            ("ms2.shell_last_stand", {"duration_seconds": 7}),
            ("ms2.gloom_rush", {"gloom_gain_percent": 25, "duration_seconds": 120}),
            ("ms2.shell_eject", {"duration_seconds": 1}),
            ("ms2.instant_fate", {"force": True}),
            ("ms2.cruel_fate", {"duration_seconds": 15}),
        ):
            with self.subTest(capability_id=capability_id):
                with self.assertRaises(QuestLinkValidationError):
                    validate_mortal_shell_2_live_capability(
                        capability_id, parameters,
                    )

    def test_pkce_and_device_request_signature_contract(self):
        verifier = "A" * 43
        self.assertEqual(len(pkce_s256_challenge(verifier)), 43)
        body = b'{"protocol_version":1}'
        secret = b"s" * 32
        signed = sign_device_request(
            secret=secret,
            method="POST",
            path="/v1/questlink/tickets/next",
            timestamp=self.now,
            nonce="bm9uY2Utbm9uY2Utbm9uY2U",
            device_id="windows-00112233445566778899aabbccddeeff",
            body=body,
        )
        self.assertEqual(signed["body_sha256"], device_body_sha256(body))
        verify_device_request_signature(
            secret=secret,
            method="POST",
            path="/v1/questlink/tickets/next",
            query="",
            timestamp=self.now,
            nonce="bm9uY2Utbm9uY2Utbm9uY2U",
            device_id="windows-00112233445566778899aabbccddeeff",
            body=body,
            body_sha256=signed["body_sha256"],
            signature=signed["signature"],
            now=self.now,
        )

    def test_device_request_rejects_body_tampering_and_clock_skew(self):
        body = b"{}"
        secret = b"s" * 32
        values = {
            "secret": secret,
            "method": "POST",
            "path": "/v1/questlink/receipts",
            "timestamp": self.now,
            "nonce": "bm9uY2Utbm9uY2Utbm9uY2U",
            "device_id": "windows-00112233445566778899aabbccddeeff",
            "body": body,
        }
        signed = sign_device_request(**values)
        with self.assertRaises(QuestLinkValidationError) as raised:
            verify_device_request_signature(
                **{**values, "body": b'{"changed":true}'},
                query="",
                body_sha256=signed["body_sha256"],
                signature=signed["signature"],
                now=self.now,
            )
        self.assertEqual(raised.exception.code, "body_hash_mismatch")
        with self.assertRaises(QuestLinkValidationError) as raised:
            verify_device_request_signature(
                **values,
                query="",
                body_sha256=signed["body_sha256"],
                signature=signed["signature"],
                now=self.now + 31,
            )
        self.assertEqual(raised.exception.code, "clock_skew")

    def test_audited_ms2_repack_is_blocked(self):
        blocked_hash = (
            "a2068714708fa7d8e66aecfc75a38eb32e63295c9fade662206f474b46067f39"
        )
        self.assertIn(blocked_hash, MORTAL_SHELL_2_BLOCKED_LOADER_ARCHIVES)

        assessment = assess_mortal_shell_2_runtime(
            steam_build_id="25478144",
            executable_version="++Sparta-Depot+Main+CL93241+1511-CL-0",
            executable_sha256=MORTAL_SHELL_2_PILOT_RUNTIME_TARGET[
                "executable_sha256"
            ],
            loader_archive_sha256=blocked_hash,
            enabled_mods=(
                "CheatManagerEnablerMod",
                "ConsoleEnablerMod",
                "FastTravelAnywhere",
            ),
        )

        self.assertFalse(assessment["eligible"])
        self.assertEqual(
            {row["code"] for row in assessment["blockers"]},
            {"blocked_loader_archive", "unapproved_enabled_mods"},
        )
        self.assertEqual(
            assessment["unapproved_enabled_mods"],
            ["CheatManagerEnablerMod", "ConsoleEnablerMod", "FastTravelAnywhere"],
        )

    def test_unknown_loader_and_wrong_game_binary_fail_closed(self):
        assessment = assess_mortal_shell_2_runtime(
            steam_build_id="25133113",
            executable_version="older-build",
            executable_sha256="0" * 64,
            loader_archive_sha256="1" * 64,
            enabled_mods=(),
        )

        self.assertFalse(assessment["eligible"])
        self.assertEqual(
            {row["code"] for row in assessment["blockers"]},
            {
                "game_build_mismatch",
                "executable_version_mismatch",
                "executable_hash_mismatch",
                "unapproved_loader_archive",
            },
        )

    def ticket(self, capability_id="ms2.second_wind", parameters=None, **updates):
        values = {
            "secret": self.secret,
            "ticket_id": "ticket-001",
            "creator_id": "creator-42",
            "session_id": "session-abc",
            "device_id": "device-windows-stream",
            "adapter_id": MORTAL_SHELL_2_ADAPTER_ID,
            "game_id": MORTAL_SHELL_2_GAME_ID,
            "game_build": MORTAL_SHELL_2_PILOT_RUNTIME_TARGET["steam_build_id"],
            "capability_id": capability_id,
            "parameters": {"health_percent": 15} if parameters is None else parameters,
            "viewer_identity_id": "viewer-99",
            "viewer_display_name": "Ryven Test",
            "hero_points_reserved": 25,
            "idempotency_key": "redeem-001",
            "now": self.now,
        }
        values.update(updates)
        return build_action_ticket(**values)

    def simulator(self, **updates):
        values = {
            "creator_id": "creator-42",
            "session_id": "session-abc",
            "device_id": "device-windows-stream",
            "game_build": MORTAL_SHELL_2_PILOT_RUNTIME_TARGET["steam_build_id"],
        }
        values.update(updates)
        return MortalShell2Simulator(**values)

    def verify(self, ticket, **updates):
        values = {
            "secret": self.secret,
            "expected_creator_id": "creator-42",
            "expected_session_id": "session-abc",
            "expected_device_id": "device-windows-stream",
            "expected_adapter_id": MORTAL_SHELL_2_ADAPTER_ID,
            "expected_game_id": MORTAL_SHELL_2_GAME_ID,
            "expected_game_build": MORTAL_SHELL_2_PILOT_RUNTIME_TARGET[
                "steam_build_id"
            ],
            "now": self.now,
        }
        values.update(updates)
        return verify_action_ticket(ticket, **values)

    def test_signed_ticket_verifies_with_all_bindings(self):
        verified = self.verify(self.ticket())
        self.assertEqual(verified["capability_id"], "ms2.second_wind")
        self.assertEqual(verified["parameters"], {"health_percent": 15})
        self.assertEqual(verified["expires_at"], self.now + 20)

    def test_object_signature_known_vector_uses_compact_sorted_utf8_json(self):
        receipt = {
            "schema_version": 1,
            "ticket_id": "ticket-vector-001",
            "idempotency_key": "idem-vector-001",
            "capability_id": "ms2.second_wind",
            "outcome": "applied",
            "code": "applied",
            "executed_at": self.now,
            "safe_state_evidence": {
                "single_player": True,
                "offline": True,
                "emergency_stopped": False,
                "game_id": "mortal-shell-2",
                "game_build": "25478144",
                "adapter_id": "mortal-shell-2",
            },
            "result": {
                "viewer_display_name": "Ryven ⚔",
                "health_after": 650,
            },
        }
        signed = sign_execution_receipt(receipt, bytes(range(32)))
        self.assertEqual(
            signed["signature"],
            "FoE1iw8KbBrXOF3NfyVCj5rB4s8igb80SxSPS0kBO_s",
        )

    def test_tampered_ticket_fails_before_execution(self):
        ticket = self.ticket()
        ticket["parameters"]["health_percent"] = 20
        with self.assertRaises(QuestLinkValidationError) as raised:
            self.verify(ticket)
        self.assertEqual(raised.exception.code, "invalid_signature")

    def test_ticket_is_bound_to_one_device_and_game_build(self):
        ticket = self.ticket()
        for field, replacement in (
            ("expected_device_id", "other-device"),
            ("expected_game_build", "new-build"),
        ):
            with self.subTest(field=field):
                with self.assertRaises(QuestLinkValidationError) as raised:
                    self.verify(ticket, **{field: replacement})
                self.assertEqual(raised.exception.code, "binding_mismatch")

    def test_expired_ticket_is_rejected(self):
        with self.assertRaises(QuestLinkValidationError) as raised:
            self.verify(self.ticket(), now=self.now + 21)
        self.assertEqual(raised.exception.code, "expired_ticket")

    def test_capabilities_reject_unknown_or_unbounded_parameters(self):
        cases = (
            ("ms2.unknown", {"value": 1}),
            ("ms2.second_wind", {"health_percent": 21}),
            ("ms2.second_wind", {"health_percent": 15, "script": "anything"}),
            ("ms2.cruel_fate", {"duration_seconds": True}),
        )
        for capability_id, parameters in cases:
            with self.subTest(capability_id=capability_id, parameters=parameters):
                with self.assertRaises(QuestLinkValidationError):
                    self.ticket(capability_id, parameters)

    def test_second_wind_applies_once_and_returns_signed_receipt(self):
        simulator = self.simulator(current_health=500, max_health=1000)
        ticket = self.ticket()
        first = simulator.execute(ticket, secret=self.secret, now=self.now)
        second = simulator.execute(ticket, secret=self.secret, now=self.now + 1)

        self.assertEqual(first, second)
        self.assertEqual(first["outcome"], "applied")
        self.assertEqual(first["result"]["applied_health"], 150)
        self.assertEqual(simulator.current_health, 650)
        self.assertEqual(
            verify_execution_receipt(first, self.secret)["ticket_id"], "ticket-001"
        )
        self.assertNotIn("hero_points", first)
        self.assertNotIn("reward", first)

    def test_idempotency_key_cannot_be_reused_for_another_action(self):
        simulator = self.simulator()
        simulator.execute(self.ticket(), secret=self.secret, now=self.now)
        collision = self.ticket(
            "ms2.shell_eject",
            {},
            ticket_id="ticket-002",
        )
        with self.assertRaises(QuestLinkValidationError) as raised:
            simulator.execute(collision, secret=self.secret, now=self.now + 1)
        self.assertEqual(raised.exception.code, "idempotency_collision")

    def test_retired_cruel_fate_simulator_parameters_fail_closed(self):
        with self.assertRaises(QuestLinkValidationError):
            self.ticket(
                "ms2.cruel_fate",
                {"duration_seconds": 30},
                ticket_id="ticket-002",
                idempotency_key="redeem-002",
            )

    def test_adapter_fails_closed_outside_safe_single_player_state(self):
        for simulator in (
            self.simulator(single_player=False),
            self.simulator(offline=False),
            self.simulator(emergency_stopped=True),
        ):
            with self.subTest(simulator=simulator):
                receipt = simulator.execute(
                    self.ticket(), secret=self.secret, now=self.now
                )
                self.assertEqual(receipt["outcome"], "rejected")
                self.assertEqual(simulator.current_health, 500)
