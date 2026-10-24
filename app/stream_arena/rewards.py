"""Transactional settlement of verified stream-arena Hero Point rewards."""

from __future__ import annotations

from datetime import datetime, timezone
import time

from sqlalchemy import text


STREAM_HP_DAILY_CAP = 20
STREAM_HP_ENCOUNTER_CAP = 4


class StreamRewardError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code
        self.message = message


def bounded_stream_reward(requested, earned_today, daily_cap=STREAM_HP_DAILY_CAP):
    requested = max(0, min(int(requested or 0), STREAM_HP_ENCOUNTER_CAP))
    remaining = max(0, int(daily_cap) - max(0, int(earned_today or 0)))
    return min(requested, remaining)


def settle_stream_reward(db, reward_id, now=None, daily_cap=STREAM_HP_DAILY_CAP):
    """Credit one prepared reward inside the caller's database transaction.

    The reward and per-user/day counter are locked before the WebUser balance is
    changed.  Callers must commit only after this function succeeds.
    """
    current = int(now if now is not None else time.time())
    award_day = datetime.fromtimestamp(current, tz=timezone.utc).date().isoformat()
    reward = db.execute(text(
        "SELECT r.id, r.web_user_id, r.hero_points, r.status, r.ledger_ref, "
        "s.rewards_enabled FROM web_stream_rewards r "
        "JOIN web_stream_sessions s ON s.id=r.session_id "
        "WHERE r.id=:reward_id FOR UPDATE"
    ), {"reward_id": int(reward_id)}).mappings().first()
    if not reward:
        raise StreamRewardError("reward_not_found", "Stream reward was not found")
    if reward["status"] == "credited":
        return {
            "status": "already_credited",
            "hero_points_awarded": int(reward["hero_points"] or 0),
        }
    if not bool(reward["rewards_enabled"]):
        return {"status": "rewards_disabled", "hero_points_awarded": 0}
    if reward["status"] != "ready" or reward["web_user_id"] is None:
        return {"status": "identity_pending", "hero_points_awarded": 0}

    requested = int(reward["hero_points"] or 0)
    if requested < 1 or requested > STREAM_HP_ENCOUNTER_CAP:
        raise StreamRewardError(
            "reward_out_of_policy", "Prepared reward exceeds the encounter policy"
        )

    user_id = int(reward["web_user_id"])
    db.execute(text(
        "INSERT IGNORE INTO web_stream_hp_daily "
        "(web_user_id, award_day, hero_points, updated_at) "
        "VALUES (:user_id, :award_day, 0, :now)"
    ), {"user_id": user_id, "award_day": award_day, "now": current})
    daily = db.execute(text(
        "SELECT hero_points FROM web_stream_hp_daily "
        "WHERE web_user_id=:user_id AND award_day=:award_day FOR UPDATE"
    ), {"user_id": user_id, "award_day": award_day}).first()
    earned_today = int(daily[0] or 0) if daily else 0
    amount = bounded_stream_reward(requested, earned_today, daily_cap)
    if amount <= 0:
        db.execute(text(
            "UPDATE web_stream_rewards SET status='capped', hero_points=0 "
            "WHERE id=:reward_id"
        ), {"reward_id": int(reward_id)})
        return {"status": "daily_cap_reached", "hero_points_awarded": 0}

    user = db.execute(text(
        "SELECT id, hero_points FROM web_users WHERE id=:user_id FOR UPDATE"
    ), {"user_id": user_id}).first()
    if not user:
        raise StreamRewardError("user_not_found", "Linked QuestLog user was not found")
    duplicate_ledger = db.execute(text(
        "SELECT id FROM web_hero_point_events WHERE user_id=:user_id "
        "AND action_type='stream_encounter_reward' AND source='stream' "
        "AND ref_id=:ledger_ref LIMIT 1"
    ), {"user_id": user_id, "ledger_ref": reward["ledger_ref"]}).first()
    if duplicate_ledger:
        raise StreamRewardError(
            "ledger_conflict", "The stream reward ledger reference already exists"
        )

    db.execute(text(
        "UPDATE web_users SET hero_points=COALESCE(hero_points, 0)+:amount "
        "WHERE id=:user_id"
    ), {"amount": amount, "user_id": user_id})
    db.execute(text(
        "INSERT INTO web_hero_point_events "
        "(user_id, action_type, points, source, ref_id, created_at) "
        "VALUES (:user_id, 'stream_encounter_reward', :amount, 'stream', "
        ":ledger_ref, :now)"
    ), {
        "user_id": user_id,
        "amount": amount,
        "ledger_ref": reward["ledger_ref"],
        "now": current,
    })
    db.execute(text(
        "UPDATE web_stream_hp_daily SET hero_points=hero_points+:amount, "
        "updated_at=:now WHERE web_user_id=:user_id AND award_day=:award_day"
    ), {
        "amount": amount,
        "now": current,
        "user_id": user_id,
        "award_day": award_day,
    })
    db.execute(text(
        "UPDATE web_stream_rewards SET status='credited', hero_points=:amount, "
        "credited_at=:now WHERE id=:reward_id"
    ), {"amount": amount, "now": current, "reward_id": int(reward_id)})
    return {
        "status": "credited",
        "hero_points_awarded": amount,
        "hero_points_balance": int(user[1] or 0) + amount,
    }
