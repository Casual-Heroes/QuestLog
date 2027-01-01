"""Durable play-session evidence and deterministic session comparisons.

``sl_collection_sessions`` is the long-lived run/journey record.  A play
session is one sitting inside that run: game opened, played, then stopped.
Keeping the two concepts separate lets QuestLog compare tonight with the
previous sitting without pretending that a respec starts a new run.
"""

from __future__ import annotations

import json
import secrets
import time
from collections import Counter, defaultdict

from sqlalchemy import text

from .soulslike_build_history import snapshot_summary, snapshot_summaries
from .soulslike_run_snapshots import RUN_SEGMENT_TABLE, segment_table_available


PLAY_SESSION_TABLE = "sl_run_play_sessions"
SCHEMA_VERSION = "soulslike.play-session-comparison.v1"
DEBRIEF_SCHEMA_VERSION = "soulslike.play-session-debrief.v1"


DDL = f"""
CREATE TABLE IF NOT EXISTS {PLAY_SESSION_TABLE} (
    id BIGINT NOT NULL AUTO_INCREMENT,
    public_id VARCHAR(32) NOT NULL,
    run_id BIGINT NOT NULL,
    user_id INT NOT NULL,
    game_mode VARCHAR(16) NOT NULL DEFAULT 'vanilla',
    source VARCHAR(24) NOT NULL DEFAULT 'listener',
    status VARCHAR(24) NOT NULL DEFAULT 'running',
    started_at BIGINT NOT NULL,
    ended_at BIGINT NULL,
    death_count_start BIGINT NOT NULL DEFAULT 0,
    death_count_end BIGINT NULL,
    tracked_seconds_start BIGINT NOT NULL DEFAULT 0,
    tracked_seconds_end BIGINT NULL,
    bosses_defeated_start INT NOT NULL DEFAULT 0,
    bosses_defeated_end INT NULL,
    session_survival_seconds BIGINT NULL,
    session_longest_life_seconds BIGINT NULL,
    tracking_health VARCHAR(24) NOT NULL DEFAULT 'recording',
    created_at BIGINT NOT NULL,
    updated_at BIGINT NOT NULL,
    PRIMARY KEY (id),
    UNIQUE KEY uq_sl_play_session_public (public_id),
    INDEX idx_sl_play_session_run (run_id, started_at, ended_at),
    INDEX idx_sl_play_session_owner (user_id, game_mode, started_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""


def _integer(value, default=0):
    try:
        return int(value if value is not None else default)
    except (TypeError, ValueError):
        return default


def _number(value, digits=2):
    return round(float(value), digits) if value is not None else None


def _session_death_total(counter_deaths, recorded_event_deaths):
    """Never let a resettable counter erase durable events from a sitting."""
    return max(0, _integer(counter_deaths), _integer(recorded_event_deaths))


def _duration_label(seconds):
    if seconds is None:
        return "Not recorded"
    seconds = max(0, _integer(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m {secs:02d}s"


def _boss_count(db, run_id):
    return _integer(db.execute(text("""
        SELECT COUNT(*) FROM sl_session_bosses
        WHERE session_id=:run_id
          AND is_defeated=1
    """), {"run_id": run_id}).scalar())


def open_play_session(db, *, run_id, user_id, game_mode, source, started_at):
    """Open one idempotent sitting for a run and snapshot its counters."""
    existing = db.execute(text(f"""
        SELECT public_id FROM {PLAY_SESSION_TABLE}
        WHERE run_id=:run_id AND user_id=:user_id AND ended_at IS NULL
        ORDER BY started_at DESC, id DESC LIMIT 1 FOR UPDATE
    """), {"run_id": run_id, "user_id": user_id}).scalar()
    if existing:
        return existing, False

    run = db.execute(text("""
        SELECT COALESCE(death_count,0), COALESCE(lifetime_playtime_sec,0)
        FROM sl_collection_sessions
        WHERE id=:run_id AND user_id=:user_id LIMIT 1
    """), {"run_id": run_id, "user_id": user_id}).first()
    if not run:
        return None, False

    public_id = secrets.token_urlsafe(15)[:24]
    now = int(started_at or time.time())
    db.execute(text(f"""
        INSERT INTO {PLAY_SESSION_TABLE}
            (public_id, run_id, user_id, game_mode, source, status,
             started_at, death_count_start, tracked_seconds_start,
             bosses_defeated_start, tracking_health, created_at, updated_at)
        VALUES
            (:public_id, :run_id, :user_id, :game_mode, :source, 'running',
             :started_at, :deaths, :tracked, :bosses, 'recording', :now, :now)
    """), {
        "public_id": public_id,
        "run_id": run_id,
        "user_id": user_id,
        "game_mode": (
            game_mode if game_mode in {"err", "early_access"} else "vanilla"
        ),
        "source": source if source in {"listener", "manual"} else "listener",
        "started_at": now,
        "deaths": _integer(run[0]),
        "tracked": _integer(run[1]),
        "bosses": _boss_count(db, run_id),
        "now": now,
    })
    return public_id, True


def close_play_session(
    db, *, run_id, user_id, ended_at, status="completed",
    extra_tracked_seconds=0, survival_seconds=None, longest_life_seconds=None,
    tracking_health="complete",
):
    """Freeze the open sitting before its resettable run counters are cleared."""
    current = db.execute(text(f"""
        SELECT id, public_id, started_at FROM {PLAY_SESSION_TABLE}
        WHERE run_id=:run_id AND user_id=:user_id AND ended_at IS NULL
        ORDER BY started_at DESC, id DESC LIMIT 1 FOR UPDATE
    """), {"run_id": run_id, "user_id": user_id}).first()
    if not current:
        return None, False

    run = db.execute(text("""
        SELECT COALESCE(death_count,0), COALESCE(lifetime_playtime_sec,0),
               COALESCE(total_survival_sec,0), COALESCE(app_longest_sec,0)
        FROM sl_collection_sessions
        WHERE id=:run_id AND user_id=:user_id LIMIT 1
    """), {"run_id": run_id, "user_id": user_id}).first()
    if not run:
        return None, False

    final_end = max(_integer(current[2]), _integer(ended_at, int(time.time())))
    allowed_status = status if status in {
        "completed", "recovered", "abandoned", "run_ended"
    } else "completed"
    db.execute(text(f"""
        UPDATE {PLAY_SESSION_TABLE}
        SET ended_at=:ended_at, status=:status,
            death_count_end=:deaths,
            tracked_seconds_end=:tracked,
            bosses_defeated_end=:bosses,
            session_survival_seconds=:survival,
            session_longest_life_seconds=:longest,
            tracking_health=:health, updated_at=:updated_at
        WHERE id=:id AND ended_at IS NULL
    """), {
        "ended_at": final_end,
        "status": allowed_status,
        "deaths": _integer(run[0]),
        "tracked": _integer(run[1]) + max(0, _integer(extra_tracked_seconds)),
        "bosses": _boss_count(db, run_id),
        "survival": (
            max(0, _integer(survival_seconds))
            if survival_seconds is not None else max(0, _integer(run[2]))
        ),
        "longest": (
            max(0, _integer(longest_life_seconds))
            if longest_life_seconds is not None else max(0, _integer(run[3]))
        ),
        "health": tracking_health,
        "updated_at": int(time.time()),
        "id": current[0],
    })
    return current[1], True


def _builds_used_from_rows(db, play, rows, *, summaries=None, payloads=None):
    """Present overlapping build segments from one run-level batch."""
    effective_end = play["ended_at"] or play["observed_at"]
    rows = [
        row for row in rows
        if _integer(row.get("starts_at")) < effective_end
        and (
            row.get("ends_at") is None
            or _integer(row.get("ends_at")) > _integer(play.get("started_at"))
        )
    ]
    summaries = summaries or {}
    payloads = payloads or {}
    builds = []
    seen = set()
    for row in rows:
        payload = payloads.get(row.get("id"))
        if payload is None:
            try:
                payload = json.loads(row.get("payload_json") or "{}")
            except (TypeError, ValueError, json.JSONDecodeError):
                payload = {}
        key = (row.get("build_id"), row.get("build_version"), row.get("id"))
        if key in seen:
            continue
        seen.add(key)
        if payload and row.get("game_key") == "no_rest_for_the_wicked":
            # Import lazily: the Intelligence module imports this session
            # service only after its own adapter functions are defined.
            from .soulslike_intelligence import _present_build_snapshot
            summary = _present_build_snapshot(
                db,
                payload,
                version=row.get("build_version"),
                captured_at=row.get("starts_at"),
                game="no_rest_for_the_wicked",
                include_detail=False,
                build_id=row.get("build_id"),
                fallback_name=play.get("run_name") or "",
            ) or {}
        elif row.get("game_key") in {"dragons_dogma_2", "enshrouded"}:
            # Wiki planner state has no Elden Ring class or weapon fields.
            summary = {"name": payload.get("name") or play.get("run_name")}
        else:
            summary = summaries.get(row.get("id"))
            if summary is None:
                summary = snapshot_summary(db, payload) if payload else {}
        builds.append({
            "segment_id": _integer(row.get("id")),
            "build_id": _integer(row.get("build_id")),
            "version": (
                _integer(row.get("build_version"))
                if row.get("build_version") is not None else None
            ),
            "name": summary.get("name") or "Recorded build",
            "class_name": summary.get("class_name") or "",
            "level": summary.get("level"),
            "rh1_name": summary.get("rh1_name") or "",
            "lh1_name": summary.get("lh1_name") or "",
            "starts_at": max(play["started_at"], _integer(row.get("starts_at"))),
            "ends_at": min(
                effective_end,
                _integer(row.get("ends_at"), effective_end) or effective_end,
            ),
        })
    return builds


def _builds_used(db, play):
    if not segment_table_available(db):
        return []
    rows = db.execute(text(f"""
        SELECT id, game_key, build_id, build_version, payload_json,
               starts_at, ends_at
        FROM {RUN_SEGMENT_TABLE}
        WHERE session_id=:run_id
          AND starts_at < :effective_end
          AND (ends_at IS NULL OR ends_at > :started_at)
        ORDER BY starts_at, id
    """), {
        "run_id": play["run_id"],
        "started_at": play["started_at"],
        "effective_end": play["ended_at"] or play["observed_at"],
    }).mappings().all()
    return _builds_used_from_rows(db, play, rows)


def _boss_evidence_from_rows(play, deaths, clears):
    """Present one sitting's boss evidence from run-level event batches."""
    effective_end = play["ended_at"] or play["observed_at"]
    started_at = _integer(play.get("started_at"))
    deaths = [
        row for row in deaths
        if started_at <= _integer(row.get("died_at")) <= effective_end
    ]
    clears = [
        row for row in clears
        if started_at <= _integer(row.get("defeated_at")) <= effective_end
    ]
    evidence = defaultdict(lambda: {
        "boss_key": "", "name": "Unknown boss", "deaths": 0,
        "cleared": False, "life_seconds": [],
    })
    for row in deaths:
        identity = str(row.get("boss_key") or row.get("boss_name") or "unknown").strip().lower()
        item = evidence[identity]
        item["boss_key"] = row.get("boss_key") or ""
        item["name"] = row.get("boss_name") or item["name"]
        item["deaths"] += 1
        if row.get("life_duration_sec") is not None:
            item["life_seconds"].append(max(0, _integer(row.get("life_duration_sec"))))
    for row in clears:
        identity = str(row.get("boss_key") or row.get("boss_name") or "unknown").strip().lower()
        item = evidence[identity]
        item["boss_key"] = row.get("boss_key") or ""
        item["name"] = row.get("boss_name") or item["name"]
        item["cleared"] = True
    result = []
    for identity, item in evidence.items():
        lives = item.pop("life_seconds")
        result.append({
            "identity": identity,
            **item,
            "observed_attempts": item["deaths"] + (1 if item["cleared"] else 0),
            "recorded_lives": len(lives),
            "average_survival_seconds": (
                round(sum(lives) / len(lives)) if lives else None
            ),
            "longest_survival_seconds": max(lives) if lives else None,
            "average_survival_label": _duration_label(
                round(sum(lives) / len(lives)) if lives else None
            ),
        })
    return sorted(result, key=lambda item: (-item["deaths"], item["name"].lower()))


