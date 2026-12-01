"""Permanent, evidence-backed QuestLog Legacy history.

Legacy points remain authoritative in ``web_legacy_events``.  The records in
this module are durable profile receipts that explain *what* a member left
behind: a completed run, a shared build, a group, a community, or a milestone.
They never alter XP, Hero Points, levels, or Legacy balances.
"""

from __future__ import annotations

import json
import time
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError


LEGACY_RECORD_TYPES = {
    "milestone": {"label": "Legacy milestone", "icon": "fa-crown", "color": "text-yellow-400"},
    "community": {"label": "Community", "icon": "fa-shield-halved", "color": "text-violet-400"},
    "event": {"label": "Hosted event", "icon": "fa-calendar-check", "color": "text-sky-400"},
    "lfg": {"label": "Group completed", "icon": "fa-users", "color": "text-emerald-400"},
    "build": {"label": "Build shared", "icon": "fa-hammer", "color": "text-amber-400"},
    "run": {"label": "Run completed", "icon": "fa-route", "color": "text-orange-400"},
}


def _clean(value, maximum):
    return " ".join(str(value or "").split())[:maximum] or None


def _date_label(timestamp):
    try:
        return datetime.fromtimestamp(int(timestamp)).strftime("%b %d, %Y")
    except (TypeError, ValueError, OSError):
        return ""


def record_legacy_history(
    db,
    *,
    user_id,
    record_type,
    source_type,
    source_id,
    title,
    occurred_at,
    summary=None,
    game_name=None,
    image_url=None,
    record_url=None,
    legacy_event_id=None,
    legacy_points=0,
    is_public=True,
    metadata=None,
):
    """Create or refresh one durable history receipt.

    ``(user_id, source_type, source_id)`` is the evidence identity. Replaying a
    delivery or saving the same build updates its presentation without creating
    another profile record.
    """
    if record_type not in LEGACY_RECORD_TYPES:
        raise ValueError(f"Unknown Legacy record type: {record_type}")
    now = int(time.time())
    params = {
        "user_id": int(user_id),
        "record_type": record_type,
        "source_type": _clean(source_type, 40),
        "source_id": _clean(source_id, 160),
        "title": _clean(title, 200) or "QuestLog history",
        "summary": _clean(summary, 500),
        "game_name": _clean(game_name, 200),
        "image_url": _clean(image_url, 500),
        "record_url": _clean(record_url, 500),
        "legacy_event_id": int(legacy_event_id) if legacy_event_id else None,
        "legacy_points": int(legacy_points or 0),
        "occurred_at": int(occurred_at or now),
        "is_public": 1 if is_public else 0,
        "metadata_json": json.dumps(metadata or {}, separators=(",", ":")),
        "now": now,
    }
    if not params["source_type"] or not params["source_id"]:
        raise ValueError("Legacy history requires a stable source type and source ID")
    db.execute(text("""
        INSERT INTO web_legacy_records
            (user_id, record_type, source_type, source_id, title, summary,
             game_name, image_url, record_url, legacy_event_id, legacy_points,
             occurred_at, is_public, metadata_json, created_at, updated_at)
        VALUES
            (:user_id, :record_type, :source_type, :source_id, :title, :summary,
             :game_name, :image_url, :record_url, :legacy_event_id, :legacy_points,
             :occurred_at, :is_public, :metadata_json, :now, :now)
        ON DUPLICATE KEY UPDATE
            record_type=VALUES(record_type), title=VALUES(title),
            summary=VALUES(summary), game_name=VALUES(game_name),
            image_url=VALUES(image_url), record_url=VALUES(record_url),
            legacy_event_id=COALESCE(VALUES(legacy_event_id), legacy_event_id),
            legacy_points=VALUES(legacy_points), occurred_at=VALUES(occurred_at),
            is_public=VALUES(is_public),
            metadata_json=VALUES(metadata_json), updated_at=VALUES(updated_at)
    """), params)


