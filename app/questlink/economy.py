"""Atomic Hero Point reservation and receipt settlement for QuestLink."""

from __future__ import annotations

import json
import time
from typing import Any, Mapping

from sqlalchemy import text

from app.mortal_shell_2.ms2_action_catalog import ms2_actions_by_id
from app.questlog_web.ms2_invocation_copy import MS2_INVOCATION_COPY


TERMINAL_SETTLEMENTS = frozenset({"charged", "refunded", "unreserved"})
REFUND_OUTCOMES = frozenset({"rejected", "indeterminate"})
MS2_ACTIONS = ms2_actions_by_id()
if set(MS2_INVOCATION_COPY) != set(MS2_ACTIONS):
    missing = sorted(set(MS2_ACTIONS) - set(MS2_INVOCATION_COPY))
    extra = sorted(set(MS2_INVOCATION_COPY) - set(MS2_ACTIONS))
    raise RuntimeError(
        f"Incomplete MS2 invocation copy; missing={missing}, extra={extra}"
    )
OVERLAY_ANIMATION_DURATION_MS = 6500
# Meld browser layers can be suspended while hidden or briefly lose network
# access. Keep applied presentation events replayable for five minutes; the
# execution result remains immutable and execution_id deduplication prevents
# duplicate alerts in a healthy renderer.
OVERLAY_DELIVERY_TTL_SECONDS = 5 * 60


def _display_number(value: Any) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return ""
    rounded = round(float(value), 2)
    return str(int(rounded)) if rounded.is_integer() else str(rounded).rstrip("0").rstrip(".")


def _invocation_value_label(capability_id: str, result: Mapping[str, Any]) -> str:
    if capability_id == "ms2.second_wind":
        restored = _display_number(result.get("health_restored"))
        return f"+{restored} HP RESTORED" if restored else "HEALTH RESTORED"
    if capability_id == "ms2.frost_infusion":
        return "NEXT 4 MELEE STRIKES"
    duration = _display_number(result.get("duration_seconds"))
    if duration:
        return f"{duration} SECONDS"
    if result.get("shell_severed_after") is True:
        return "SHELL SEVERED"
    if result.get("is_dead_or_dying") is True:
        return "FATE CLAIMED"
    return "APPLIED"


def _dynamic_invocation_copy(
    capability_id: str,
    ability_name: str,
    category: str,
    helpful: bool,
    result: Mapping[str, Any],
) -> tuple[str, str]:
    """Build bounded receipt-driven copy without free-form model output."""
    if capability_id == "ms2.second_wind":
        restored = _display_number(result.get("health_restored"))
        before = _display_number(result.get("health_before"))
        after = _display_number(result.get("health_after"))
        if restored and float(result.get("health_restored") or 0) > 0:
            return (
                "RESTORED THE SHELL WITH",
                f"The Shell recovered {restored} health, rising from {before} to {after}.",
            )
        return (
            "ANSWERED THE CALL WITH",
            "The invocation landed, but the Shell was already at maximum health.",
        )
    if capability_id == "ms2.frost_infusion":
        return (
            "ANOINTED MARTYR'S EDGE WITH",
            "Warden's Stone empowers the next four connected melee strikes with native Frost buildup at no Resolve cost.",
        )
    if "gloom_removed" in result:
        removed = _display_number(result.get("gloom_removed")) or "0"
        remaining = _display_number(result.get("gloom_after")) or "0"
        return (
            "TORE THROUGH THE GLOOM WITH",
            f"The rite removed {removed} Gloom and left {remaining} behind.",
        )
    if result.get("shell_severed_after") is True:
        return (
            "TORE YOU FROM THE SHELL WITH",
            "The severing rite took hold; the Foundling survived outside the Shell.",
        )
    if result.get("is_dead_or_dying") is True:
        return (
            "SEALED YOUR FATE WITH",
            "The native death rite was accepted and the normal return now awaits.",
        )
    duration = _display_number(result.get("duration_seconds"))
    if duration:
        return (
            (
                "FORTIFIED THE SHELL WITH"
                if helpful else "AFFLICTED THE SHELL WITH"
            ),
            f"{ability_name} took hold for {duration} seconds in the live game.",
        )
    if category == "settings":
        return (
            "TWISTED REALITY WITH",
            f"{ability_name} altered the live presentation until its verified cleanup.",
        )
    return (
        "TURNED THE TIDE WITH" if helpful else "UNLEASHED",
        f"QuestLink verified {ability_name} against the live game and applied it.",
    )