def _boss_evidence(db, play):
    effective_end = play["ended_at"] or play["observed_at"]
    deaths = db.execute(text("""
        SELECT boss_key, boss_name, life_duration_sec, died_at
        FROM sl_death_events
        WHERE session_id=:run_id AND died_at>=:started_at
          AND died_at<=:ended_at
        ORDER BY died_at, id
    """), {
        "run_id": play["run_id"],
        "started_at": play["started_at"],
        "ended_at": effective_end,
    }).mappings().all()
    clears = db.execute(text("""
        SELECT boss_key, boss_name, defeated_at
        FROM sl_session_bosses
        WHERE session_id=:run_id AND is_defeated=1
          AND defeated_at>=:started_at AND defeated_at<=:ended_at
        ORDER BY defeated_at, id
    """), {
        "run_id": play["run_id"],
        "started_at": play["started_at"],
        "ended_at": effective_end,
    }).mappings().all()
    return _boss_evidence_from_rows(play, deaths, clears)


def _present_play_session(
    db, row, *, death_rows=None, clear_rows=None, segment_rows=None,
    segment_summaries=None, segment_payloads=None,
):
    play = dict(row)
    play["observed_at"] = _integer(play.get("observed_at"), int(time.time()))
    effective_end = _integer(play.get("ended_at")) or play["observed_at"]
    death_end = (
        play.get("death_count_end")
        if play.get("death_count_end") is not None else play.get("run_deaths")
    )
    tracked_end = (
        play.get("tracked_seconds_end")
        if play.get("tracked_seconds_end") is not None else play.get("run_tracked")
    )
    boss_end = (
        play.get("bosses_defeated_end")
        if play.get("bosses_defeated_end") is not None else play.get("run_bosses")
    )
    counter_deaths = max(
        0,
        _integer(death_end)
        - _integer(play.get("death_count_start")),
    )
    tracked = max(
        0,
        _integer(tracked_end)
        - _integer(play.get("tracked_seconds_start")),
    )
    boss_evidence = (
        _boss_evidence_from_rows(play, death_rows, clear_rows)
        if death_rows is not None and clear_rows is not None
        else _boss_evidence(db, play)
    )
    recorded_event_deaths = sum(item["deaths"] for item in boss_evidence)
    # The run counter can be reset or sampled on the wrong side of a listener
    # boundary. Timestamped death events are durable evidence, so a sitting's
    # total can never be lower than the events recorded inside its window.
    deaths = _session_death_total(counter_deaths, recorded_event_deaths)
    recorded_lives = sum(item["recorded_lives"] for item in boss_evidence)
    average_life = (
        round(sum(
            item["average_survival_seconds"] * item["recorded_lives"]
            for item in boss_evidence
            if item["average_survival_seconds"] is not None
        ) / recorded_lives)
        if recorded_lives else None
    )
    evidence_longest = max(
        (
            item["longest_survival_seconds"]
            for item in boss_evidence
            if item["longest_survival_seconds"] is not None
        ),
        default=None,
    )
    reported_longest = _integer(play.get("session_longest_life_seconds")) or None
    longest_life = max(
        (value for value in (reported_longest, evidence_longest) if value is not None),
        default=None,
    )
    bosses = max(
        0,
        _integer(boss_end)
        - _integer(play.get("bosses_defeated_start")),
    )
    builds = (
        _builds_used_from_rows(
            db, play, segment_rows,
            summaries=segment_summaries,
            payloads=segment_payloads,
        )
        if segment_rows is not None else _builds_used(db, play)
    )
    return {
        "id": play["public_id"],
        "run_token": play["run_token"],
        "run_name": play.get("run_name") or "Untitled run",
        "game_mode": "err" if play.get("game_mode") == "err" else "vanilla",
        "game_label": (
            "Elden Ring Reforged" if play.get("game_mode") == "err"
            else "Elden Ring"
        ),
        "started_at": _integer(play.get("started_at")),
        "ended_at": _integer(play.get("ended_at")) or None,
        "observed_at": play["observed_at"],
        "status": "live" if not play.get("ended_at") else play.get("status"),
        "is_live": not bool(play.get("ended_at")),
        "source": play.get("source") or "listener",
        "tracking_health": play.get("tracking_health") or "unknown",
        "metrics": {
            "tracked_play_seconds": tracked,
            "tracked_play_label": _duration_label(tracked),
            "wall_clock_seconds": max(0, effective_end - _integer(play.get("started_at"))),
            "wall_clock_label": _duration_label(max(0, effective_end - _integer(play.get("started_at")))),
            "deaths": deaths,
            "counter_deaths": counter_deaths,
            "recorded_event_deaths": recorded_event_deaths,
            "deaths_per_tracked_hour": (
                round(deaths * 3600 / tracked, 2) if tracked else None
            ),
            "bosses_defeated": bosses,
            "boss_attributed_deaths": sum(
                item["deaths"] for item in boss_evidence
                if item.get("identity") not in {"", "unknown"}
                and str(item.get("name") or "").strip().casefold() != "unknown boss"
            ),
            "average_recorded_survival_seconds": average_life,
            "average_recorded_survival_label": _duration_label(average_life),
            "longest_life_seconds": longest_life,
            "longest_life_label": _duration_label(longest_life),
            "survival_seconds": _integer(play.get("session_survival_seconds")) or None,
            "survival_label": _duration_label(
                _integer(play.get("session_survival_seconds")) or None
            ),
        },
        "bosses": boss_evidence,
        "builds": builds,
        "mixed_build_session": len(builds) > 1,
    }