def remove_legacy_history_source(db, *, user_id, source_type, source_id):
    """Remove a receipt for an activity that never became history."""
    result = db.execute(text("""
        DELETE FROM web_legacy_records
        WHERE user_id=:user_id AND source_type=:source_type AND source_id=:source_id
    """), {
        "user_id": int(user_id),
        "source_type": _clean(source_type, 40),
        "source_id": _clean(source_id, 160),
    })
    return int(result.rowcount or 0)


def archive_legacy_history_source(db, *, user_id, source_type, source_id):
    """Keep a private snapshot after its canonical source is removed."""
    result = db.execute(text("""
        UPDATE web_legacy_records
        SET is_public=0, record_url=NULL, updated_at=:now
        WHERE user_id=:user_id AND source_type=:source_type AND source_id=:source_id
    """), {
        "user_id": int(user_id),
        "source_type": _clean(source_type, 40),
        "source_id": _clean(source_id, 160),
        "now": int(time.time()),
    })
    return int(result.rowcount or 0)


def reconcile_legacy_history_sources(db):
    """Repair receipt lifecycle state from canonical QuestLog objects."""
    now = int(time.time())
    repaired = {
        "cancelled_events_removed": 0,
        "deleted_builds_archived": 0,
        "deleted_communities_archived": 0,
        "deleted_lfgs_archived": 0,
        "deleted_runs_archived": 0,
    }

    result = db.execute(text("""
        DELETE r FROM web_legacy_records r
        LEFT JOIN web_community_events e
          ON r.source_type='community_event'
         AND BINARY r.source_id=BINARY CAST(e.id AS CHAR)
         AND r.user_id=e.created_by
        WHERE r.source_type='community_event'
          AND (e.id IS NULL OR e.is_cancelled=1)
    """))
    repaired["cancelled_events_removed"] = int(result.rowcount or 0)

    for game_key, table in (
        ("elden_ring", "sl_er_builds"),
        ("err", "sl_err_builds"),
    ):
        result = db.execute(text(f"""
            UPDATE web_legacy_records r
            LEFT JOIN {table} b
              ON BINARY r.source_id=BINARY CONCAT(:game_key, ':', CAST(b.id AS CHAR))
             AND r.user_id=b.user_id
            SET r.is_public=0, r.record_url=NULL, r.updated_at=:now
            WHERE r.source_type='soulslike_build'
              AND r.source_id LIKE :prefix AND b.id IS NULL
              AND (r.is_public=1 OR r.record_url IS NOT NULL)
        """), {
            "game_key": game_key,
            "prefix": f"{game_key}:%",
            "now": now,
        })
        repaired["deleted_builds_archived"] += int(result.rowcount or 0)

    result = db.execute(text("""
        UPDATE web_legacy_records r
        LEFT JOIN (
            SELECT owner_id,
                   CAST(COALESCE(community_group_id, id) AS CHAR) AS evidence_id,
                   MAX(CASE WHEN is_active=1 THEN 1 ELSE 0 END) AS has_active
            FROM web_communities
            GROUP BY owner_id, COALESCE(community_group_id, id)
        ) c ON r.user_id=c.owner_id AND BINARY r.source_id=BINARY c.evidence_id
        SET r.is_public=0, r.record_url=NULL, r.updated_at=:now
        WHERE r.source_type='community'
          AND (c.evidence_id IS NULL OR c.has_active=0)
          AND (r.is_public=1 OR r.record_url IS NOT NULL)
    """), {"now": now})
    repaired["deleted_communities_archived"] = int(result.rowcount or 0)

    result = db.execute(text("""
        UPDATE web_legacy_records r
        LEFT JOIN web_lfg_groups g
          ON BINARY r.source_id=BINARY CAST(g.id AS CHAR)
        SET r.is_public=0, r.record_url=NULL, r.updated_at=:now
        WHERE r.source_type='lfg_group' AND g.id IS NULL
          AND (r.is_public=1 OR r.record_url IS NOT NULL)
    """), {"now": now})
    repaired["deleted_lfgs_archived"] = int(result.rowcount or 0)

    result = db.execute(text("""
        UPDATE web_legacy_records r
        LEFT JOIN sl_collection_sessions s
          ON BINARY r.source_id=BINARY CAST(s.session_token AS CHAR)
         AND r.user_id=s.user_id
        SET r.is_public=0, r.record_url=NULL, r.updated_at=:now
        WHERE r.source_type='soulslike_run' AND s.session_token IS NULL
          AND (r.is_public=1 OR r.record_url IS NOT NULL)
    """), {"now": now})
    repaired["deleted_runs_archived"] = int(result.rowcount or 0)

    repaired["total"] = sum(repaired.values())
    return repaired


