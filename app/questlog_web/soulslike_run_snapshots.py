"""Immutable build evidence pinned to an ER/ERR run at creation time."""

from __future__ import annotations

import json
import time

from sqlalchemy import text

from .soulslike_build_history import (
    HISTORY_TABLE,
    canonical_snapshot,
    snapshot_from_row,
)


RUN_SNAPSHOT_TABLE = "sl_run_build_snapshots"
RUN_SEGMENT_TABLE = "sl_run_build_segments"


DDL = f"""
CREATE TABLE IF NOT EXISTS {RUN_SNAPSHOT_TABLE} (
    session_id BIGINT NOT NULL,
    game_key VARCHAR(32) NOT NULL,
    build_id BIGINT NOT NULL,
    build_version INT NULL,
    payload_json LONGTEXT NOT NULL,
    capture_source VARCHAR(32) NOT NULL DEFAULT 'run_start',
    captured_at BIGINT NOT NULL,
    PRIMARY KEY (session_id),
    INDEX idx_sl_run_build_snapshot_build
        (game_key, build_id, captured_at),
    INDEX idx_sl_run_build_snapshot_capture
        (captured_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""


SEGMENT_DDL = f"""
CREATE TABLE IF NOT EXISTS {RUN_SEGMENT_TABLE} (
    id BIGINT NOT NULL AUTO_INCREMENT,
    session_id BIGINT NOT NULL,
    game_key VARCHAR(32) NOT NULL,
    build_id BIGINT NOT NULL,
    build_version INT NULL,
    payload_json LONGTEXT NOT NULL,
    capture_source VARCHAR(32) NOT NULL DEFAULT 'run_start',
    starts_at BIGINT NOT NULL,
    ends_at BIGINT NULL,
    death_count_start INT NOT NULL DEFAULT 0,
    death_count_end INT NULL,
    listener_seconds_start BIGINT NOT NULL DEFAULT 0,
    listener_seconds_end BIGINT NULL,
    bosses_defeated_start INT NOT NULL DEFAULT 0,
    bosses_defeated_end INT NULL,
    PRIMARY KEY (id),
    INDEX idx_sl_run_build_segment_session
        (session_id, starts_at, ends_at),
    INDEX idx_sl_run_build_segment_build
        (game_key, build_id, build_version, starts_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""


def snapshot_table_available(db):
    return bool(db.execute(text("""
        SELECT 1 FROM information_schema.tables
        WHERE table_schema=DATABASE() AND table_name=:table_name
        LIMIT 1
    """), {"table_name": RUN_SNAPSHOT_TABLE}).scalar())


def segment_table_available(db):
    return bool(db.execute(text("""
        SELECT 1 FROM information_schema.tables
        WHERE table_schema=DATABASE() AND table_name=:table_name
        LIMIT 1
    """), {"table_name": RUN_SEGMENT_TABLE}).scalar())


def _insert_segment(
    db, *, session_id, game_key, build_id, build_version, payload_json,
    source, starts_at, ends_at=None, death_count_start=0,
    death_count_end=None, listener_seconds_start=0,
    listener_seconds_end=None, bosses_defeated_start=0,
    bosses_defeated_end=None,
):
    db.execute(text(f"""
        INSERT INTO {RUN_SEGMENT_TABLE}
            (session_id, game_key, build_id, build_version, payload_json,
             capture_source, starts_at, ends_at,
             death_count_start, death_count_end,
             listener_seconds_start, listener_seconds_end,
             bosses_defeated_start, bosses_defeated_end)
        VALUES
            (:session_id, :game_key, :build_id, :build_version, :payload_json,
             :source, :starts_at, :ends_at,
             :death_count_start, :death_count_end,
             :listener_seconds_start, :listener_seconds_end,
             :bosses_defeated_start, :bosses_defeated_end)
    """), {
        "session_id": int(session_id),
        "game_key": game_key,
        "build_id": int(build_id),
        "build_version": (
            int(build_version) if build_version is not None else None
        ),
        "payload_json": payload_json,
        "source": source,
        "starts_at": int(starts_at),
        "ends_at": int(ends_at) if ends_at is not None else None,
        "death_count_start": int(death_count_start or 0),
        "death_count_end": (
            int(death_count_end) if death_count_end is not None else None
        ),
        "listener_seconds_start": int(listener_seconds_start or 0),
        "listener_seconds_end": (
            int(listener_seconds_end)
            if listener_seconds_end is not None else None
        ),
        "bosses_defeated_start": int(bosses_defeated_start or 0),
        "bosses_defeated_end": (
            int(bosses_defeated_end)
            if bosses_defeated_end is not None else None
        ),
    })


def _latest_matching_version(db, game_key, build_id, payload_json):
    if game_key in {"dragons_dogma_2", "enshrouded"}:
        return db.execute(text("""
            SELECT version_number FROM sl_wiki_build_versions
            WHERE build_id=:build_id AND state_json=:payload_json
            ORDER BY version_number DESC LIMIT 1
        """), {
            "build_id": build_id,
            "payload_json": payload_json,
        }).scalar()
    if game_key in {"mortal_shell_2", "crimson_desert"}:
        version_table = (
            "cd_build_versions" if game_key == "crimson_desert"
            else "ms2_build_versions"
        )
        rows = db.execute(text("""
            SELECT version_number, snapshot_json
            FROM %s
            WHERE build_id=:build_id
            ORDER BY version_number DESC
        """ % version_table), {
            "build_id": build_id,
        }).mappings().all()
        for row in rows:
            try:
                candidate = canonical_snapshot(json.loads(row["snapshot_json"]))
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if candidate == payload_json:
                return row["version_number"]
        return None
    if game_key == "no_rest_for_the_wicked":
        rows = db.execute(text("""
            SELECT revision_number, payload_json
            FROM sl_build_revisions
            WHERE build_id=:build_id
            ORDER BY revision_number DESC
        """), {
            "build_id": build_id,
        }).mappings().all()
        for row in rows:
            try:
                candidate = canonical_snapshot(json.loads(row["payload_json"]))
            except (TypeError, ValueError, json.JSONDecodeError):
                continue
            if candidate == payload_json:
                return row["revision_number"]
        return None
    return db.execute(text(f"""
        SELECT version_number
        FROM {HISTORY_TABLE}
        WHERE game_key=:game_key AND build_id=:build_id
          AND payload_json=:payload_json
        ORDER BY version_number DESC
        LIMIT 1
    """), {
        "game_key": game_key,
        "build_id": build_id,
        "payload_json": payload_json,
    }).scalar()


def capture_run_build_snapshot(
    db, *, session_id, user_id, game, game_mode, build_id, captured_at,
):
    """Pin the current owned build to a run without mutating build history."""
    if game not in {"elden_ring", "nrftw", "mortal_shell_2", "crimson_desert", "dragons_dogma_2", "enshrouded"} or not build_id or not snapshot_table_available(db):
        return False
    if game == "mortal_shell_2":
        game_key = "mortal_shell_2"
        build = db.execute(text("""
            SELECT snapshot_json
            FROM ms2_builds
            WHERE id=:build_id AND user_id=:user_id
            LIMIT 1
        """), {
            "build_id": build_id,
            "user_id": user_id,
        }).mappings().first()
    elif game == "crimson_desert":
        game_key = "crimson_desert"
        build = db.execute(text("""
            SELECT snapshot_json
            FROM cd_builds
            WHERE id=:build_id AND user_id=:user_id
            LIMIT 1
        """), {
            "build_id": build_id,
            "user_id": user_id,
        }).mappings().first()
    elif game in {"dragons_dogma_2", "enshrouded"}:
        game_key = game
        build = db.execute(text("""
            SELECT state_json FROM sl_wiki_builds
            WHERE id=:build_id AND user_id=:user_id
              AND game_id=:game_id LIMIT 1
        """), {
            "build_id": build_id,
            "user_id": user_id,
            "game_id": game,
        }).mappings().first()
    elif game == "nrftw":
        game_key = "no_rest_for_the_wicked"
        build = db.execute(text("""
            SELECT payload_json
            FROM sl_builds_v2
            WHERE id=:build_id AND user_id=:user_id AND game_key=:game_key
            LIMIT 1
        """), {
            "build_id": build_id,
            "user_id": user_id,
            "game_key": game_key,
        }).mappings().first()
    else:
        game_key = "err" if game_mode == "err" else "elden_ring"
        table = "sl_err_builds" if game_key == "err" else "sl_er_builds"
        build = db.execute(text(
            f"SELECT * FROM {table} WHERE id=:build_id AND user_id=:user_id LIMIT 1"
        ), {"build_id": build_id, "user_id": user_id}).mappings().first()
    if not build:
        return False
    if game_key in {"no_rest_for_the_wicked", "mortal_shell_2", "crimson_desert", "dragons_dogma_2", "enshrouded"}:
        try:
            payload_column = (
                "snapshot_json" if game_key in {"mortal_shell_2", "crimson_desert"}
                else "state_json" if game_key in {"dragons_dogma_2", "enshrouded"}
                else "payload_json"
            )
            payload = json.loads(build[payload_column] or "")
        except (TypeError, ValueError, json.JSONDecodeError):
            return False
        if not isinstance(payload, dict):
            return False
        payload_json = canonical_snapshot(payload)
    else:
        payload_json = canonical_snapshot(snapshot_from_row(build, game_key))
    version = _latest_matching_version(db, game_key, build_id, payload_json)
    db.execute(text(f"""
        INSERT IGNORE INTO {RUN_SNAPSHOT_TABLE}
            (session_id, game_key, build_id, build_version, payload_json,
             capture_source, captured_at)
        VALUES
            (:session_id, :game_key, :build_id, :build_version, :payload_json,
             'run_start', :captured_at)
    """), {
        "session_id": session_id,
        "game_key": game_key,
        "build_id": build_id,
        "build_version": int(version) if version is not None else None,
        "payload_json": payload_json,
        "captured_at": int(captured_at),
    })
    if segment_table_available(db):
        existing_segment = db.execute(text(f"""
            SELECT id FROM {RUN_SEGMENT_TABLE}
            WHERE session_id=:session_id
            ORDER BY starts_at DESC, id DESC LIMIT 1
        """), {"session_id": session_id}).first()
        if not existing_segment:
            _insert_segment(
                db,
                session_id=session_id,
                game_key=game_key,
                build_id=build_id,
                build_version=version,
                payload_json=payload_json,
                source="run_start",
                starts_at=captured_at,
            )
    return True


def advance_active_run_build_segments(
    db, *, user_id, game_key, build_id, build_version, payload_json,
    captured_at,
):
    """Switch linked active runs to a newly saved immutable build revision."""
    if game_key not in {
        "elden_ring", "err", "no_rest_for_the_wicked", "mortal_shell_2",
        "crimson_desert",
    } or not segment_table_available(db):
        return 0
    if game_key == "mortal_shell_2":
        session_game = "mortal_shell_2"
        game_mode = "retail"
    elif game_key == "crimson_desert":
        session_game = "crimson_desert"
        game_mode = "retail"
    elif game_key == "no_rest_for_the_wicked":
        session_game = "nrftw"
        game_mode = "early_access"
    else:
        session_game = "elden_ring"
        game_mode = "err" if game_key == "err" else "vanilla"
    sessions = db.execute(text("""
        SELECT s.id, s.started_at,
               COALESCE(s.death_count, 0) AS death_count,
               COALESCE(s.lifetime_playtime_sec, 0) AS listener_seconds,
               (SELECT COUNT(*) FROM sl_session_bosses sb
                WHERE sb.session_id=s.id AND sb.is_defeated=1) AS bosses_defeated
        FROM sl_collection_sessions s
        WHERE s.user_id=:user_id AND s.game=:session_game
          AND s.game_mode=:game_mode AND s.build_id=:build_id
          AND s.ended_at IS NULL
        ORDER BY s.id
        FOR UPDATE
    """), {
        "user_id": user_id,
        "session_game": session_game,
        "game_mode": game_mode,
        "build_id": build_id,
    }).mappings().all()
    advanced = 0
    for session in sessions:
        current = db.execute(text(f"""
            SELECT id, build_version, payload_json, starts_at
            FROM {RUN_SEGMENT_TABLE}
            WHERE session_id=:session_id AND ends_at IS NULL
            ORDER BY starts_at DESC, id DESC LIMIT 1
            FOR UPDATE
        """), {"session_id": session["id"]}).mappings().first()

        if not current:
            pinned = db.execute(text(f"""
                SELECT build_version, payload_json, captured_at
                FROM {RUN_SNAPSHOT_TABLE}
                WHERE session_id=:session_id AND game_key=:game_key
                LIMIT 1
            """), {
                "session_id": session["id"],
                "game_key": game_key,
            }).mappings().first() if snapshot_table_available(db) else None
            if pinned:
                _insert_segment(
                    db,
                    session_id=session["id"],
                    game_key=game_key,
                    build_id=build_id,
                    build_version=pinned.get("build_version"),
                    payload_json=pinned["payload_json"],
                    source="run_start_migration",
                    starts_at=pinned.get("captured_at") or session["started_at"],
                    ends_at=captured_at,
                    death_count_end=session["death_count"],
                    listener_seconds_end=session["listener_seconds"],
                    bosses_defeated_end=session["bosses_defeated"],
                )
            current = None

        if current and current["payload_json"] == payload_json:
            continue
        if current:
            db.execute(text(f"""
                UPDATE {RUN_SEGMENT_TABLE}
                SET ends_at=:captured_at,
                    death_count_end=:death_count,
                    listener_seconds_end=:listener_seconds,
                    bosses_defeated_end=:bosses_defeated
                WHERE id=:segment_id AND ends_at IS NULL
            """), {
                "captured_at": int(captured_at),
                "segment_id": current["id"],
                "death_count": int(session["death_count"] or 0),
                "listener_seconds": int(session["listener_seconds"] or 0),
                "bosses_defeated": int(session["bosses_defeated"] or 0),
            })
        _insert_segment(
            db,
            session_id=session["id"],
            game_key=game_key,
            build_id=build_id,
            build_version=build_version,
            payload_json=payload_json,
            source="build_save",
            starts_at=captured_at,
            death_count_start=session["death_count"],
            listener_seconds_start=session["listener_seconds"],
            bosses_defeated_start=session["bosses_defeated"],
        )
        advanced += 1
    return advanced


def close_active_run_build_segment(
    db, *, session_id, ended_at, death_count, listener_seconds,
    bosses_defeated,
):
    """Freeze the final revision boundary when a run ends."""
    if not segment_table_available(db):
        return False
    result = db.execute(text(f"""
        UPDATE {RUN_SEGMENT_TABLE}
        SET ends_at=:ended_at,
            death_count_end=:death_count,
            listener_seconds_end=:listener_seconds,
            bosses_defeated_end=:bosses_defeated
        WHERE session_id=:session_id AND ends_at IS NULL
    """), {
        "session_id": session_id,
        "ended_at": int(ended_at),
        "death_count": int(death_count or 0),
        "listener_seconds": int(listener_seconds or 0),
        "bosses_defeated": int(bosses_defeated or 0),
    })
    return bool(result.rowcount)


def seed_active_rollout_segments(db):
    """Seed pre-segmentation active runs only when run/build identity matches.

    This is deliberately labeled as rollout evidence: the current linked build
    matched the active run name when segmentation was installed, but it was not
    immutably captured at the original run start.
    """
    if not snapshot_table_available(db) or not segment_table_available(db):
        return 0
    rows = db.execute(text(f"""
        SELECT s.id, s.user_id, s.build_id, s.build_name, s.game_mode,
               s.started_at
        FROM sl_collection_sessions s
        LEFT JOIN {RUN_SEGMENT_TABLE} segment ON segment.session_id=s.id
        WHERE s.game='elden_ring' AND s.ended_at IS NULL
          AND s.build_id IS NOT NULL AND segment.id IS NULL
        ORDER BY s.id
        FOR UPDATE
    """)).mappings().all()
    captured_at = int(time.time())
    inserted = 0
    for row in rows:
        game_key = "err" if row.get("game_mode") == "err" else "elden_ring"
        table = "sl_err_builds" if game_key == "err" else "sl_er_builds"
        build = db.execute(text(
            f"SELECT * FROM {table} WHERE id=:build_id AND user_id=:user_id LIMIT 1"
        ), {
            "build_id": row["build_id"],
            "user_id": row["user_id"],
        }).mappings().first()
        if not build:
            continue
        if str(build.get("name") or "").strip() != str(row.get("build_name") or "").strip():
            continue
        payload_json = canonical_snapshot(snapshot_from_row(build, game_key))
        version = _latest_matching_version(
            db, game_key, row["build_id"], payload_json,
        )
        db.execute(text(f"""
            INSERT IGNORE INTO {RUN_SNAPSHOT_TABLE}
                (session_id, game_key, build_id, build_version, payload_json,
                 capture_source, captured_at)
            VALUES
                (:session_id, :game_key, :build_id, :build_version,
                 :payload_json, 'active_rollout_baseline', :captured_at)
        """), {
            "session_id": row["id"],
            "game_key": game_key,
            "build_id": row["build_id"],
            "build_version": version,
            "payload_json": payload_json,
            "captured_at": captured_at,
        })
        _insert_segment(
            db,
            session_id=row["id"],
            game_key=game_key,
            build_id=row["build_id"],
            build_version=version,
            payload_json=payload_json,
            source="active_rollout_baseline",
            starts_at=row["started_at"],
        )
        inserted += 1
    return inserted


def backfill_proven_run_snapshots(db):
    """Backfill only when an immutable build version predates the run."""
    if not snapshot_table_available(db):
        return 0
    rows = db.execute(text(f"""
        SELECT s.id AS session_id, s.build_id, s.started_at,
               CASE WHEN s.game_mode='err' THEN 'err' ELSE 'elden_ring' END AS game_key
        FROM sl_collection_sessions s
        LEFT JOIN {RUN_SNAPSHOT_TABLE} snap ON snap.session_id=s.id
        WHERE s.game='elden_ring' AND s.build_id IS NOT NULL
          AND s.started_at IS NOT NULL AND snap.session_id IS NULL
        ORDER BY s.id
    """)).mappings().all()
    inserted = 0
    for row in rows:
        history = db.execute(text(f"""
            SELECT version_number, payload_json, created_at
            FROM {HISTORY_TABLE}
            WHERE game_key=:game_key AND build_id=:build_id
              AND created_at<=:started_at
            ORDER BY created_at DESC, version_number DESC
            LIMIT 1
        """), dict(row)).mappings().first()
        if not history:
            continue
        # Validate that this is a JSON object before making it permanent run
        # evidence. Invalid legacy payloads stay unavailable.
        try:
            payload = json.loads(history["payload_json"] or "")
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        if not isinstance(payload, dict):
            continue
        result = db.execute(text(f"""
            INSERT IGNORE INTO {RUN_SNAPSHOT_TABLE}
                (session_id, game_key, build_id, build_version, payload_json,
                 capture_source, captured_at)
            VALUES
                (:session_id, :game_key, :build_id, :version_number,
                 :payload_json, 'history_backfill', :started_at)
        """), {
            **dict(row),
            "version_number": history["version_number"],
            "payload_json": history["payload_json"],
        })
        inserted += max(0, int(result.rowcount or 0))
    return inserted
