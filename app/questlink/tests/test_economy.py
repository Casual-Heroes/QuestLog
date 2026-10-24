import json
import os
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.test import SimpleTestCase

from app.questlog_web.questlink_economy import (
    MS2_ACTIONS,
    OVERLAY_ANIMATION_DURATION_MS,
    OVERLAY_DELIVERY_TTL_SECONDS,
    QuestLinkEconomyError,
    _game_invocation_presentation,
    expire_and_refund_tickets,
    reserve_ticket_hero_points,
    settle_ticket_receipt,
)
from app.questlog_web.ms2_invocation_copy import MS2_INVOCATION_COPY
from app.questlog_web.questlink_service import (
    QuestLinkServiceError,
    encrypt_signing_secret,
    queue_stream_hero_point_ticket,
)


class _Mappings:
    def __init__(self, *, first=None, all_rows=None):
        self._first = first
        self._all = list(all_rows or [])

    def first(self):
        return self._first

    def all(self):
        return self._all


class _Result:
    def __init__(
        self, *, mapping=None, all_rows=None, scalar=None, row=None,
        rowcount=1, lastrowid=None,
    ):
        self._mapping = mapping
        self._all_rows = all_rows
        self._scalar = scalar
        self._row = row
        self.rowcount = rowcount
        self.lastrowid = lastrowid

    def mappings(self):
        return _Mappings(first=self._mapping, all_rows=self._all_rows)

    def scalar(self):
        return self._scalar

    def first(self):
        return self._row

    def fetchone(self):
        return self._row


class _EconomyDB:
    def __init__(
        self, *, balance=100, settlement=None, session=None, expired=None,
        device=None, stream_session=None,
    ):
        self.balance = balance
        self.settlement = settlement
        self.session = session
        self.expired = list(expired or [])
        self.device = device
        self.stream_session = stream_session
        self.calls = []
        self.ticket_insert = None
        self._next_ticket_id = 401
        self._next_overlay_id = 901

    def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        values = dict(params or {})
        self.calls.append((sql, values))
        if "SELECT id, COALESCE(hero_points" in sql:
            return _Result(mapping={"id": values["user_id"], "hero_points": self.balance})
        if "FROM web_questlink_ticket_settlements" in sql and "FOR UPDATE" in sql:
            return _Result(mapping=self.settlement)
        if "FROM web_stream_sessions WHERE id" in sql and "owner_user_id" not in sql:
            return _Result(mapping=self.session)
        if "FROM web_questlink_tickets t LEFT JOIN" in sql:
            return _Result(all_rows=self.expired)
        if "SELECT d.id, d.user_id, d.device_id" in sql:
            return _Result(mapping=self.device)
        if "SELECT ticket_json FROM web_questlink_tickets" in sql:
            return _Result(scalar=None)
        if "owner_user_id" in sql and "FROM web_stream_sessions" in sql:
            return _Result(mapping=self.stream_session)
        if "INSERT INTO web_questlink_tickets" in sql:
            self.ticket_insert = values
            return _Result(lastrowid=self._next_ticket_id)
        if "INSERT INTO web_stream_overlay_events" in sql:
            return _Result(lastrowid=self._next_overlay_id)
        if "SELECT id FROM web_users" in sql:
            return _Result(row=(values["user_id"],))
        return _Result()

    def matching(self, fragment):
        return [(sql, params) for sql, params in self.calls if fragment in sql]


def _settlement(*, status="reserved", amount=25, stream_session_id=77):
    return {
        "id": 51,
        "ticket_record_id": 401,
        "ticket_id": "ticket-test",
        "web_user_id": 42,
        "stream_session_id": stream_session_id,
        "stream_encounter_id": 88,
        "hero_points_reserved": amount,
        "status": status,
        "reservation_ledger_ref": "qlr:ticket-test" if amount else None,
        "settlement_ledger_ref": None,
        "overlay_event_id": None,
    }


def _ticket(*, amount=25):
    return {
        "id": 401,
        "ticket_id": "ticket-test",
        "capability_id": "ms2.second_wind",
        "hero_points_reserved": amount,
        "viewer_display_name": "Ryven",
    }


def _receipt(outcome="applied"):
    return {
        "outcome": outcome,
        "code": "applied" if outcome == "applied" else "safe_state_rejected",
        "result": {
            "health_before": 500,
            "health_after": 650,
            "maximum_health": 1000,
            "health_restored": 150,
        },
    }