def legacy_history_for_user(db, user_id, *, include_private=False, limit=30):
    public_clause = "" if include_private else "AND is_public=1"
    # Exact source matching avoids both mismatched MySQL table collations and
    # accidentally hiding another owner's receipt. Old reopen implementations
    # only changed is_public, leaving a stale completion in the owner's view.
    dialect = getattr(getattr(db, 'bind', None), 'dialect', None)
    source_match = (
        'BINARY s.session_token=BINARY web_legacy_records.source_id'
        if dialect and dialect.name == 'mysql'
        else 's.session_token=web_legacy_records.source_id COLLATE BINARY'
    )
    try:
        with db.begin_nested():
            rows = db.execute(text(f"""
                SELECT record_type, title, summary, game_name, image_url, record_url,
                       legacy_points, occurred_at, is_public, source_type
                FROM web_legacy_records
                WHERE user_id=:user_id AND occurred_at <= :now {public_clause}
                  AND (source_type!='soulslike_run' OR NOT EXISTS (
                      SELECT 1 FROM sl_collection_sessions s
                      WHERE s.user_id=:user_id AND {source_match}
                        AND s.ended_at IS NULL
                  ))
                ORDER BY occurred_at DESC, id DESC
                LIMIT :limit
            """), {
                "user_id": int(user_id),
                "now": int(time.time()),
                "limit": max(1, min(int(limit), 100)),
            }).fetchall()
    except SQLAlchemyError:
        rows = []
    items = []
    counts = {key: 0 for key in LEGACY_RECORD_TYPES}
    for row in rows:
        kind = row[0]
        presentation = LEGACY_RECORD_TYPES.get(kind, LEGACY_RECORD_TYPES["milestone"])
        counts[kind] = counts.get(kind, 0) + 1
        items.append({
            "record_type": kind,
            "label": presentation["label"],
            "icon": presentation["icon"],
            "color": presentation["color"],
            "title": row[1],
            "summary": row[2] or "",
            "game_name": row[3] or "",
            "image_url": row[4] or "",
            "url": row[5] or "",
            "legacy_points": int(row[6] or 0),
            "occurred_at": int(row[7] or 0),
            "date": _date_label(row[7]),
            "is_public": bool(row[8]),
            "source_type": row[9],
        })
    return {"items": items, "counts": counts, "total": sum(counts.values())}