def load_owned_play_sessions(db, user_id, run_token):
    rows = db.execute(text(f"""
        SELECT ps.*, r.session_token AS run_token, r.build_name AS run_name,
               COALESCE(r.death_count,0) AS run_deaths,
               COALESCE(r.lifetime_playtime_sec,0) AS run_tracked,
               (SELECT COUNT(*) FROM sl_session_bosses sb
                WHERE sb.session_id=r.id AND sb.is_defeated=1) AS run_bosses,
               UNIX_TIMESTAMP() AS observed_at
        FROM {PLAY_SESSION_TABLE} ps
        JOIN sl_collection_sessions r ON r.id=ps.run_id
        WHERE ps.user_id=:user_id AND r.user_id=:user_id
          AND r.session_token=:run_token
          AND COALESCE(r.is_archived,0) != 2
        ORDER BY ps.started_at DESC, ps.id DESC
    """), {"user_id": user_id, "run_token": run_token}).mappings().all()
    if not rows:
        return []

    # The old presenter issued two evidence queries, one segment-table check,
    # and one segment query for every sitting. Load each run-level evidence set
    # once, then slice it by timestamp in memory for a bounded query count.
    run_id = rows[0]["run_id"]
    death_rows = db.execute(text("""
        SELECT boss_key, boss_name, life_duration_sec, died_at
        FROM sl_death_events
        WHERE session_id=:run_id
        ORDER BY died_at, id
    """), {"run_id": run_id}).mappings().all()
    clear_rows = db.execute(text("""
        SELECT boss_key, boss_name, defeated_at
        FROM sl_session_bosses
        WHERE session_id=:run_id AND is_defeated=1
          AND defeated_at IS NOT NULL
        ORDER BY defeated_at, id
    """), {"run_id": run_id}).mappings().all()

    segment_rows = []
    segment_payloads = {}
    segment_summaries = {}
    if segment_table_available(db):
        segment_rows = db.execute(text(f"""
            SELECT id, game_key, build_id, build_version, payload_json,
                   starts_at, ends_at
            FROM {RUN_SEGMENT_TABLE}
            WHERE session_id=:run_id
            ORDER BY starts_at, id
        """), {"run_id": run_id}).mappings().all()
        summary_ids = []
        summary_payloads = []
        for segment in segment_rows:
            try:
                payload = json.loads(segment.get("payload_json") or "{}")
            except (TypeError, ValueError, json.JSONDecodeError):
                payload = {}
            segment_payloads[segment.get("id")] = payload
            if payload and segment.get("game_key") not in {
                "no_rest_for_the_wicked", "dragons_dogma_2", "enshrouded",
            }:
                summary_ids.append(segment.get("id"))
                summary_payloads.append(payload)
        if summary_payloads:
            segment_summaries.update(zip(
                summary_ids,
                snapshot_summaries(db, summary_payloads),
            ))

    return [
        _present_play_session(
            db, row,
            death_rows=death_rows,
            clear_rows=clear_rows,
            segment_rows=segment_rows,
            segment_summaries=segment_summaries,
            segment_payloads=segment_payloads,
        )
        for row in rows
    ]