class QuestLinkEconomyTests(SimpleTestCase):
    def test_reservation_debits_balance_and_writes_negative_ledger(self):
        db = _EconomyDB(balance=100)
        result = reserve_ticket_hero_points(
            db,
            ticket_record_id=401,
            ticket_id="ticket-test",
            web_user_id=42,
            amount=25,
            stream_session_id=77,
            now=1_800_000_000,
        )
        self.assertEqual(result["status"], "reserved")
        self.assertEqual(result["hero_points_balance"], 75)
        debit = db.matching("UPDATE web_users SET hero_points=hero_points-")
        self.assertEqual(debit[0][1]["amount"], 25)
        ledger = db.matching("'questlink_reserve'")
        self.assertEqual(ledger[0][1]["points"], -25)

    def test_reservation_refuses_insufficient_balance_before_debit(self):
        db = _EconomyDB(balance=10)
        with self.assertRaises(QuestLinkEconomyError) as raised:
            reserve_ticket_hero_points(
                db,
                ticket_record_id=401,
                ticket_id="ticket-test",
                web_user_id=42,
                amount=25,
            )
        self.assertEqual(raised.exception.code, "insufficient_hero_points")
        self.assertFalse(db.matching("UPDATE web_users SET hero_points="))

    def test_applied_receipt_charges_and_emits_one_meld_event(self):
        db = _EconomyDB(
            settlement=_settlement(),
            session={"id": 77, "status": "active"},
        )
        result = settle_ticket_receipt(
            db, ticket=_ticket(), receipt=_receipt(), now=1_800_000_010
        )
        self.assertEqual(result["status"], "charged")
        self.assertEqual(result["overlay_event_id"], 901)
        self.assertFalse(db.matching("'questlink_refund'"))
        events = db.matching("INSERT INTO web_stream_overlay_events")
        self.assertEqual(len(events), 1)
        payload = json.loads(events[0][1]["payload_json"])
        self.assertEqual(payload["viewer_display_name"], "Ryven")
        self.assertEqual(payload["display_name"], "Ryven")
        self.assertEqual(payload["reward_name"], "Second Wind")
        self.assertEqual(payload["effect"], "worldtree")
        self.assertEqual(payload["viewer_title"], "QuestLog Hero")
        self.assertEqual(payload["hero_points_cost"], 25)
        self.assertFalse(payload["test_only"])
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["status"], "applied")
        self.assertEqual(payload["game"], "mortal_shell_2")
        self.assertEqual(payload["mode"], "souls")
        self.assertEqual(payload["presentation_mode"], "premade")
        self.assertEqual(payload["ability_name"], "Second Wind")
        self.assertEqual(payload["action"]["category"], "health")
        self.assertEqual(
            payload["action"]["description"],
            "Restore 15% of the active life state's maximum health, capped at "
            "maximum; MS2's native HealPlayer dispatcher selects Shell or "
            "Dark Form healing and presentation.",
        )
        self.assertEqual(payload["value_label"], "+150 HP RESTORED")
        self.assertEqual(payload["action"], payload["fallback_action"])
        self.assertEqual(payload["duration_ms"], OVERLAY_ANIMATION_DURATION_MS)
        self.assertEqual(
            payload["expires_at"], 1_800_000_010 + OVERLAY_DELIVERY_TTL_SECONDS
        )
        self.assertIn("'game_invocation'", events[0][0])

    def test_every_catalog_action_has_a_complete_meld_fallback(self):
        self.assertTrue(MS2_ACTIONS)
        self.assertEqual(set(MS2_INVOCATION_COPY), set(MS2_ACTIONS))
        for capability_id, definition in MS2_ACTIONS.items():
            with self.subTest(capability_id=capability_id):
                presentation = _game_invocation_presentation(
                    capability_id, {}, "dynamic"
                )
                action = presentation["action"]
                self.assertEqual(
                    action["ability_name"], definition["label"]
                )
                self.assertNotEqual(action["ability_name"], "QuestLink Invocation")
                for field in (
                    "headline", "ability_name", "category", "description",
                    "flavor_text", "value_label",
                    "theme_color", "secondary_color", "sigil_icon", "sound_effect",
                ):
                    self.assertTrue(action[field], f"{capability_id}: {field}")
                fallback = presentation["fallback_action"]
                self.assertEqual(
                    (fallback["headline"], fallback["flavor_text"]),
                    MS2_INVOCATION_COPY[capability_id],
                )
                self.assertNotEqual(action, presentation["fallback_action"])

    def test_dynamic_presentation_keeps_an_immediate_premade_fallback(self):
        db = _EconomyDB(
            settlement=_settlement(),
            session={
                "id": 77,
                "status": "active",
                "invocation_presentation_mode": "dynamic",
            },
        )
        settle_ticket_receipt(
            db, ticket=_ticket(), receipt=_receipt(), now=1_800_000_010
        )
        event = db.matching("INSERT INTO web_stream_overlay_events")[0]
        payload = json.loads(event[1]["payload_json"])
        self.assertEqual(payload["presentation_mode"], "dynamic")
        self.assertEqual(payload["render_mode"], "dynamic")
        self.assertFalse(payload["fallback_used"])
        self.assertNotEqual(payload["action"], payload["fallback_action"])
        self.assertEqual(
            payload["action"]["headline"], "RESTORED THE SHELL WITH"
        )
        self.assertIn("150 health", payload["action"]["flavor_text"])

    def test_martyrs_edge_presentation_does_not_call_cleanup_timeout_a_buff_lifetime(self):
        presentation = _game_invocation_presentation(
            "ms2.frost_infusion",
            {
                "duration_seconds": 120,
                "effect_count": 3,
                "magnitude_percent": 4,
            },
            "dynamic",
        )
        self.assertEqual(
            presentation["action"]["value_label"], "NEXT 4 MELEE STRIKES"
        )
        self.assertIn(
            "next four connected melee strikes",
            presentation["action"]["flavor_text"],
        )
        self.assertNotIn("120 seconds", presentation["action"]["flavor_text"])

    def test_cruel_fate_identifies_the_viewer_as_a_harbinger(self):
        db = _EconomyDB(
            settlement=_settlement(),
            session={"id": 77, "status": "active"},
        )
        ticket = _ticket()
        ticket["capability_id"] = "ms2.cruel_fate"
        settle_ticket_receipt(db, ticket=ticket, receipt=_receipt(), now=1_800_000_010)
        event = db.matching("INSERT INTO web_stream_overlay_events")[0]
        payload = json.loads(event[1]["payload_json"])
        self.assertEqual(payload["viewer_title"], "QuestLog Harbinger")

    def test_rejected_receipt_refunds_without_meld_event(self):
        db = _EconomyDB(settlement=_settlement())
        result = settle_ticket_receipt(
            db, ticket=_ticket(), receipt=_receipt("rejected"), now=1_800_000_010
        )
        self.assertEqual(result, {"status": "refunded", "hero_points_refunded": 25})
        credit = db.matching("COALESCE(hero_points, 0)+:amount")
        self.assertEqual(credit[0][1]["amount"], 25)
        self.assertEqual(len(db.matching("'questlink_refund'")), 1)
        self.assertFalse(db.matching("INSERT INTO web_stream_overlay_events"))

    def test_refunded_ticket_acknowledges_late_applied_receipt_without_charge(self):
        db = _EconomyDB(settlement=_settlement(status="refunded"))
        result = settle_ticket_receipt(
            db, ticket=_ticket(), receipt=_receipt()
        )
        self.assertEqual(result, {
            "status": "refunded",
            "hero_points_refunded": 25,
            "reconciled": True,
        })
        self.assertFalse(db.matching("INSERT INTO web_stream_overlay_events"))

    def test_expiry_refunds_reserved_ticket_once(self):
        expired = {
            "id": 401,
            "ticket_id": "ticket-test",
            "settlement_id": 51,
            "web_user_id": 42,
            "hero_points_reserved": 25,
            "settlement_status": "reserved",
            "reservation_ledger_ref": "qlr:ticket-test",
            "settlement_ledger_ref": None,
            "stream_session_id": 77,
            "stream_encounter_id": 88,
            "overlay_event_id": None,
        }
        db = _EconomyDB(expired=[expired])
        result = expire_and_refund_tickets(db, now=1_800_000_100)
        self.assertEqual(result, {"expired": 1, "hero_points_refunded": 25})
        self.assertEqual(len(db.matching("'questlink_refund'")), 1)
        self.assertEqual(len(db.matching("SET status='expired'")), 1)

    def test_testing_stream_queues_zero_cost_but_receipt_gated_ticket(self):
        secret = b"q" * 32
        key = Fernet.generate_key().decode("ascii")
        with patch.dict(os.environ, {"QUESTLINK_CREDENTIAL_ENCRYPTION_KEY": key}):
            db = _EconomyDB(
                balance=5,
                device={
                    "id": 9,
                    "user_id": 7,
                    "device_id": "windows-00112233445566778899aabbccddeeff",
                    "signing_secret_encrypted": encrypt_signing_secret(secret),
                },
                stream_session={
                    "id": 77,
                    "public_id": "stream-test",
                    "owner_user_id": 7,
                    "status": "testing",
                    "active_mode": "souls",
                    "allow_stream_rewards": 1,
                    "active_encounter_id": 88,
                },
            )
            ticket = queue_stream_hero_point_ticket(
                db,
                device_id="windows-00112233445566778899aabbccddeeff",
                web_user_id=42,
                stream_session_id=77,
                request_id="reward-test-001",
                capability_id="ms2.second_wind",
                parameters={"health_percent": 15},
                hero_points_cost=50,
                viewer_display_name="Ryven",
                now=1_800_000_000,
            )
        self.assertEqual(ticket["hero_points_reserved"], 0)
        self.assertIsNotNone(db.ticket_insert)
        self.assertFalse(db.matching("UPDATE web_users SET hero_points=hero_points-"))
        settlements = db.matching("INSERT INTO web_questlink_ticket_settlements")
        self.assertEqual(settlements[0][1]["status"], "unreserved")

    def test_test_economy_live_target_queues_zero_hp_live_ticket(self):
        secret = b"q" * 32
        key = Fernet.generate_key().decode("ascii")
        now = 1_800_000_000
        with patch.dict(os.environ, {"QUESTLINK_CREDENTIAL_ENCRYPTION_KEY": key}):
            db = _EconomyDB(
                balance=75,
                device={
                    "id": 9,
                    "user_id": 7,
                    "device_id": "windows-00112233445566778899aabbccddeeff",
                    "signing_secret_encrypted": encrypt_signing_secret(secret),
                    "last_runtime_at": now,
                    "last_runtime_mode": "live",
                    "last_game_build": "25478144",
                    "last_adapter_version": "native-last-stand-1",
                    "last_verified_capabilities_json": json.dumps([
                        "ms2.second_wind",
                    ]),
                },
                stream_session={
                    "id": 77,
                    "public_id": "stream-live-test",
                    "owner_user_id": 7,
                    "status": "active",
                    "active_mode": "souls",
                    "allow_stream_rewards": 1,
                    "active_encounter_id": 88,
                },
            )
            ticket = queue_stream_hero_point_ticket(
                db,
                device_id="windows-00112233445566778899aabbccddeeff",
                web_user_id=42,
                stream_session_id=77,
                request_id="economy-live-zero-001",
                capability_id="ms2.second_wind",
                parameters={"health_percent": 15},
                hero_points_cost=0,
                viewer_display_name="Ryven",
                required_runtime_mode="live",
                now=now,
            )
        self.assertEqual(ticket["hero_points_reserved"], 0)
        self.assertEqual(db.ticket_insert["runtime_mode"], "live")
        self.assertEqual(db.ticket_insert["adapter_version"], "native-last-stand-1")
        self.assertFalse(db.matching("UPDATE web_users SET hero_points=hero_points-"))
        settlements = db.matching("INSERT INTO web_questlink_ticket_settlements")
        self.assertEqual(settlements[0][1]["status"], "unreserved")

    def test_r24_9_testable_roster_does_not_elevate_production(self):
        secret = b"q" * 32
        key = Fernet.generate_key().decode("ascii")
        now = 1_800_000_000
        with patch.dict(os.environ, {"QUESTLINK_CREDENTIAL_ENCRYPTION_KEY": key}):
            base_device = {
                "id": 9,
                "user_id": 7,
                "device_id": "windows-00112233445566778899aabbccddeeff",
                "signing_secret_encrypted": encrypt_signing_secret(secret),
                "last_runtime_at": now,
                "last_runtime_mode": "live",
                "last_game_build": "25478144",
                "last_adapter_version": "native-last-stand-1",
                "last_verified_capabilities_json": json.dumps(["ms2.second_wind"]),
                "last_testable_capabilities_json": json.dumps([
                    "ms2.second_wind", "ms2.bottomless_resolve",
                ]),
            }
            rejected_db = _EconomyDB(device=dict(base_device))
            with self.assertRaises(QuestLinkServiceError) as raised:
                queue_stream_hero_point_ticket(
                    rejected_db,
                    device_id=base_device["device_id"],
                    web_user_id=42,
                    stream_session_id=77,
                    request_id="r249-production-isolation",
                    capability_id="ms2.bottomless_resolve",
                    parameters={"duration_seconds": 6},
                    hero_points_cost=450,
                    viewer_display_name="Ryven",
                    required_runtime_mode="live",
                    required_capability_tier="verified",
                    now=now,
                )
            self.assertEqual(raised.exception.code, "capability_not_verified")

            allowed_db = _EconomyDB(
                device=dict(base_device),
                stream_session={
                    "id": 77,
                    "public_id": "stream-live-test",
                    "owner_user_id": 7,
                    "status": "active",
                    "active_mode": "souls",
                    "allow_stream_rewards": 1,
                    "active_encounter_id": 88,
                },
            )
            ticket = queue_stream_hero_point_ticket(
                allowed_db,
                device_id=base_device["device_id"],
                web_user_id=42,
                stream_session_id=77,
                request_id="r249-test-roster",
                capability_id="ms2.bottomless_resolve",
                parameters={"duration_seconds": 6},
                hero_points_cost=0,
                viewer_display_name="Ryven",
                required_runtime_mode="live",
                required_capability_tier="testable",
                now=now,
            )
        self.assertEqual(ticket["hero_points_reserved"], 0)
        self.assertEqual(allowed_db.ticket_insert["capability_tier"], "testable")

    def test_r24_10_allows_severed_actions_but_blocks_dead_and_repeat_eject(self):
        secret = b"q" * 32
        key = Fernet.generate_key().decode("ascii")
        now = 1_800_000_000
        session = {
            "id": 77, "public_id": "stream-live-test", "owner_user_id": 7,
            "status": "active", "active_mode": "souls",
            "allow_stream_rewards": 1, "active_encounter_id": 88,
        }
        with patch.dict(os.environ, {"QUESTLINK_CREDENTIAL_ENCRYPTION_KEY": key}):
            base_device = {
                "id": 9, "user_id": 7,
                "device_id": "windows-00112233445566778899aabbccddeeff",
                "signing_secret_encrypted": encrypt_signing_secret(secret),
                "last_runtime_at": now, "last_runtime_mode": "live",
                "last_game_build": "25478144",
                "last_adapter_version": "native-last-stand-1",
                "last_verified_capabilities_json": json.dumps([
                    "ms2.second_wind", "ms2.shell_eject",
                ]),
                "last_testable_capabilities_json": json.dumps([
                    "ms2.second_wind", "ms2.shell_eject",
                ]),
            }
            severed_device = {
                **base_device,
                "last_life_state_json": json.dumps({
                    "game_state": "severed", "player_object_available": True,
                    "current_health": 0, "maximum_health": 105,
                    "shell_severed": True,
                }),
            }
            allowed_db = _EconomyDB(
                device=severed_device, stream_session=session,
            )
            ticket = queue_stream_hero_point_ticket(
                allowed_db, device_id=base_device["device_id"], web_user_id=42,
                stream_session_id=77, request_id="r2410-severed-heal",
                capability_id="ms2.second_wind",
                parameters={"health_percent": 15}, hero_points_cost=0,
                viewer_display_name="Ryven", required_runtime_mode="live",
                now=now,
            )
            self.assertEqual(ticket["capability_id"], "ms2.second_wind")

            for state, capability_id, request_id in (
                ("dead", "ms2.second_wind", "r2410-dead"),
                ("severed", "ms2.shell_eject", "r2410-repeat-eject"),
            ):
                blocked_device = {
                    **base_device,
                    "last_life_state_json": json.dumps({
                        "game_state": state,
                        "player_object_available": True,
                        "current_health": 0, "maximum_health": 105,
                        "shell_severed": state == "severed",
                    }),
                }
                blocked_db = _EconomyDB(
                    device=blocked_device, stream_session=session,
                )
                with self.subTest(state=state, capability_id=capability_id):
                    with self.assertRaises(QuestLinkServiceError) as raised:
                        queue_stream_hero_point_ticket(
                            blocked_db, device_id=base_device["device_id"],
                            web_user_id=42, stream_session_id=77,
                            request_id=request_id, capability_id=capability_id,
                            parameters=(
                                {"health_percent": 15}
                                if capability_id == "ms2.second_wind" else {}
                            ),
                            hero_points_cost=0, viewer_display_name="Ryven",
                            required_runtime_mode="live", now=now,
                        )
                    self.assertEqual(raised.exception.code, "invalid_game_state")

    def test_live_ticket_rejects_roster_from_an_old_adapter_heartbeat(self):
        secret = b"q" * 32
        key = Fernet.generate_key().decode("ascii")
        now = 1_800_000_000
        with patch.dict(os.environ, {"QUESTLINK_CREDENTIAL_ENCRYPTION_KEY": key}):
            db = _EconomyDB(
                device={
                    "id": 9,
                    "user_id": 7,
                    "device_id": "windows-00112233445566778899aabbccddeeff",
                    "signing_secret_encrypted": encrypt_signing_secret(secret),
                    "last_runtime_at": now,
                    "last_runtime_mode": "live",
                    "last_game_build": "25478144",
                    "last_adapter_version": "life-state-1-5",
                    "last_verified_capabilities_json": json.dumps([
                        "ms2.shell_eject",
                    ]),
                },
            )
            with self.assertRaises(QuestLinkServiceError) as raised:
                queue_stream_hero_point_ticket(
                    db,
                    device_id="windows-00112233445566778899aabbccddeeff",
                    web_user_id=42,
                    stream_session_id=77,
                    request_id="old-heartbeat-rejected-001",
                    capability_id="ms2.shell_eject",
                    parameters={},
                    hero_points_cost=0,
                    viewer_display_name="Ryven",
                    required_runtime_mode="live",
                    now=now,
                )
        self.assertEqual(raised.exception.code, "capability_not_verified")
        self.assertIsNone(db.ticket_insert)

    def test_gloom_ticket_still_requires_fresh_heartbeat_membership(self):
        secret = b"q" * 32
        key = Fernet.generate_key().decode("ascii")
        now = 1_800_000_000
        cases = (
            (now - 21, ["ms2.gloom_tax"], "stale"),
            (now, ["ms2.second_wind"], "missing"),
        )
        for heartbeat_at, capabilities, label in cases:
            with self.subTest(label=label), patch.dict(
                os.environ, {"QUESTLINK_CREDENTIAL_ENCRYPTION_KEY": key}
            ):
                db = _EconomyDB(device={
                    "id": 9,
                    "user_id": 7,
                    "device_id": "windows-00112233445566778899aabbccddeeff",
                    "signing_secret_encrypted": encrypt_signing_secret(secret),
                    "last_runtime_at": heartbeat_at,
                    "last_runtime_mode": "live",
                    "last_game_build": "25478144",
                    "last_adapter_version": "native-last-stand-1",
                    "last_verified_capabilities_json": json.dumps(capabilities),
                })
                with self.assertRaises(QuestLinkServiceError) as raised:
                    queue_stream_hero_point_ticket(
                        db,
                        device_id="windows-00112233445566778899aabbccddeeff",
                        web_user_id=42,
                        stream_session_id=77,
                        request_id=f"gloom-heartbeat-{label}",
                        capability_id="ms2.gloom_tax",
                        parameters={"current_gloom_percent": 25},
                        hero_points_cost=0,
                        viewer_display_name="Ryven",
                        required_runtime_mode="live",
                        now=now,
                    )
                self.assertEqual(raised.exception.code, "capability_not_verified")
                self.assertIsNone(db.ticket_insert)

    def test_explicit_economy_test_reserves_points_in_testing_mode(self):
        secret = b"q" * 32
        key = Fernet.generate_key().decode("ascii")
        with patch.dict(os.environ, {"QUESTLINK_CREDENTIAL_ENCRYPTION_KEY": key}):
            db = _EconomyDB(
                balance=75,
                device={
                    "id": 9,
                    "user_id": 7,
                    "device_id": "windows-00112233445566778899aabbccddeeff",
                    "signing_secret_encrypted": encrypt_signing_secret(secret),
                },
                stream_session={
                    "id": 77,
                    "public_id": "stream-test",
                    "owner_user_id": 7,
                    "status": "testing",
                    "active_mode": "souls",
                    "allow_stream_rewards": 1,
                    "active_encounter_id": 88,
                },
            )
            ticket = queue_stream_hero_point_ticket(
                db,
                device_id="windows-00112233445566778899aabbccddeeff",
                web_user_id=42,
                stream_session_id=77,
                request_id="economy-test-001",
                capability_id="ms2.second_wind",
                parameters={"health_percent": 15},
                hero_points_cost=50,
                viewer_display_name="Ryven",
                charge_during_testing=True,
                now=1_800_000_000,
            )
        self.assertEqual(ticket["hero_points_reserved"], 50)
        debit = db.matching("UPDATE web_users SET hero_points=hero_points-")
        self.assertEqual(debit[0][1]["amount"], 50)
        settlements = db.matching("INSERT INTO web_questlink_ticket_settlements")
        self.assertEqual(settlements[0][1]["status"], "reserved")