def backfill_legacy_history(db, *, user_id=None):
    """Create durable receipts from the QuestLog records that already exist."""
    user_clause = "" if user_id is None else " AND user_id=:user_id"
    params = {} if user_id is None else {"user_id": int(user_id)}
    written = {key: 0 for key in LEGACY_RECORD_TYPES}

    milestone_names = {
        100: "Community Builder",
        500: "Ranger",
        2000: "Warden",
        7500: "Champion",
        25000: "Ascendant",
    }
    milestone_hp_rewards = {100: 100, 500: 500, 2000: 1500, 7500: 5000, 25000: 15000}
    seen_milestones = set()
    milestone_rows = db.execute(text(f"""
        SELECT user_id, ref_id, SUM(points) AS hero_points, MIN(created_at) AS earned_at
        FROM web_hero_point_events
        WHERE action_type IN ('legacy_milestone', 'legacy_milestone_reversal')
          AND ref_id LIKE 'legacy_%' {user_clause}
        GROUP BY user_id, ref_id HAVING SUM(points) > 0
    """), params).mappings().all()
    for row in milestone_rows:
        try:
            threshold = int(str(row["ref_id"]).split("_", 1)[1])
        except (IndexError, TypeError, ValueError):
            continue
        name = milestone_names.get(threshold, f"{threshold:,} Legacy")
        record_legacy_history(
            db, user_id=row["user_id"], record_type="milestone",
            source_type="legacy_milestone", source_id=row["ref_id"],
            title=f"Reached {name}",
            summary=f"Left enough of a mark on QuestLog to reach {threshold:,} Legacy.",
            occurred_at=row["earned_at"], is_public=True,
            metadata={"threshold": threshold, "hero_points": int(row["hero_points"] or 0)},
        )
        seen_milestones.add((int(row["user_id"]), threshold))
        written["milestone"] += 1

    # Older members may have crossed a rank before milestone Hero Point
    # receipts existed. Reconstruct the first crossing from the immutable
    # Legacy ledger, falling back to account creation only when old imported
    # balances predate the ledger.
    users = db.execute(text(f"""
        SELECT id, legacy_score, created_at FROM web_users
        WHERE legacy_score >= 100 {'' if user_id is None else 'AND id=:user_id'}
    """), params).mappings().all()
    event_rows = db.execute(text(f"""
        SELECT user_id, points, created_at FROM web_legacy_events
        WHERE 1=1 {user_clause}
        ORDER BY user_id, created_at, id
    """), params).mappings().all()
    events_by_user = {}
    for row in event_rows:
        events_by_user.setdefault(int(row["user_id"]), []).append(row)
    for user in users:
        uid = int(user["id"])
        thresholds = [value for value in milestone_names if int(user["legacy_score"] or 0) >= value]
        crossing_times = {}
        running = 0
        for event in events_by_user.get(uid, []):
            running = max(0, running + int(event["points"] or 0))
            for threshold in thresholds:
                if threshold not in crossing_times and running >= threshold:
                    crossing_times[threshold] = int(event["created_at"] or user["created_at"])
        for threshold in thresholds:
            if (uid, threshold) in seen_milestones:
                continue
            name = milestone_names[threshold]
            record_legacy_history(
                db, user_id=uid, record_type="milestone",
                source_type="legacy_milestone", source_id=f"legacy_{threshold}",
                title=f"Reached {name}",
                summary=f"Left enough of a mark on QuestLog to reach {threshold:,} Legacy.",
                occurred_at=crossing_times.get(threshold, user["created_at"]),
                is_public=True,
                metadata={
                    "threshold": threshold,
                    "hero_points": milestone_hp_rewards[threshold],
                    "reconstructed": True,
                },
            )
            written["milestone"] += 1

    community_rows = db.execute(text(f"""
        SELECT owner_id AS user_id, COALESCE(community_group_id, id) AS evidence_id,
               MAX(name) AS name,
               MAX(COALESCE(short_description, description, '')) AS summary,
               MAX(icon_url) AS icon_url,
               MAX(allow_discovery) AS allow_discovery,
               MIN(created_at) AS occurred_at
        FROM web_communities
        WHERE is_active=1 AND is_banned=0
          {'' if user_id is None else 'AND owner_id=:user_id'}
        GROUP BY owner_id, COALESCE(community_group_id, id)
    """), params).mappings().all()
    for row in community_rows:
        record_legacy_history(
            db, user_id=row["user_id"], record_type="community",
            source_type="community", source_id=str(row["evidence_id"]),
            title=f"Created {row['name']}", summary=row["summary"],
            image_url=row["icon_url"],
            record_url=f"/communities/{row['evidence_id']}/",
            occurred_at=row["occurred_at"], is_public=bool(row["allow_discovery"]),
        )
        written["community"] += 1

    event_rows = db.execute(text(f"""
        SELECT e.id, e.created_by AS user_id, e.title, e.description,
               e.game_tag_name, e.game_cover_url, e.starts_at,
               c.allow_discovery
        FROM web_community_events e
        JOIN web_communities c ON c.id=e.community_id
        WHERE e.is_cancelled=0
          {'' if user_id is None else 'AND e.created_by=:user_id'}
    """), params).mappings().all()
    for row in event_rows:
        record_legacy_history(
            db, user_id=row["user_id"], record_type="event",
            source_type="community_event", source_id=str(row["id"]),
            title=f"Hosted {row['title']}", summary=row["description"],
            game_name=row["game_tag_name"], image_url=row["game_cover_url"],
            occurred_at=row["starts_at"], is_public=bool(row["allow_discovery"]),
        )
        written["event"] += 1

    lfg_rows = db.execute(text(f"""
        SELECT g.id, m.user_id, g.title, g.description, g.game_name,
               g.game_image_url, g.share_token, g.completed_at,
               g.allow_network_discovery, m.is_creator
        FROM web_lfg_groups g
        JOIN web_lfg_members m ON m.group_id=g.id
        WHERE g.status='completed' AND m.status IN ('joined','confirmed')
          {'' if user_id is None else 'AND m.user_id=:user_id'}
    """), params).mappings().all()
    for row in lfg_rows:
        role = "Led" if row["is_creator"] else "Completed"
        record_legacy_history(
            db, user_id=row["user_id"], record_type="lfg",
            source_type="lfg_group", source_id=str(row["id"]),
            title=f"{role} {row['title']}", summary=row["description"],
            game_name=row["game_name"], image_url=row["game_image_url"],
            record_url=f"/lfg/{row['share_token'] or row['id']}/",
            occurred_at=row["completed_at"],
            is_public=bool(row["allow_network_discovery"]),
        )
        written["lfg"] += 1

    for table, game_key, game_name in (
        ("sl_er_builds", "elden_ring", "Elden Ring"),
        ("sl_err_builds", "err", "Elden Ring Reforged"),
    ):
        rows = db.execute(text(f"""
            SELECT id, user_id, name, description, total_level, share_token,
                   is_public, created_at
            FROM {table} WHERE 1=1 {user_clause}
        """), params).mappings().all()
        for row in rows:
            record_legacy_history(
                db, user_id=row["user_id"], record_type="build",
                source_type="soulslike_build", source_id=f"{game_key}:{row['id']}",
                title=row["name"], summary=row["description"], game_name=game_name,
                record_url=f"/soulslike/builder/?view={row['share_token']}&game={game_key}",
                occurred_at=row["created_at"], is_public=bool(row["is_public"]),
                metadata={"level": int(row["total_level"] or 1)},
            )
            written["build"] += 1

    run_rows = db.execute(text(f"""
        SELECT session_token, user_id, build_name, game, game_mode, death_count,
               is_public, ended_at
        FROM sl_collection_sessions
        WHERE ended_at IS NOT NULL {user_clause}
    """), params).mappings().all()
    for row in run_rows:
        game_name = (
            "Elden Ring Reforged" if row["game_mode"] == "err"
            else (row["game"] or "SoulsLike")
        )
        record_legacy_history(
            db, user_id=row["user_id"], record_type="run",
            source_type="soulslike_run", source_id=str(row["session_token"]),
            title=row["build_name"] or "Completed run",
            summary=f"Finished with {int(row['death_count'] or 0):,} deaths.",
            game_name=game_name,
            record_url=f"/soulslike/runs/{row['session_token']}/",
            occurred_at=row["ended_at"], is_public=bool(row["is_public"]),
            metadata={"deaths": int(row["death_count"] or 0)},
        )
        written["run"] += 1

    written["total"] = sum(written.values())
    return written
