import json
import os
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.test import SimpleTestCase

from app.questlog_web.questlink_economy import (
    QuestLinkEconomyError,
    expire_and_refund_tickets,
    reserve_ticket_hero_points,
    settle_ticket_receipt,
)
from app.questlog_web.questlink_service import (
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
        "result": {"health_before": 500, "health_after": 650},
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
        self.assertEqual(payload["hero_points_cost"], 25)
        self.assertFalse(payload["test_only"])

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

    def test_refunded_ticket_rejects_late_applied_receipt(self):
        db = _EconomyDB(settlement=_settlement(status="refunded"))
        with self.assertRaises(QuestLinkEconomyError) as raised:
            settle_ticket_receipt(db, ticket=_ticket(), receipt=_receipt())
        self.assertEqual(raised.exception.code, "settlement_already_refunded")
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
