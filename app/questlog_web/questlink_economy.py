"""Atomic Hero Point reservation and receipt settlement for QuestLink."""

from __future__ import annotations

import json
import time
from typing import Any, Mapping

from sqlalchemy import text


TERMINAL_SETTLEMENTS = frozenset({"charged", "refunded", "unreserved"})
REFUND_OUTCOMES = frozenset({"rejected", "indeterminate"})


class QuestLinkEconomyError(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _validated_amount(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise QuestLinkEconomyError(
            "invalid_hero_point_reservation",
            "The Hero Point reservation must be an integer.",
            400,
        )
    if value < 0 or value > 100_000:
        raise QuestLinkEconomyError(
            "invalid_hero_point_reservation",
            "The Hero Point reservation is outside its safe range.",
            400,
        )
    return value


def reserve_ticket_hero_points(
    db,
    *,
    ticket_record_id: int,
    ticket_id: str,
    web_user_id: int,
    amount: int,
    stream_session_id: int | None = None,
    stream_encounter_id: int | None = None,
    now: int | None = None,
) -> dict[str, Any]:
    """Deduct one ticket reservation and create its unique settlement row."""
    current = int(time.time()) if now is None else int(now)
    reserved = _validated_amount(amount)
    user = db.execute(text(
        "SELECT id, COALESCE(hero_points, 0) AS hero_points FROM web_users "
        "WHERE id=:user_id LIMIT 1 FOR UPDATE"
    ), {"user_id": int(web_user_id)}).mappings().first()
    if not user:
        raise QuestLinkEconomyError(
            "viewer_account_not_found", "The viewer account was not found.", 404
        )
    balance = int(user["hero_points"] or 0)
    if balance < reserved:
        raise QuestLinkEconomyError(
            "insufficient_hero_points",
            f"This action needs {reserved} Hero Points but the viewer has {balance}.",
        )

    reservation_ref = f"qlr:{ticket_id}" if reserved else None
    settlement_status = "reserved" if reserved else "unreserved"
    db.execute(text(
        "INSERT INTO web_questlink_ticket_settlements "
        "(ticket_record_id, ticket_id, web_user_id, stream_session_id, "
        "stream_encounter_id, hero_points_reserved, status, "
        "reservation_ledger_ref, created_at) VALUES "
        "(:ticket_record_id, :ticket_id, :user_id, :stream_session_id, "
        ":stream_encounter_id, :reserved, :status, :reservation_ref, :now)"
    ), {
        "ticket_record_id": int(ticket_record_id),
        "ticket_id": str(ticket_id),
        "user_id": int(web_user_id),
        "stream_session_id": stream_session_id,
        "stream_encounter_id": stream_encounter_id,
        "reserved": reserved,
        "status": settlement_status,
        "reservation_ref": reservation_ref,
        "now": current,
    })
    if reserved:
        db.execute(text(
            "UPDATE web_users SET hero_points=hero_points-:amount "
            "WHERE id=:user_id"
        ), {"amount": reserved, "user_id": int(web_user_id)})
        db.execute(text(
            "INSERT INTO web_hero_point_events "
            "(user_id, action_type, points, source, ref_id, created_at) VALUES "
            "(:user_id, 'questlink_reserve', :points, 'questlink', :ref_id, :now)"
        ), {
            "user_id": int(web_user_id),
            "points": -reserved,
            "ref_id": reservation_ref,
            "now": current,
        })
    db.execute(text(
        "UPDATE web_questlink_tickets SET settlement_status=:status "
        "WHERE id=:ticket_record_id"
    ), {"status": settlement_status, "ticket_record_id": int(ticket_record_id)})
    return {
        "status": settlement_status,
        "hero_points_reserved": reserved,
        "hero_points_balance": balance - reserved,
    }


def _settlement_row(db, ticket_record_id: int):
    return db.execute(text(
        "SELECT id, ticket_record_id, ticket_id, web_user_id, "
        "stream_session_id, stream_encounter_id, hero_points_reserved, "
        "status, reservation_ledger_ref, settlement_ledger_ref, "
        "overlay_event_id FROM web_questlink_ticket_settlements "
        "WHERE ticket_record_id=:ticket_record_id LIMIT 1 FOR UPDATE"
    ), {"ticket_record_id": int(ticket_record_id)}).mappings().first()


def ticket_settlement_status(db, ticket_record_id: int, fallback="unreserved") -> str:
    row = db.execute(text(
        "SELECT status FROM web_questlink_ticket_settlements "
        "WHERE ticket_record_id=:ticket_record_id LIMIT 1"
    ), {"ticket_record_id": int(ticket_record_id)}).scalar()
    return str(row or fallback)


def _refund_reserved(db, settlement: Mapping[str, Any], now: int) -> dict[str, Any]:
    amount = _validated_amount(int(settlement["hero_points_reserved"] or 0))
    if settlement["status"] == "refunded":
        return {"status": "refunded", "hero_points_refunded": amount}
    if settlement["status"] != "reserved":
        return {"status": str(settlement["status"]), "hero_points_refunded": 0}

    user_id = int(settlement["web_user_id"])
    db.execute(text(
        "SELECT id FROM web_users WHERE id=:user_id LIMIT 1 FOR UPDATE"
    ), {"user_id": user_id}).first()
    refund_ref = f"qlf:{settlement['ticket_id']}"
    db.execute(text(
        "UPDATE web_users SET hero_points=COALESCE(hero_points, 0)+:amount "
        "WHERE id=:user_id"
    ), {"amount": amount, "user_id": user_id})
    db.execute(text(
        "INSERT INTO web_hero_point_events "
        "(user_id, action_type, points, source, ref_id, created_at) VALUES "
        "(:user_id, 'questlink_refund', :points, 'questlink', :ref_id, :now)"
    ), {
        "user_id": user_id,
        "points": amount,
        "ref_id": refund_ref,
        "now": now,
    })
    db.execute(text(
        "UPDATE web_questlink_ticket_settlements SET status='refunded', "
        "settlement_ledger_ref=:ref_id, settled_at=:now WHERE id=:settlement_id"
    ), {
        "ref_id": refund_ref,
        "now": now,
        "settlement_id": settlement["id"],
    })
    return {"status": "refunded", "hero_points_refunded": amount}


def settle_ticket_receipt(
    db,
    *,
    ticket: Mapping[str, Any],
    receipt: Mapping[str, Any],
    now: int | None = None,
) -> dict[str, Any]:
    """Charge or refund exactly once, then emit a receipt-gated Meld event."""
    current = int(time.time()) if now is None else int(now)
    settlement = _settlement_row(db, int(ticket["id"]))
    if not settlement:
        return {"status": "unreserved", "hero_points_refunded": 0}
    reserved = _validated_amount(int(settlement["hero_points_reserved"] or 0))
    if reserved != int(ticket["hero_points_reserved"] or 0):
        raise QuestLinkEconomyError(
            "settlement_binding_mismatch",
            "The ticket reservation does not match its settlement.",
        )
    if settlement["status"] == "refunded" and receipt["outcome"] == "applied":
        raise QuestLinkEconomyError(
            "settlement_already_refunded",
            "This ticket expired or was rejected and its Hero Points were refunded.",
        )
    if settlement["status"] in TERMINAL_SETTLEMENTS and not (
        settlement["status"] == "unreserved" and receipt["outcome"] == "applied"
        and settlement["stream_session_id"] and not settlement["overlay_event_id"]
    ):
        return {
            "status": str(settlement["status"]),
            "hero_points_refunded": reserved if settlement["status"] == "refunded" else 0,
        }

    if receipt["outcome"] in REFUND_OUTCOMES:
        result = _refund_reserved(db, settlement, current)
        db.execute(text(
            "UPDATE web_questlink_tickets SET settlement_status=:status "
            "WHERE id=:ticket_record_id"
        ), {"status": result["status"], "ticket_record_id": ticket["id"]})
        return result
    if receipt["outcome"] != "applied":
        raise QuestLinkEconomyError(
            "unsupported_receipt_outcome", "The receipt outcome cannot be settled."
        )

    final_status = "charged" if reserved else "unreserved"
    overlay_event_id = settlement["overlay_event_id"]
    if settlement["stream_session_id"] and not overlay_event_id:
        session = db.execute(text(
            "SELECT id, status FROM web_stream_sessions WHERE id=:session_id LIMIT 1"
        ), {"session_id": settlement["stream_session_id"]}).mappings().first()
        if session:
            presentation = {
                "ms2.second_wind": {
                    "reward_name": "Second Wind",
                    "effect": "worldtree",
                    "rarity": "Heroic",
                    "tagline": "The veil answers. Life surges back into the fight.",
                    "sound_cue": "worldtree",
                    "invocation_verb": "TURNED THE TIDE WITH",
                },
                "ms2.cruel_fate": {
                    "reward_name": "Cruel Fate",
                    "effect": "scarlet_moon",
                    "rarity": "Cursed",
                    "tagline": "Mercy is sealed. The next moments belong to fate.",
                    "sound_cue": "scarlet_moon",
                    "invocation_verb": "UNLEASHED",
                },
            }.get(str(ticket["capability_id"]), {
                "reward_name": "QuestLink Invocation",
                "effect": "hero_summoning",
                "rarity": "Heroic",
                "tagline": "A viewer changed the course of the game.",
                "sound_cue": "hero_summoning",
                "invocation_verb": "INVOKED",
            })
            payload = {
                "source": "questlink",
                **presentation,
                "ticket_id": ticket["ticket_id"],
                "capability_id": ticket["capability_id"],
                "viewer_display_name": ticket.get("viewer_display_name") or "Viewer",
                "display_name": ticket.get("viewer_display_name") or "Viewer",
                "platform": "QuestLog",
                "duration_ms": 6500,
                "outcome": "applied",
                "result_code": receipt["code"],
                "result": dict(receipt["result"]),
                "hero_points_cost": reserved,
                "settlement": final_status,
                "test_only": session["status"] == "testing",
            }
            inserted = db.execute(text(
                "INSERT INTO web_stream_overlay_events "
                "(session_id, encounter_id, event_type, payload_json, created_at) "
                "VALUES (:session_id, :encounter_id, 'stream_reward_redeemed', "
                ":payload_json, :now)"
            ), {
                "session_id": settlement["stream_session_id"],
                "encounter_id": settlement["stream_encounter_id"],
                "payload_json": json.dumps(
                    payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
                ),
                "now": current,
            })
            overlay_event_id = getattr(inserted, "lastrowid", None)

    settlement_ref = f"qlc:{settlement['ticket_id']}"
    db.execute(text(
        "UPDATE web_questlink_ticket_settlements SET status=:status, "
        "settlement_ledger_ref=:settlement_ref, overlay_event_id=:overlay_event_id, "
        "settled_at=:now WHERE id=:settlement_id"
    ), {
        "status": final_status,
        "settlement_ref": settlement_ref,
        "overlay_event_id": overlay_event_id,
        "now": current,
        "settlement_id": settlement["id"],
    })
    db.execute(text(
        "UPDATE web_questlink_tickets SET settlement_status=:status "
        "WHERE id=:ticket_record_id"
    ), {"status": final_status, "ticket_record_id": ticket["id"]})
    return {
        "status": final_status,
        "hero_points_refunded": 0,
        "overlay_event_id": overlay_event_id,
    }


def expire_and_refund_tickets(
    db, *, device_record_id: int | None = None, now: int | None = None
) -> dict[str, int]:
    """Expire outstanding tickets and refund every still-reserved balance."""
    current = int(time.time()) if now is None else int(now)
    device_clause = " AND t.device_record_id=:device_id" if device_record_id else ""
    params = {"now": current}
    if device_record_id:
        params["device_id"] = int(device_record_id)
    rows = db.execute(text(
        "SELECT t.id, t.ticket_id, s.id AS settlement_id, s.web_user_id, "
        "s.hero_points_reserved, s.status AS settlement_status, "
        "s.reservation_ledger_ref, s.settlement_ledger_ref, "
        "s.stream_session_id, s.stream_encounter_id, s.overlay_event_id "
        "FROM web_questlink_tickets t LEFT JOIN web_questlink_ticket_settlements s "
        "ON s.ticket_record_id=t.id WHERE t.status IN ('queued','delivered') "
        "AND t.expires_at<:now" + device_clause + " FOR UPDATE"
    ), params).mappings().all()
    refunded = 0
    for row in rows:
        if row["settlement_id"] and row["settlement_status"] == "reserved":
            settlement = {
                "id": row["settlement_id"],
                "ticket_id": row["ticket_id"],
                "web_user_id": row["web_user_id"],
                "hero_points_reserved": row["hero_points_reserved"],
                "status": row["settlement_status"],
            }
            result = _refund_reserved(db, settlement, current)
            refunded += int(result["hero_points_refunded"] or 0)
        db.execute(text(
            "UPDATE web_questlink_tickets SET status='expired', completed_at=:now, "
            "settlement_status=CASE WHEN settlement_status='reserved' "
            "THEN 'refunded' ELSE settlement_status END WHERE id=:ticket_id"
        ), {"now": current, "ticket_id": row["id"]})
    return {"expired": len(rows), "hero_points_refunded": refunded}