def _game_invocation_presentation(
    capability_id: str,
    result: Mapping[str, Any],
    requested_mode: str,
) -> dict[str, Any]:
    definition = MS2_ACTIONS.get(capability_id, {})
    alignment = str(definition.get("alignment") or "help")
    helpful = alignment == "help"
    ability_name = str(definition.get("label") or "QuestLink Invocation")[:120]
    category = str(definition.get("category") or "gameplay")[:60]
    description = str(
        definition.get("description") or "A viewer changed the course of the game."
    )[:240]
    curated_headline, curated_flavor = MS2_INVOCATION_COPY.get(
        capability_id,
        ("TURNED THE TIDE WITH" if helpful else "UNLEASHED", description),
    )
    fallback = {
        "headline": curated_headline[:120],
        "ability_name": ability_name,
        "category": category,
        "description": description,
        "flavor_text": curated_flavor[:240],
        "value_label": _invocation_value_label(capability_id, result),
        "theme_color": "#10b981" if helpful else "#dc2626",
        "secondary_color": "#67e8f9" if helpful else "#fb7185",
        "sigil_icon": "tree_life" if category == "health" else (
            "broken_shell" if category == "life_state" else
            "hero_boon" if helpful else "harbinger_curse"
        ),
        "sound_effect": "holy_radiance" if helpful else "dark_impact",
    }
    mode = "dynamic" if requested_mode == "dynamic" else "premade"
    if mode == "premade":
        return {
            "requested_mode": mode,
            "render_mode": "premade",
            "fallback_used": False,
            "action": dict(fallback),
            "fallback_action": dict(fallback),
        }
    if not definition:
        return {
            "requested_mode": mode,
            "render_mode": "premade",
            "fallback_used": True,
            "action": dict(fallback),
            "fallback_action": dict(fallback),
        }
    headline, flavor_text = _dynamic_invocation_copy(
        capability_id, ability_name, category, helpful, result,
    )
    dynamic_action = {
        **fallback,
        "headline": headline,
        "flavor_text": flavor_text[:240],
    }
    return {
        "requested_mode": mode,
        "render_mode": "dynamic",
        "fallback_used": False,
        "action": dynamic_action,
        "fallback_action": dict(fallback),
    }


class QuestLinkEconomyError(Exception):
    def __init__(self, code: str, message: str, status: int = 409):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