def delete_owned_play_session(db, user_id, public_id):
    """Delete one owned sitting while preserving the parent journey data."""
    row = db.execute(text(f"""
        SELECT ps.id, ps.public_id, ps.ended_at, r.session_token,
               COALESCE(r.listener_game_running,0) AS game_running,
               COALESCE(r.listener_last_ping,0) AS last_ping,
               UNIX_TIMESTAMP() AS observed_at
        FROM {PLAY_SESSION_TABLE} ps
        JOIN sl_collection_sessions r ON r.id=ps.run_id
        WHERE ps.public_id=:public_id AND ps.user_id=:user_id
          AND r.user_id=:user_id
        LIMIT 1 FOR UPDATE
    """), {
        "public_id": str(public_id or "")[:32],
        "user_id": int(user_id),
    }).mappings().first()
    if not row:
        return None, "session_not_found"

    was_live = (
        row.get("ended_at") is None
        and _integer(row.get("game_running")) == 1
        and _integer(row.get("observed_at"))
        - _integer(row.get("last_ping")) <= 30
    )

    session_id = _integer(row["id"])
    reference_tables = {
        "creator_markers": "null",
        "creator_media_assets": "null",
        "creator_streams": "null",
        "creator_session_reviews": "delete",
    }
    available = {
        str(value) for value in db.execute(text("""
            SELECT table_name FROM information_schema.tables
            WHERE table_schema=DATABASE()
              AND table_name IN (
                'creator_markers', 'creator_media_assets',
                'creator_streams', 'creator_session_reviews'
              )
        """)).scalars().all()
    }
    for table_name, action in reference_tables.items():
        if table_name not in available:
            continue
        if action == "delete":
            db.execute(text(
                f"DELETE FROM {table_name} WHERE play_session_id=:session_id"
            ), {"session_id": session_id})
        else:
            db.execute(text(
                f"UPDATE {table_name} SET play_session_id=NULL "
                "WHERE play_session_id=:session_id"
            ), {"session_id": session_id})

    deleted = db.execute(text(f"""
        DELETE FROM {PLAY_SESSION_TABLE}
        WHERE id=:session_id AND user_id=:user_id
    """), {"session_id": session_id, "user_id": int(user_id)})
    if deleted.rowcount != 1:
        return None, "session_not_found"
    return {
        "session_id": row["public_id"],
        "run_token": row["session_token"],
        "was_live": was_live,
    }, None