def _viewer_overlay_identity(db, web_user_id: int, session: Mapping[str, Any]) -> dict[str, str]:
    """Resolve a platform label and stored profile image for a QuestLink invocation."""
    viewer = db.execute(text(
        "SELECT wu.avatar_url, wu.twitch_id, wu.youtube_channel_id, "
        "cp.avatar_url AS creator_avatar_url, cp.twitch_avatar_url, "
        "cp.youtube_avatar_url, cp.twitch_user_id, "
        "cp.youtube_channel_id AS creator_youtube_channel_id "
        "FROM web_users wu LEFT JOIN web_creator_profiles cp ON cp.user_id=wu.id "
        "WHERE wu.id=:user_id LIMIT 1"
    ), {"user_id": int(web_user_id)}).mappings().first()
    if not viewer:
        return {"platform": "QuestLog", "avatar_url": ""}
    youtube_linked = bool(
        viewer.get("youtube_channel_id") or viewer.get("creator_youtube_channel_id")
    )
    twitch_linked = bool(viewer.get("twitch_id") or viewer.get("twitch_user_id"))
    if bool(session.get("allow_youtube_actions")) and youtube_linked:
        platform = "YouTube"
    elif bool(session.get("allow_twitch_actions")) and twitch_linked:
        platform = "Twitch"
    else:
        platform = "QuestLog"
    platform_avatar = (
        viewer.get("youtube_avatar_url") if platform == "YouTube"
        else viewer.get("twitch_avatar_url") if platform == "Twitch"
        else None
    )
    return {
        "platform": platform,
        "avatar_url": str(
            platform_avatar or viewer.get("creator_avatar_url")
            or viewer.get("avatar_url") or ""
        )[:1000],
    }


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
        return {
            "status": "refunded",
            "hero_points_refunded": reserved,
            "reconciled": True,
        }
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
            "SELECT id, status, allow_twitch_actions, allow_youtube_actions, "
            "invocation_presentation_mode "
            "FROM web_stream_sessions WHERE id=:session_id LIMIT 1"
        ), {"session_id": settlement["stream_session_id"]}).mappings().first()
        if session:
            viewer_identity = _viewer_overlay_identity(
                db, int(settlement["web_user_id"]), session,
            )
            presentation = {
                "ms2.second_wind": {
                    "reward_name": "Second Wind",
                    "effect": "worldtree",
                    "rarity": "Heroic",
                    "tagline": "The veil answers. Life surges back into the fight.",
                    "sound_cue": "worldtree",
                    "invocation_verb": "TURNED THE TIDE WITH",
                    "viewer_title": "QuestLog Hero",
                },
                "ms2.cruel_fate": {
                    "reward_name": "Cruel Fate",
                    "effect": "scarlet_moon",
                    "rarity": "Cursed",
                    "tagline": "Mercy is sealed. The next moments belong to fate.",
                    "sound_cue": "scarlet_moon",
                    "invocation_verb": "UNLEASHED",
                    "viewer_title": "QuestLog Harbinger",
                },
            }.get(str(ticket["capability_id"]), {
                "reward_name": "QuestLink Invocation",
                "effect": "hero_summoning",
                "rarity": "Heroic",
                "tagline": "A viewer changed the course of the game.",
                "sound_cue": "hero_summoning",
                "invocation_verb": "INVOKED",
                "viewer_title": "QuestLog Hero",
            })
            invocation = _game_invocation_presentation(
                str(ticket["capability_id"]),
                receipt["result"],
                str(session.get("invocation_presentation_mode") or "premade"),
            )
            invocation_action = invocation["action"]
            display_name = ticket.get("viewer_display_name") or "Viewer"
            payload = {
                "schema_version": 1,
                "source": "questlink",
                "status": "applied",
                "execution_id": ticket["ticket_id"],
                "game": "mortal_shell_2",
                "mode": "souls",
                **presentation,
                "ticket_id": ticket["ticket_id"],
                "capability_id": ticket["capability_id"],
                "viewer_display_name": display_name,
                "display_name": display_name,
                "platform": viewer_identity["platform"],
                "avatar_url": viewer_identity["avatar_url"],
                # Rendering lasts only a few seconds, but delivery remains
                # valid long enough to survive a brief Meld/network outage.
                "duration_ms": OVERLAY_ANIMATION_DURATION_MS,
                "expires_at": current + OVERLAY_DELIVERY_TTL_SECONDS,
                "outcome": "applied",
                "result_code": receipt["code"],
                "result": dict(receipt["result"]),
                "hero_points_cost": reserved,
                "settlement": final_status,
                "test_only": session["status"] == "testing",
                "presentation_mode": invocation["requested_mode"],
                "render_mode": invocation["render_mode"],
                "fallback_used": invocation["fallback_used"],
                "hero": {
                    "display_name": display_name,
                    "avatar_url": viewer_identity["avatar_url"],
                    "badge": presentation["viewer_title"],
                    "platform": viewer_identity["platform"],
                },
                "action": invocation_action,
                "fallback_action": invocation["fallback_action"],
                "ability_name": invocation_action["ability_name"],
                "headline": invocation_action["headline"],
                "flavor_text": invocation_action["flavor_text"],
                "value_label": invocation_action["value_label"],
                "theme_color": invocation_action["theme_color"],
            }
            inserted = db.execute(text(
                "INSERT INTO web_stream_overlay_events "
                "(session_id, encounter_id, event_type, payload_json, created_at) "
                "VALUES (:session_id, :encounter_id, 'game_invocation', "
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