def _metric_delta(metric, label, left, right, *, lower_is_better=False):
    available = left is not None and right is not None
    change = _number(right - left) if available else None
    direction = "unavailable"
    if available:
        if change == 0:
            direction = "same"
        elif (change < 0 and lower_is_better) or (change > 0 and not lower_is_better):
            direction = "better"
        else:
            direction = "worse"
    percent = None
    if available and left:
        percent = _number(change * 100 / left, 1)
    return {
        "metric": metric, "label": label, "left": left, "right": right,
        "change": change, "percent_change": percent,
        "available": available, "direction": direction,
    }


def _session_debrief(comparison):
    """Turn deterministic session evidence into one useful, cautious takeaway."""
    if not comparison:
        return None

    deltas = {
        item["metric"]: item for item in comparison.get("deltas") or []
    }
    boss_matches = comparison.get("boss_matches") or []
    new_boss_clears = comparison.get("new_boss_clears") or []
    rate = deltas.get("deaths_per_tracked_hour") or {}
    bosses = deltas.get("bosses_defeated") or {}
    longest = deltas.get("longest_life_seconds") or {}
    left_session = comparison.get("left") or {}
    right_session = comparison.get("right") or {}

    def named_bosses(session):
        return [
            item for item in session.get("bosses") or []
            if item.get("identity") not in {"", "unknown"}
            and str(item.get("name") or "").strip().casefold() != "unknown boss"
        ]

    left_named_bosses = named_bosses(left_session)
    right_named_bosses = named_bosses(right_session)

    # Same-boss evidence is stronger than an overall rate because route and
    # encounter difficulty can change dramatically between two sittings.
    cleared = next((
        item for item in boss_matches
        if item.get("right", {}).get("cleared")
        and not item.get("left", {}).get("cleared")
    ), None)
    new_clear = next(iter(new_boss_clears), None)
    fewer_deaths = next((
        item for item in sorted(
            boss_matches, key=lambda value: value.get("death_change", 0)
        )
        if item.get("death_change", 0) < 0
    ), None)
    more_deaths = next((
        item for item in sorted(
            boss_matches,
            key=lambda value: value.get("death_change", 0),
            reverse=True,
        )
        if item.get("death_change", 0) > 0
    ), None)

    if cleared:
        debrief = {
            "status": "improved",
            "label": "Boss breakthrough",
            "title": f"You got through {cleared['name']}.",
            "body": (
                "Both sessions recorded this fight, and the newer session "
                "contains the clear. That is QuestLog's strongest evidence "
                "that this part of the run moved forward."
            ),
            "evidence": "same_boss_clear",
        }
    elif new_clear:
        debrief = {
            "status": "progressed",
            "label": "Boss breakthrough",
            "title": f"You got through {new_clear['name']}.",
            "body": (
                "The newer session contains this recorded boss clear. The "
                "earlier session did not contain a comparable attempt, so "
                "QuestLog reports the progress without inventing a trend."
            ),
            "evidence": "new_boss_clear",
        }
    elif fewer_deaths:
        amount = abs(fewer_deaths["death_change"])
        debrief = {
            "status": "improved",
            "label": "Same boss, better result",
            "title": f"{fewer_deaths['name']} went better this time.",
            "body": (
                f"QuestLog recorded {amount} fewer death"
                f"{'s' if amount != 1 else ''} against the same boss in the "
                "newer session."
            ),
            "evidence": "same_boss_deaths",
        }
    elif more_deaths:
        amount = more_deaths["death_change"]
        debrief = {
            "status": "harder",
            "label": "Same boss, tougher session",
            "title": f"{more_deaths['name']} fought back.",
            "body": (
                f"QuestLog recorded {amount} more death"
                f"{'s' if amount != 1 else ''} against the same boss. This is "
                "a real comparison, but one rough sitting is not a trend."
            ),
            "evidence": "same_boss_deaths",
        }
    elif left_named_bosses or right_named_bosses:
        # A boss-heavy sitting followed by free-roam, menus, farming, or a
        # different encounter is not evidence that the player improved at the
        # boss. Keep the recorded deaths visible instead of allowing an
        # overall zero-death rate to overwrite the actual story.
        earlier_wall = max(
            left_named_bosses,
            key=lambda item: (item.get("deaths", 0), item.get("name", "")),
            default=None,
        )
        latest_wall = max(
            right_named_bosses,
            key=lambda item: (item.get("deaths", 0), item.get("name", "")),
            default=None,
        )
        if earlier_wall and not right_named_bosses:
            count = _integer(earlier_wall.get("deaths"))
            latest_deaths = _integer(
                (right_session.get("metrics") or {}).get("deaths")
            )
            latest_time = (
                (right_session.get("metrics") or {}).get("tracked_play_label")
                or "the latest tracked sitting"
            )
            debrief = {
                "status": "steady",
                "label": "Different fight context",
                "title": (
                    f"Your {count} death{'s' if count != 1 else ''} against "
                    f"{earlier_wall['name']} are recorded."
                ),
                "body": (
                    f"They happened in the previous sitting. The latest "
                    f"sitting recorded {latest_deaths} death"
                    f"{'s' if latest_deaths != 1 else ''} across {latest_time}, "
                    f"but no attempts against that boss, so QuestLog will not "
                    f"call this boss improvement."
                ),
                "evidence": "different_boss_context",
            }
        else:
            earlier_name = earlier_wall.get("name") if earlier_wall else "another route"
            latest_name = latest_wall.get("name") if latest_wall else "another route"
            debrief = {
                "status": "steady",
                "label": "Different fight context",
                "title": "These sittings are not a like-for-like boss comparison.",
                "body": (
                    f"The earlier sitting recorded {earlier_name}; the latest "
                    f"recorded {latest_name}. QuestLog is keeping both results "
                    f"without treating the overall death-rate change as boss improvement."
                ),
                "evidence": "different_boss_context",
            }
    elif rate.get("available") and rate.get("direction") == "better":
        debrief = {
            "status": "improved",
            "label": "Cleaner session",
            "title": "You died less often while you were playing.",
            "body": (
                f"Deaths per tracked hour fell from {rate['left']:g} to "
                f"{rate['right']:g}. The route may have changed, so treat this "
                "as a useful signal rather than proof."
            ),
            "evidence": "normalized_death_rate",
        }
    elif rate.get("available") and rate.get("direction") == "worse":
        debrief = {
            "status": "harder",
            "label": "Tougher session",
            "title": "You died more often while you were playing.",
            "body": (
                f"Deaths per tracked hour rose from {rate['left']:g} to "
                f"{rate['right']:g}. A harder route or boss can explain that, "
                "so the next comparable session matters."
            ),
            "evidence": "normalized_death_rate",
        }
    elif bosses.get("available") and bosses.get("change", 0) > 0:
        debrief = {
            "status": "progressed",
            "label": "Journey progress",
            "title": "You pushed farther this session.",
            "body": (
                f"The newer session recorded {bosses['right']:g} boss "
                f"clear{'s' if bosses['right'] != 1 else ''}, compared with "
                f"{bosses['left']:g} before it."
            ),
            "evidence": "boss_clears",
        }
    elif longest.get("available") and longest.get("direction") == "better":
        debrief = {
            "status": "improved",
            "label": "Stronger survival",
            "title": "Your longest recorded life improved.",
            "body": (
                "QuestLog did not record enough comparable boss evidence, but "
                "your longest life was higher in the newer session."
            ),
            "evidence": "longest_life",
        }
    else:
        debrief = {
            "status": "steady",
            "label": "Still gathering evidence",
            "title": "No clear swing yet.",
            "body": (
                "QuestLog has two sessions to compare, but the recorded "
                "signals are even or incomplete. Keep playing; it will not "
                "force a conclusion from thin data."
            ),
            "evidence": "insufficient",
        }

    build_comparison = comparison.get("build_comparison") or {}
    if build_comparison.get("changed"):
        debrief["build_note"] = (
            "Your recorded build changed between these sessions. QuestLog "
            "will show what happened after the change without claiming the "
            "build alone caused it."
        )
    elif build_comparison.get("mixed_session"):
        debrief["build_note"] = (
            "At least one session contains more than one build revision, so "
            "this is not a clean build-to-build comparison."
        )
    else:
        debrief["build_note"] = "The same recorded build setup appears on both sides."
    return debrief


def latest_owned_play_session_debrief(db, user_id, run_token):
    """Return the newest automatic session-over-session debrief for a run."""
    sessions = load_owned_play_sessions(db, user_id, run_token)
    result = {
        "schema_version": DEBRIEF_SCHEMA_VERSION,
        "run_token": run_token,
        "session_count": len(sessions),
        "state": "no_history",
        "latest": sessions[0] if sessions else None,
        "comparison": None,
        "debrief": None,
    }
    if not sessions:
        return result
    if len(sessions) == 1:
        result["state"] = "baseline"
        return result

    comparison, error = compare_owned_play_sessions(
        db, user_id, sessions[1]["id"], sessions[0]["id"],
    )
    if error:
        result["state"] = "unavailable"
        result["error"] = error
        return result
    result["state"] = "ready"
    result["comparison"] = comparison
    result["debrief"] = comparison.get("debrief") or _session_debrief(comparison)
    return result


def compare_owned_play_sessions(db, user_id, left_id, right_id):
    """Compare two sittings from the same owned run without causal claims."""
    if not left_id or not right_id:
        return None, "sessions_required"
    if left_id == right_id:
        return None, "same_session"
    rows = db.execute(text(f"""
        SELECT ps.*, r.session_token AS run_token, r.build_name AS run_name,
               COALESCE(r.death_count,0) AS run_deaths,
               COALESCE(r.lifetime_playtime_sec,0) AS run_tracked,
               (SELECT COUNT(*) FROM sl_session_bosses sb
                WHERE sb.session_id=r.id AND sb.is_defeated=1) AS run_bosses,
               UNIX_TIMESTAMP() AS observed_at
        FROM {PLAY_SESSION_TABLE} ps
        JOIN sl_collection_sessions r ON r.id=ps.run_id
        WHERE ps.user_id=:user_id AND r.user_id=:user_id
          AND (ps.public_id=:left_id OR ps.public_id=:right_id)
          AND COALESCE(r.is_archived,0) != 2
    """), {
        "user_id": user_id,
        "left_id": left_id,
        "right_id": right_id,
    }).mappings().all()
    if len(rows) != 2:
        return None, "session_not_found"

    sessions = [_present_play_session(db, row) for row in rows]
    sessions.sort(key=lambda item: (item["started_at"], item["id"]))
    left, right = sessions
    if left["run_token"] != right["run_token"]:
        return None, "run_mismatch"

    left_metrics = left["metrics"]
    right_metrics = right["metrics"]
    deltas = [
        _metric_delta(
            "deaths_per_tracked_hour", "Deaths per tracked hour",
            left_metrics["deaths_per_tracked_hour"],
            right_metrics["deaths_per_tracked_hour"],
            lower_is_better=True,
        ),
        _metric_delta(
            "deaths", "Recorded deaths",
            left_metrics["deaths"], right_metrics["deaths"],
            lower_is_better=True,
        ),
        _metric_delta(
            "bosses_defeated", "Bosses defeated",
            left_metrics["bosses_defeated"], right_metrics["bosses_defeated"],
        ),
        _metric_delta(
            "average_recorded_survival_seconds", "Average recorded boss survival",
            left_metrics["average_recorded_survival_seconds"],
            right_metrics["average_recorded_survival_seconds"],
        ),
        _metric_delta(
            "longest_life_seconds", "Longest recorded life",
            left_metrics["longest_life_seconds"],
            right_metrics["longest_life_seconds"],
        ),
    ]

    def named_bosses(session):
        return {
            item["identity"]: item for item in session["bosses"]
            if item.get("identity") not in {"", "unknown"}
            and str(item.get("name") or "").strip().casefold() != "unknown boss"
        }

    # Anonymous deaths still count toward the session totals, but "unknown"
    # is not a boss identity and must never support a same-boss conclusion.
    left_bosses = named_bosses(left)
    right_bosses = named_bosses(right)
    boss_matches = []
    for identity in sorted(set(left_bosses) & set(right_bosses)):
        earlier = left_bosses[identity]
        newer = right_bosses[identity]
        boss_matches.append({
            "identity": identity,
            "name": newer["name"] or earlier["name"],
            "left": earlier,
            "right": newer,
            "death_change": newer["deaths"] - earlier["deaths"],
            "survival_change_seconds": (
                newer["average_survival_seconds"]
                - earlier["average_survival_seconds"]
                if newer["average_survival_seconds"] is not None
                and earlier["average_survival_seconds"] is not None else None
            ),
        })
    boss_matches.sort(key=lambda item: (item["death_change"], item["name"].lower()))
    new_boss_clears = [
        item for identity, item in right_bosses.items()
        if item.get("cleared") and not left_bosses.get(identity, {}).get("cleared")
        and identity not in left_bosses
    ]
    new_boss_clears.sort(key=lambda item: item["name"].lower())

    def build_identity(session):
        return [
            (item["build_id"], item.get("version"), item["name"])
            for item in session["builds"]
        ]

    builds_changed = build_identity(left) != build_identity(right)
    confidence = "early_signal"
    confidence_label = "Early signal"
    confidence_reason = "QuestLog needs more comparable play before calling this a trend."
    if boss_matches:
        confidence = "strong_comparison"
        confidence_label = "Strong comparison"
        confidence_reason = "Both sessions contain recorded evidence for the same boss."
    elif new_boss_clears:
        confidence = "recorded_progress"
        confidence_label = "Recorded progress"
        confidence_reason = "The newer session contains a named boss clear."
    elif (
        left_metrics["tracked_play_seconds"] >= 600
        and right_metrics["tracked_play_seconds"] >= 600
    ):
        confidence = "useful_trend"
        confidence_label = "Useful trend"
        confidence_reason = "Both sessions contain at least ten minutes of tracked play."

    insights = []
    rate_delta = deltas[0]
    if rate_delta["available"]:
        if rate_delta["direction"] == "better":
            insights.append({
                "tone": "positive",
                "title": "You died less often while playing",
                "body": (
                    f"Recorded deaths per tracked hour fell from "
                    f"{rate_delta['left']:g} to {rate_delta['right']:g}."
                ),
            })
        elif rate_delta["direction"] == "worse":
            insights.append({
                "tone": "warning",
                "title": "This session fought back",
                "body": (
                    f"Recorded deaths per tracked hour rose from "
                    f"{rate_delta['left']:g} to {rate_delta['right']:g}."
                ),
            })
    if boss_matches:
        best = min(boss_matches, key=lambda item: item["death_change"])
        if best["death_change"] < 0:
            insights.append({
                "tone": "positive",
                "title": f"{best['name']} went better",
                "body": (
                    f"QuestLog recorded {abs(best['death_change'])} fewer deaths "
                    "against this boss in the newer session."
                ),
            })
    elif new_boss_clears:
        insights.append({
            "tone": "positive",
            "title": f"{new_boss_clears[0]['name']} was defeated",
            "body": "The clear was recorded during the newer session.",
        })
    if builds_changed:
        insights.append({
            "tone": "neutral",
            "title": "Your recorded build setup changed",
            "body": (
                "Performance changed after the revision, but QuestLog does not "
                "claim the build caused it unless comparable boss evidence supports that."
            ),
        })

    result = {
        "schema_version": SCHEMA_VERSION,
        "left": left,
        "right": right,
        "is_live_comparison": left["is_live"] or right["is_live"],
        "deltas": deltas,
        "boss_matches": boss_matches,
        "new_boss_clears": new_boss_clears,
        "build_comparison": {
            "changed": builds_changed,
            "left": left["builds"],
            "right": right["builds"],
            "mixed_session": (
                left["mixed_build_session"] or right["mixed_build_session"]
            ),
        },
        "confidence": {
            "level": confidence,
            "label": confidence_label,
            "reason": confidence_reason,
        },
        "insights": insights,
        "definitions": {
            "play_session": (
                "One sitting inside a longer run. Pausing does not create a new sitting."
            ),
            "deaths_per_hour": (
                "Recorded deaths divided by tracked play time; raw death totals can "
                "mislead when sessions have different lengths."
            ),
            "boss_evidence": (
                "Boss deaths and clears whose recorded timestamps fall inside each sitting."
            ),
            "build_evidence": (
                "Immutable build-revision segments whose timestamps overlap each sitting."
            ),
        },
    }
    result["debrief"] = _session_debrief(result)
    return result, None
