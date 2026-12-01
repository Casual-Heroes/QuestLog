"""Deterministic ER/ERR run comparisons.

This module is intentionally computation-first.  It turns recorded QuestLog
evidence into a versioned, serializable contract; presentation and any future
AI explanation sit on top of this result and never replace it.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from statistics import mean, pstdev

from sqlalchemy import text

from .soulslike_build_history import (
    snapshot_detail,
    snapshot_summaries,
    snapshot_summary,
)
from .soulslike_boss_catalog import (
    boss_is_superseded,
    boss_was_defeated,
    player_facing_boss,
)
from .soulslike_run_snapshots import (
    RUN_SEGMENT_TABLE,
    RUN_SNAPSHOT_TABLE,
    segment_table_available,
    snapshot_table_available,
)


SCHEMA_VERSION = "soulslike.run-comparison.v1"
COMBAT_STATS = ("strength", "dexterity", "intelligence", "faith", "arcane")
NRFTW_GAME_KEY = "no_rest_for_the_wicked"
MORTAL_SHELL_2_GAME_KEY = "mortal_shell_2"
NRFTW_STATS = (
    "strength", "dexterity", "intelligence", "faith", "focus",
)
ANALYSIS_STATS = tuple(dict.fromkeys((*COMBAT_STATS, *NRFTW_STATS)))
MAJOR_BOSS_TIERS = frozenset({"great_enemy", "legend", "demigod", "god"})
REVISION_COMPARISON_MIN_SECONDS = 30 * 60


def _integer(value, default=0):
    try:
        return int(value if value is not None else default)
    except (TypeError, ValueError):
        return default


def _number(value, digits=1):
    if value is None:
        return None
    return round(float(value), digits)


def _duration_label(seconds):
    if seconds is None:
        return "Not recorded"
    seconds = max(0, _integer(seconds))
    hours, remainder = divmod(seconds, 3600)
    minutes, secs = divmod(remainder, 60)
    return f"{hours}h {minutes:02d}m" if hours else f"{minutes}m {secs:02d}s"


def _boss_identity(boss_key, boss_name):
    if boss_key:
        return f"key:{str(boss_key).strip().lower()}"
    normalized = re.sub(r"[^a-z0-9]+", "-", str(boss_name or "unknown").lower())
    return f"name:{normalized.strip('-') or 'unknown'}"


def _run_mode(row):
    if row.get("game") == "nrftw":
        return "early_access"
    if row.get("game") == MORTAL_SHELL_2_GAME_KEY:
        return "retail"
    if row.get("game") == "crimson_desert":
        return "retail"
    return "err" if row.get("game_mode") == "err" else "vanilla"


def _run_game_key(row):
    if row.get("game") == "nrftw":
        return NRFTW_GAME_KEY
    if row.get("game") == MORTAL_SHELL_2_GAME_KEY:
        return MORTAL_SHELL_2_GAME_KEY
    if row.get("game") == "crimson_desert":
        return "crimson_desert"
    return "err" if _run_mode(row) == "err" else "elden_ring"


def _game_label(row):
    if row.get("game") == "nrftw":
        return "No Rest for the Wicked"
    if row.get("game") == MORTAL_SHELL_2_GAME_KEY:
        return "Mortal Shell II"
    if row.get("game") == "crimson_desert":
        return "Crimson Desert"
    return "Elden Ring Reforged" if _run_mode(row) == "err" else "Elden Ring"


def _session_deaths(row):
    # death_count is the entire tracked run; session_death_count is only the
    # current sitting and resets whenever the game is relaunched.
    return max(0, _integer(row.get("death_count")))


def _safe_json(value, default):
    if isinstance(value, type(default)):
        return value
    try:
        parsed = json.loads(value or "")
    except (TypeError, ValueError, json.JSONDecodeError):
        return default
    return parsed if isinstance(parsed, type(default)) else default


def _present_build_snapshot(
    db, snapshot, *, version, captured_at, game='elden_ring',
    include_detail=True, build_id=None, fallback_name='', summary=None,
):
    if not snapshot:
        return None
    if game == NRFTW_GAME_KEY:
        from app.no_rest_for_the_wicked.releases import item_name, load_release_dataset, valid_item_id

        release_id = str(snapshot.get("snapshot") or "")
        catalog = load_release_dataset(release_id, "nrftw_items") or {}
        item_labels = {
            str(item.get("id")): item_name(item)
            for item in catalog.get("items") or []
            if valid_item_id(str(item.get("id") or ""))
        }
        sets = snapshot.get("sets") if isinstance(snapshot.get("sets"), list) else []
        first_set = sets[0] if sets and isinstance(sets[0], dict) else {}
        character = (
            snapshot.get("character")
            if isinstance(snapshot.get("character"), dict) else {}
        )
        attributes = (
            character.get("attributes")
            if isinstance(character.get("attributes"), dict) else {}
        )
        recorded_stats = {
            stat: (
                _integer(attributes.get(stat))
                if attributes.get(stat) not in (None, "") else None
            )
            for stat in NRFTW_STATS
        }
        ranked_stats = sorted(
            (
                (stat, value) for stat, value in recorded_stats.items()
                if value is not None
            ),
            key=lambda item: (-item[1], NRFTW_STATS.index(item[0])),
        )
        primary = [
            {"stat": stat, "label": stat.title(), "value": value}
            for stat, value in ranked_stats[:2]
        ]
        metadata = None
        if build_id and version is not None:
            metadata = db.execute(text("""
                SELECT name, description
                FROM sl_build_revisions
                WHERE build_id=:build_id AND revision_number=:version
                LIMIT 1
            """), {
                "build_id": build_id,
                "version": version,
            }).mappings().first()
        metadata = metadata or {}
        fingerprint = hashlib.sha256(json.dumps(
            snapshot, sort_keys=True, separators=(",", ":"), default=str,
        ).encode("utf-8")).hexdigest()[:12]
        weapon_id = str(first_set.get("weapon") or "")
        offhand_id = str(first_set.get("offhand") or "")
        build_name = metadata.get("name") or fallback_name or "Wicked build"
        build_description = metadata.get("description") or ""
        armor = snapshot.get("armor") if isinstance(snapshot.get("armor"), dict) else {}
        rings = snapshot.get("rings") if isinstance(snapshot.get("rings"), list) else []
        equipment_detail = []
        for index, equipment in enumerate(sets):
            if not isinstance(equipment, dict):
                continue
            for hand, field in (("Weapon", "weapon"), ("Offhand", "offhand")):
                item_id = str(equipment.get(field) or "")
                if item_id:
                    equipment_detail.append({
                        "slot": f"Set {index + 1} {hand}",
                        "name": item_labels.get(item_id, "Unavailable item"),
                        "skill": "",
                        "affinity": "",
                        "enkindle_affix": "",
                    })
        detail = {
            "name": build_name,
            "description": build_description,
            "level": _integer(character.get("level"), 1),
            "class_name": "Early Access character",
            "playstyle": str(snapshot.get("run_mode") or "leveling"),
            "stats": [
                {"label": stat.title(), "value": value}
                for stat, value in recorded_stats.items() if value is not None
            ],
            "weapons": equipment_detail,
            "armor": [
                {
                    "slot": slot.title(),
                    "name": item_labels.get(str(item_id or ""), "Empty"),
                }
                for slot, item_id in armor.items() if item_id
            ],
            "talismans": [
                {
                    "slot": f"Ring {index + 1}",
                    "name": item_labels.get(str(item_id or ""), "Empty"),
                }
                for index, item_id in enumerate(rings) if item_id
            ],
            "spells": "Empty",
            "support": [{"label": "Catalog", "value": release_id}],
            "curios": [],
            "runes": [],
        }
        return {
            "snapshot_version": _integer(version) if version is not None else None,
            "snapshot_fingerprint": fingerprint,
            "snapshot_at": _integer(captured_at),
            "catalog_release_id": release_id,
            "name": build_name,
            "description": build_description,
            "level": _integer(character.get("level"), 1),
            "class_name": "Early Access character",
            "rh1_name": item_labels.get(weapon_id, "Unavailable item" if weapon_id else "Empty"),
            "lh1_name": item_labels.get(offhand_id, "Unavailable item" if offhand_id else "Empty"),
            "primary_stats": primary,
            "stats": recorded_stats,
            "archetype": " / ".join(item["label"] for item in primary),
            "detail": detail if include_detail else {},
        }
    detail = snapshot_detail(db, snapshot, game) if include_detail else None
    summary = detail or summary or snapshot_summary(db, snapshot)
    recorded_stats = {
        stat: (
            _integer(snapshot.get(stat))
            if snapshot.get(stat) not in (None, "") else None
        )
        for stat in COMBAT_STATS
    }
    ranked_stats = sorted(
        (
            (stat, value) for stat, value in recorded_stats.items()
            if value is not None
        ),
        key=lambda item: (-item[1], COMBAT_STATS.index(item[0])),
    )
    primary = [
        {"stat": stat, "label": stat.title(), "value": value}
        for stat, value in ranked_stats[:2]
    ]
    archetype = " / ".join(item["label"] for item in primary)
    fingerprint = hashlib.sha256(json.dumps(
        snapshot, sort_keys=True, separators=(",", ":"), default=str,
    ).encode("utf-8")).hexdigest()[:12]
    return {
        "snapshot_version": _integer(version) if version is not None else None,
        "snapshot_fingerprint": fingerprint,
        "snapshot_at": _integer(captured_at),
        "name": summary["name"],
        "description": summary["description"],
        "level": summary["level"],
        "class_name": summary["class_name"],
        "rh1_name": summary["rh1_name"],
        "lh1_name": summary["lh1_name"],
        "primary_stats": primary,
        "stats": recorded_stats,
        "archetype": archetype,
        "detail": detail or {},
    }


def _load_build_snapshot(db, row, *, include_build_detail=False):
    """Return only a build snapshot proven to exist at or before run start."""
    build_id = row.get("build_id")
    started_at = row.get("started_at")
    if not build_id or not started_at:
        return None, "not_recorded"
    game_key = _run_game_key(row)

    if snapshot_table_available(db):
        pinned = db.execute(text(f"""
            SELECT build_version, payload_json, captured_at, capture_source
            FROM {RUN_SNAPSHOT_TABLE}
            WHERE session_id=:session_id AND game_key=:game_key
            LIMIT 1
        """), {
            "session_id": row.get("id"),
            "game_key": game_key,
        }).mappings().first()
        if pinned:
            snapshot = _safe_json(pinned.get("payload_json"), {})
            presented = _present_build_snapshot(
                db, snapshot,
                version=pinned.get("build_version"),
                captured_at=pinned.get("captured_at"),
                game=game_key,
                include_detail=include_build_detail,
                build_id=build_id,
                fallback_name=row.get("build_name") or "",
            )
            if presented:
                presented["build_id"] = _integer(build_id)
                return presented, pinned.get("capture_source") or "run_start"

    if game_key == NRFTW_GAME_KEY:
        history = db.execute(text("""
            SELECT revision_number AS version_number, payload_json, created_at
            FROM sl_build_revisions
            WHERE build_id=:build_id AND created_at<=:started_at
            ORDER BY created_at DESC, revision_number DESC
            LIMIT 1
        """), {
            "build_id": build_id,
            "started_at": started_at,
        }).mappings().first()
    elif game_key in {"elden_ring", "err"}:
        history = db.execute(text("""
            SELECT version_number, payload_json, created_at
            FROM sl_er_build_history
            WHERE game_key=:game_key
              AND build_id=:build_id
              AND created_at<=:started_at
            ORDER BY created_at DESC, version_number DESC
            LIMIT 1
        """), {
            "game_key": game_key,
            "build_id": build_id,
            "started_at": started_at,
        }).mappings().first()
    else:
        # MS2 runs can already produce session/run evidence, but build history
        # begins only after the verified shell/weapon package and builder land.
        return None, "historical_snapshot_unavailable"
    if not history:
        return None, "historical_snapshot_unavailable"
    snapshot = _safe_json(history.get("payload_json"), {})
    presented = _present_build_snapshot(
        db, snapshot,
        version=history.get("version_number"),
        captured_at=history.get("created_at"),
        game=game_key,
        include_detail=include_build_detail,
        build_id=build_id,
        fallback_name=row.get("build_name") or "",
    )
    if not presented:
        return None, "historical_snapshot_unavailable"
    presented["build_id"] = _integer(build_id)
    return presented, "snapshot_at_or_before_run"


def _load_run_build_segments(
    db, row, death_rows, boss_rows, *, include_build_detail=False,
):
    """Attribute recorded run evidence to immutable in-run build revisions."""
    if not segment_table_available(db):
        return []
    records = db.execute(text(f"""
        SELECT id, build_id, build_version, payload_json, capture_source,
               starts_at, ends_at, death_count_start, death_count_end,
               listener_seconds_start, listener_seconds_end,
               bosses_defeated_start, bosses_defeated_end
        FROM {RUN_SEGMENT_TABLE}
        WHERE session_id=:session_id
        ORDER BY starts_at ASC, id ASC
    """), {"session_id": row["id"]}).mappings().all()
    if not records:
        return []

    # A long-running Journey can contain dozens of immutable revisions. The
    # compact report does not need three catalog queries for every revision,
    # so resolve all class and weapon labels in two batched lookups.
    segment_snapshots = {
        record.get("id"): _safe_json(record.get("payload_json"), {})
        for record in records
    }
    segment_summaries = {}
    game_key = _run_game_key(row)
    if not include_build_detail and game_key != NRFTW_GAME_KEY:
        summary_ids = [
            record.get("id") for record in records
            if segment_snapshots.get(record.get("id"))
        ]
        summaries = snapshot_summaries(
            db,
            [segment_snapshots[segment_id] for segment_id in summary_ids],
        )
        segment_summaries.update(zip(summary_ids, summaries))

    run_deaths = _session_deaths(row)
    run_tracked = _integer(row.get("lifetime_playtime_sec"))
    run_bosses = sum(
        boss_was_defeated(boss.get("is_defeated"), boss.get("defeated_at"))
        for boss in boss_rows
    )
    observed_at = _integer(row.get("observed_at"))
    listener_last_ping = _integer(row.get("listener_last_ping"), 0)
    game_stopped_at = _integer(row.get("game_stopped_at"), 0)
    run_end = _integer(row.get("ended_at")) or observed_at
    segments = []
    for record in records:
        start = _integer(record.get("starts_at"))
        end = _integer(record.get("ends_at")) or run_end
        death_start = _integer(record.get("death_count_start"))
        death_end = (
            _integer(record.get("death_count_end"))
            if record.get("death_count_end") is not None else run_deaths
        )
        tracked_start = _integer(record.get("listener_seconds_start"))
        tracked_end = (
            _integer(record.get("listener_seconds_end"))
            if record.get("listener_seconds_end") is not None else run_tracked
        )
        boss_start = _integer(record.get("bosses_defeated_start"))
        boss_end = (
            _integer(record.get("bosses_defeated_end"))
            if record.get("bosses_defeated_end") is not None else run_bosses
        )
        deaths = max(0, death_end - death_start)
        tracked = max(0, tracked_end - tracked_start)
        clears = max(0, boss_end - boss_start)

        segment_death_rows = [
            death for death in death_rows
            if start <= _integer(death.get("died_at"))
            and (not end or _integer(death.get("died_at")) < end)
        ]
        segment_clear_rows = [
            boss for boss in boss_rows
            if boss_was_defeated(
                boss.get("is_defeated"), boss.get("defeated_at")
            )
            and start <= _integer(boss.get("defeated_at"))
            and (not end or _integer(boss.get("defeated_at")) < end)
        ]
        attributed_deaths = sum(
            bool(death.get("boss_key") or death.get("boss_name"))
            for death in segment_death_rows
        )
        timestamped_clears = len(segment_clear_rows)
        # Counters are canonical; timestamped clears support observed-attempt
        # attribution without changing a segment total when old data lacks a
        # defeated_at value.
        observed_attempts = attributed_deaths + timestamped_clears
        has_recorded_activity = bool(tracked or deaths or clears)
        activity_timestamps = [
            _integer(death.get("died_at"), 0)
            for death in segment_death_rows
        ] + [
            _integer(boss.get("defeated_at"), 0)
            for boss in segment_clear_rows
        ]
        for timestamp in (listener_last_ping, game_stopped_at):
            if start <= timestamp and (not end or timestamp <= end):
                activity_timestamps.append(timestamp)
        # Historical listener totals prove that a segment was used even when
        # the old app did not preserve a heartbeat per segment. In that case,
        # its closing revision boundary is the safest last-used upper bound.
        if has_recorded_activity and not activity_timestamps and end:
            activity_timestamps.append(end)
        last_activity_at = (
            max(activity_timestamps) if has_recorded_activity and activity_timestamps
            else None
        )
        snapshot = segment_snapshots.get(record.get("id")) or {}
        build = _present_build_snapshot(
            db, snapshot,
            version=record.get("build_version"),
            captured_at=start,
            game=game_key,
            include_detail=include_build_detail,
            build_id=record.get("build_id"),
            fallback_name=row.get("build_name") or "",
            summary=segment_summaries.get(record.get("id")),
        )
        if build:
            build["build_id"] = _integer(record.get("build_id"))
        segment_bosses = []
        deaths_by_key = Counter(
            str(death.get("boss_key") or "").strip().lower()
            for death in segment_death_rows if death.get("boss_key")
        )
        deaths_by_name = Counter(
            _boss_identity(None, death.get("boss_name"))
            for death in segment_death_rows
            if not death.get("boss_key") and death.get("boss_name")
        )
        cleared_bosses = {id(boss) for boss in segment_clear_rows}
        for boss in boss_rows:
            identity = _boss_identity(
                boss.get("boss_key"), boss.get("boss_name"),
            )
            key = str(boss.get("boss_key") or "").strip().lower()
            name_identity = _boss_identity(None, boss.get("boss_name"))
            recorded_deaths = (
                deaths_by_key.get(key, 0)
                if key else deaths_by_name.get(name_identity, 0)
            )
            defeated_at = _integer(boss.get("defeated_at"), 0)
            cleared = id(boss) in cleared_bosses
            if recorded_deaths or cleared:
                segment_bosses.append({
                    "identity": identity,
                    "name": boss.get("boss_name") or "Unknown boss",
                    "tier": boss.get("tier") or "",
                    "recorded_deaths": recorded_deaths,
                    "cleared": cleared,
                    "time_from_segment_start_to_clear_seconds": (
                        max(0, defeated_at - start) if cleared else None
                    ),
                    "observed_attempts": recorded_deaths + (1 if cleared else 0),
                })
        segments.append({
            "segment_id": _integer(record.get("id")),
            "run_token": row.get("session_token"),
            "run_name": row.get("build_name") or "Untitled run",
            "run_started_at": _integer(row.get("started_at")),
            "starts_at": start,
            "ends_at": end or None,
            "is_current": record.get("ends_at") is None,
            "capture_source": record.get("capture_source") or "run_start",
            "has_recorded_activity": has_recorded_activity,
            "last_activity_at": last_activity_at,
            "evidence_quality": (
                "rollout_baseline"
                if record.get("capture_source") == "active_rollout_baseline"
                else "immutable"
            ),
            "build": build,
            "bosses": segment_bosses,
            "metrics": {
                "deaths": deaths,
                "tracked_play_seconds": tracked or None,
                "bosses_defeated": clears,
                "boss_attributed_deaths": attributed_deaths,
                "observed_attempts_cleared_bosses": observed_attempts,
                "average_observed_attempts_per_clear": (
                    round(observed_attempts / timestamped_clears, 2)
                    if timestamped_clears else None
                ),
                "recorded_deaths_per_clear": (
                    round(deaths / clears, 2) if clears else None
                ),
                "deaths_per_tracked_hour": (
                    round(deaths * 3600 / tracked, 2) if tracked else None
                ),
                "bosses_per_tracked_hour": (
                    round(clears * 3600 / tracked, 2) if tracked else None
                ),
            },
        })
    return segments


def _load_run(db, user_id, token, *, include_build_detail=False):
    row = db.execute(text("""
        SELECT id, session_token, build_id, build_name, game, game_mode,
               started_at, ended_at, death_count, session_death_count,
               session_death_baseline, listener_session_sec,
               lifetime_playtime_sec,
               listener_last_ping, listener_game_running, game_stopped_at,
               total_survival_sec, longest_life_sec, hollow_streak,
               time_in_hollow_sec, reset_count, undo_count, is_hardcore,
               hc_completed, is_public,
               last_attempted_boss AS focused_boss,
               last_attempted_boss_key AS focused_boss_key,
               UNIX_TIMESTAMP() AS observed_at
        FROM sl_collection_sessions
        WHERE session_token=:token
          AND user_id=:user_id
          AND game IN ('elden_ring', 'nrftw', 'mortal_shell_2', 'crimson_desert')
          AND COALESCE(is_archived, 0) != 2
        LIMIT 1
    """), {"token": token, "user_id": user_id}).mappings().first()
    if not row:
        return None
    row = dict(row)

    boss_rows = db.execute(text("""
        SELECT boss_key, boss_name, location, region, tier,
               is_defeated, defeated_at
        FROM sl_session_bosses
        WHERE session_id=:session_id
    """), {"session_id": row["id"]}).mappings().all()
    death_rows = db.execute(text("""
        SELECT boss_key, boss_name, died_at, life_duration_sec
        FROM sl_death_events
        WHERE session_id=:session_id
        ORDER BY died_at ASC, id ASC
    """), {"session_id": row["id"]}).mappings().all()
    item_counts = db.execute(text("""
        SELECT COUNT(*) AS total,
               COALESCE(SUM(CASE WHEN is_collected=1 THEN 1 ELSE 0 END), 0) AS found
        FROM sl_collection_item_status
        WHERE session_id=:session_id
    """), {"session_id": row["id"]}).mappings().first() or {}

    all_boss_rows = list(boss_rows)
    defeated_boss_keys = {
        boss.get("boss_key") for boss in all_boss_rows
        if boss_was_defeated(
            boss.get("is_defeated"), boss.get("defeated_at")
        )
    }
    boss_rows = [
        boss for boss in all_boss_rows
        if not boss_is_superseded(boss.get("boss_key"), defeated_boss_keys)
    ]

    boss_attributed_deaths = 0
    unattributed_deaths = 0
    for death in death_rows:
        if death.get("boss_key") or death.get("boss_name"):
            boss_attributed_deaths += 1
        else:
            unattributed_deaths += 1

    # Resolve name-only legacy events against the complete historical catalog
    # before hiding superseded rows. Otherwise removing one duplicate name can
    # incorrectly move its ambiguous deaths onto the remaining encounter.
    recorded_deaths_by_boss = _recorded_boss_deaths(all_boss_rows, death_rows)

    bosses = []
    started_at = _integer(row.get("started_at"))
    for boss in boss_rows:
        display_boss = player_facing_boss({
            "key": boss.get("boss_key"),
            "name": boss.get("boss_name"),
            "location": boss.get("location"),
            "region": boss.get("region"),
            "tier": boss.get("tier"),
        })
        identity = _boss_identity(boss.get("boss_key"), boss.get("boss_name"))
        defeated = boss_was_defeated(
            boss.get("is_defeated"), boss.get("defeated_at")
        )
        recorded_deaths = recorded_deaths_by_boss.get(id(boss), 0)
        defeated_at = _integer(boss.get("defeated_at"), 0) or None
        time_to_defeat = (
            max(0, defeated_at - started_at)
            if defeated and defeated_at and started_at else None
        )
        bosses.append({
            "identity": identity,
            "boss_key": boss.get("boss_key") or "",
            "name": display_boss.get("name") or "Unknown boss",
            "location": display_boss.get("location") or "",
            "region": display_boss.get("region") or "",
            "tier": display_boss.get("tier") or "",
            "tier_label": display_boss.get("tier_label") or "Boss",
            "is_major": str(display_boss.get("tier") or "").strip().lower().replace(
                " ", "_"
            ).replace("-", "_") in MAJOR_BOSS_TIERS,
            "defeated": defeated,
            "defeated_at": defeated_at,
            "recorded_deaths": recorded_deaths,
            "observed_attempts": recorded_deaths + (1 if defeated else 0),
            "time_to_defeat_seconds": time_to_defeat,
            "time_to_defeat_label": _duration_label(time_to_defeat),
        })
    bosses.sort(key=lambda boss: (not boss["defeated"], boss["name"].lower()))

    defeated = [boss for boss in bosses if boss["defeated"]]
    observed_attempts = sum(boss["observed_attempts"] for boss in defeated)
    defeated_major = [boss for boss in defeated if boss["is_major"]]
    major_observed_attempts = sum(
        boss["observed_attempts"] for boss in defeated_major
    )
    build, build_provenance = _load_build_snapshot(
        db, row, include_build_detail=include_build_detail,
    )
    effective_end = _integer(row.get("ended_at")) or _integer(row.get("observed_at"))
    elapsed = max(0, effective_end - _integer(row.get("started_at")))
    tracked = _integer(row.get("lifetime_playtime_sec")) or None
    result = {
        "token": row["session_token"],
        "build_id": _integer(row.get("build_id")) or None,
        "build_name": row.get("build_name") or "Untitled run",
        "game": row.get("game") or "elden_ring",
        "game_mode": _run_mode(row),
        "game_label": _game_label(row),
        "started_at": _integer(row.get("started_at")),
        "ended_at": _integer(row.get("ended_at")) or None,
        "observed_at": _integer(row.get("observed_at")),
        "is_active": row.get("ended_at") is None,
        "status": "active" if row.get("ended_at") is None else "completed",
        "focused_boss": row.get("focused_boss") or "",
        "focused_boss_key": row.get("focused_boss_key") or "",
        "metrics": {
            "deaths": _session_deaths(row),
            "tracked_play_seconds": tracked,
            "tracked_play_label": _duration_label(tracked),
            "elapsed_journey_seconds": elapsed,
            "elapsed_journey_label": _duration_label(elapsed),
            "longest_life_seconds": _integer(row.get("longest_life_sec")),
            "longest_life_label": _duration_label(row.get("longest_life_sec")),
            "survival_seconds": _integer(row.get("total_survival_sec")),
            "bosses_defeated": len(defeated),
            "bosses_total": len(bosses),
            "boss_completion_percent": (
                round(len(defeated) * 100 / len(bosses), 1) if bosses else None
            ),
            "observed_attempts_cleared_bosses": observed_attempts,
            "average_observed_attempts_per_clear": (
                round(observed_attempts / len(defeated), 1) if defeated else None
            ),
            "major_bosses_defeated": len(defeated_major),
            "major_boss_observed_attempts": major_observed_attempts,
            "average_observed_attempts_per_major_clear": (
                round(major_observed_attempts / len(defeated_major), 1)
                if defeated_major else None
            ),
            "recorded_deaths_per_clear": (
                round(_session_deaths(row) / len(defeated), 2)
                if defeated else None
            ),
            "bosses_per_tracked_hour": (
                round(len(defeated) * 3600 / tracked, 2)
                if defeated and tracked else None
            ),
            "boss_attributed_deaths": boss_attributed_deaths,
            "unattributed_deaths": unattributed_deaths,
            "items_found": _integer(item_counts.get("found")),
            "items_total": _integer(item_counts.get("total")),
            "hollow_streak": _integer(row.get("hollow_streak")),
            "time_in_hollow_seconds": _integer(row.get("time_in_hollow_sec")),
            "resets": _integer(row.get("reset_count")),
            "undos": _integer(row.get("undo_count")),
        },
        "bosses": bosses,
        "build": build,
        "build_provenance": build_provenance,
    }
    result["build_segments"] = _load_run_build_segments(
        db, row, death_rows, boss_rows,
        include_build_detail=include_build_detail,
    )
    return result


def _matching_boss(items, identity):
    for item in items or []:
        if item.get("identity") == identity:
            return item
        if item.get("boss_key") or item.get("name"):
            if _boss_identity(item.get("boss_key"), item.get("name")) == identity:
                return item
    return None


def _recorded_boss_deaths(boss_rows, death_rows):
    """Attribute deaths without leaking same-named encounters together.

    Modern death events carry a stable boss key and are counted only against
    that exact encounter. Legacy name-only events are used only when that name
    identifies exactly one encounter in the journey; otherwise their location
    cannot be recovered safely.
    """
    deaths_by_key = Counter()
    legacy_deaths_by_name = Counter()
    bosses_by_name = Counter(
        _boss_identity(None, boss.get("boss_name")) for boss in boss_rows
        if boss.get("boss_name")
    )
    for death in death_rows:
        key = str(death.get("boss_key") or "").strip().lower()
        name_identity = _boss_identity(None, death.get("boss_name"))
        if key:
            deaths_by_key[key] += 1
        elif name_identity:
            legacy_deaths_by_name[name_identity] += 1

    result = {}
    for boss in boss_rows:
        key = str(boss.get("boss_key") or "").strip().lower()
        name_identity = _boss_identity(None, boss.get("boss_name"))
        count = deaths_by_key.get(key, 0) if key else 0
        if bosses_by_name.get(name_identity, 0) == 1:
            count += legacy_deaths_by_name.get(name_identity, 0)
        result[id(boss)] = count
    return result


def _boss_wall_revision_evidence(run, identity):
    """Compare boss evidence across adjacent immutable build segments."""
    results = []
    segments = sorted(
        run.get("build_segments") or [],
        key=lambda item: (item.get("starts_at") or 0, item.get("segment_id") or 0),
    )
    for before, after in zip(segments, segments[1:]):
        old = _matching_boss(before.get("bosses"), identity) or {}
        new = _matching_boss(after.get("bosses"), identity) or {}
        if not new or not old:
            continue
        old_deaths = _integer(old.get("recorded_deaths"))
        new_deaths = _integer(new.get("recorded_deaths"))
        if new.get("cleared") and not old.get("cleared"):
            signal = "cleared_after_revision"
            label = "Cleared after the build change"
        elif new_deaths < old_deaths:
            signal = "fewer_deaths"
            label = "Fewer recorded deaths after the build change"
        elif new_deaths > old_deaths:
            signal = "more_deaths"
            label = "More recorded deaths after the build change"
        else:
            signal = "steady"
            label = "No death-count change across these segments"
        before_build = before.get("build") or {}
        after_build = after.get("build") or {}
        results.append({
            "signal": signal,
            "signal_label": label,
            "before_segment_id": before.get("segment_id"),
            "after_segment_id": after.get("segment_id"),
            "before_build_id": before_build.get("build_id"),
            "after_build_id": after_build.get("build_id"),
            "before_build": _build_version_label(before_build),
            "after_build": _build_version_label(after_build),
            "before_deaths": old_deaths,
            "after_deaths": new_deaths,
            "cleared_after": bool(new.get("cleared")),
            "causation_warning": (
                "This is evidence recorded on each side of a build boundary. "
                "Route, practice, and encounter conditions can also change the result."
            ),
        })
    return results


def _boss_wall_analysis(run, play_sessions):
    """Build a game-neutral boss-pressure contract from canonical evidence."""
    if not run:
        return None
    focused_identity = _boss_identity(
        run.get("focused_boss_key"), run.get("focused_boss"),
    ) if (run.get("focused_boss_key") or run.get("focused_boss")) else ""
    analyzed = []
    for boss in run.get("bosses") or []:
        identity = boss["identity"]
        is_focused = bool(focused_identity and identity == focused_identity)
        # A selected encounter is a current target, not evidence of difficulty.
        # Wall reports require a recorded death or a clear.
        if not (boss.get("recorded_deaths") or boss.get("defeated")):
            continue

        sessions = []
        for play in reversed(play_sessions or []):
            evidence = _matching_boss(play.get("bosses"), identity)
            if not evidence:
                continue
            sessions.append({
                "session_id": play.get("id"),
                "started_at": play.get("started_at"),
                "is_live": bool(play.get("is_live")),
                "deaths": _integer(evidence.get("deaths")),
                "cleared": bool(evidence.get("cleared")),
                "observed_attempts": _integer(evidence.get("observed_attempts")),
                "average_survival_seconds": evidence.get(
                    "average_survival_seconds"
                ),
                "average_survival_label": evidence.get(
                    "average_survival_label"
                ) or _duration_label(evidence.get("average_survival_seconds")),
                "builds": play.get("builds") or [],
            })

        deaths = _integer(boss.get("recorded_deaths"))
        observed_attempts = _integer(boss.get("observed_attempts"))
        defeated = bool(boss.get("defeated"))
        stuck = bool(not defeated and (deaths >= 5 or (deaths >= 3 and len(sessions) >= 2)))
        if defeated:
            severity = "conquered"
            severity_label = "Conquered"
        elif deaths >= 10:
            severity = "entrenched_wall"
            severity_label = "Major wall"
        elif stuck:
            severity = "wall"
            severity_label = "Wall detected"
        elif deaths >= 3:
            severity = "pressure"
            severity_label = "Pressure building"
        elif deaths:
            severity = "learning"
            severity_label = "Learning the fight"
        else:
            severity = "engaged"
            severity_label = "Fight selected"

        if len(sessions) >= 2:
            confidence = "strong"
            confidence_label = "Strong evidence"
            confidence_reason = (
                f"QuestLog recorded this encounter across {len(sessions)} "
                f"play sessions, with {deaths} boss-attributed deaths."
            )
        elif deaths >= 8:
            confidence = "strong"
            confidence_label = "Strong evidence"
            confidence_reason = (
                f"QuestLog recorded {deaths} boss-attributed deaths for this "
                "specific encounter. Play-session boundaries were not recorded."
            )
        elif deaths >= 3 or observed_attempts >= 3:
            confidence = "useful"
            confidence_label = "Useful evidence"
            confidence_reason = (
                "QuestLog has at least three observed, boss-attributed attempts."
            )
        else:
            confidence = "early"
            confidence_label = "Early signal"
            confidence_reason = (
                "Only a small amount of boss-attributed evidence has been recorded."
            )

        revisions = _boss_wall_revision_evidence(run, identity)
        score = deaths + len(sessions) * 2 + (4 if is_focused else 0)
        if boss.get("is_major"):
            score += 2
        analyzed.append({
            **boss,
            "focused": is_focused,
            "stuck": stuck,
            "severity": severity,
            "severity_label": severity_label,
            "confidence": confidence,
            "confidence_label": confidence_label,
            "confidence_reason": confidence_reason,
            "pressure_score": score,
            "session_count": len(sessions),
            "sessions": sessions,
            "revision_evidence": revisions,
            "has_revision_evidence": bool(revisions),
        })

    unresolved = sorted(
        (item for item in analyzed if not item["defeated"]),
        key=lambda item: (
            item["stuck"], item["focused"], item["pressure_score"],
        ),
        reverse=True,
    )
    conquered = sorted(
        (item for item in analyzed if item["defeated"]),
        key=lambda item: item.get("defeated_at") or 0,
        reverse=True,
    )
    primary = unresolved[0] if unresolved else None
    breakthrough = next(
        (item for item in conquered if item.get("recorded_deaths")), None,
    )
    if primary and primary["stuck"]:
        conclusion = {
            "status": "wall",
            "title": f"{primary['name']} is your current wall.",
            "body": (
                f"QuestLog recorded {primary['recorded_deaths']} boss-attributed "
                f"deaths across {primary['session_count']} play session"
                f"{'s' if primary['session_count'] != 1 else ''}."
                if primary["session_count"] else
                f"QuestLog recorded {primary['recorded_deaths']} boss-attributed "
                "deaths. This journey predates recorded play-session boundaries."
            ),
        }
    elif primary:
        conclusion = {
            "status": "learning",
            "title": f"You are still learning {primary['name']}.",
            "body": (
                "QuestLog sees pressure here, but not enough evidence to call "
                "this encounter a genuine wall yet."
            ),
        }
    elif breakthrough:
        conclusion = {
            "status": "breakthrough",
            "title": f"You broke through {breakthrough['name']}.",
            "body": (
                f"The clear followed {breakthrough['recorded_deaths']} recorded "
                "boss-attributed deaths."
            ),
        }
    else:
        conclusion = {
            "status": "clear",
            "title": "No boss wall detected yet.",
            "body": (
                "Focus a boss while you play so deaths, survival, sessions, and "
                "future build changes can be tied to the correct encounter."
            ),
        }

    return {
        "schema_version": "soulslike.boss-wall.v1",
        "game": run.get("game"),
        "game_mode": run.get("game_mode"),
        "game_label": run.get("game_label"),
        "run_token": run.get("token"),
        "run_name": run.get("build_name"),
        "build_id": run.get("build_id"),
        "build_name": run.get("build_name"),
        "build": run.get("build"),
        "run_is_active": bool(run.get("is_active")),
        "conclusion": conclusion,
        "primary_wall": primary,
        "walls": unresolved,
        "conquered": conquered,
        "wall_count": sum(item["stuck"] for item in unresolved),
        "encounters_with_evidence": len(analyzed),
        "definitions": {
            "observed_attempt": (
                "A boss-attributed death plus one successful clear. QuestLog "
                "does not count attempts it did not observe."
            ),
            "wall": (
                "An uncleared encounter with at least five recorded deaths, or "
                "at least three deaths spread across two play sessions."
            ),
            "confidence": (
                "Evidence strength reflects boss-attributed deaths and repeated "
                "sessions. It is not a difficulty rating for the game."
            ),
            "build_revision": (
                "Boss evidence recorded on each side of an immutable build "
                "revision boundary. It shows what followed, not sole causation."
            ),
        },
    }


def load_owned_boss_wall_analysis(db, user_id, run_token):
    """Load one supported owned run into the reusable boss-wall contract."""
    run = _load_run(db, user_id, run_token)
    if not run:
        return None
    from .soulslike_play_sessions import load_owned_play_sessions
    play_sessions = load_owned_play_sessions(db, user_id, run_token)
    return _boss_wall_analysis(run, play_sessions)


def _delta(metric_id, label, left, right, *, lower_is_better=False, unit="count"):
    if left is None or right is None:
        return {
            "metric": metric_id,
            "label": label,
            "available": False,
            "reason": "not_recorded_on_both_runs",
        }
    change = right - left
    percent = None if left == 0 else round(change * 100 / abs(left), 1)
    if change == 0:
        direction = "same"
    elif lower_is_better is None:
        direction = "changed"
    elif (change < 0) == lower_is_better:
        direction = "better"
    else:
        direction = "worse"
    return {
        "metric": metric_id,
        "label": label,
        "available": True,
        "left": left,
        "right": right,
        "change": _number(change),
        "percent_change": percent,
        "direction": direction,
        "lower_is_better": lower_is_better,
        "unit": unit,
    }


def _matched_bosses(left, right):
    left_bosses = {boss["identity"]: boss for boss in left["bosses"]}
    right_bosses = {boss["identity"]: boss for boss in right["bosses"]}
    results = []
    for identity in sorted(left_bosses.keys() & right_bosses.keys()):
        before = left_bosses[identity]
        after = right_bosses[identity]
        if not (
            before["defeated"] or after["defeated"]
            or before["recorded_deaths"] or after["recorded_deaths"]
        ):
            continue
        results.append({
            "identity": identity,
            "name": after["name"] or before["name"],
            "left": before,
            "right": after,
            "recorded_deaths_change": (
                after["recorded_deaths"] - before["recorded_deaths"]
            ),
            "observed_attempts_change": (
                after["observed_attempts"] - before["observed_attempts"]
            ),
        })
    return results


def _build_changes(left, right):
    before, after = left.get("build"), right.get("build")
    if not before or not after:
        return {
            "available": False,
            "reason": "historical_snapshot_unavailable",
            "changes": [],
        }
    changes = []
    for field, label in (
        ("name", "Build name"), ("level", "Level"),
        ("class_name", "Class"), ("rh1_name", "Right hand 1"),
        ("lh1_name", "Left hand 1"), ("archetype", "Stat focus"),
    ):
        if before.get(field) != after.get(field):
            changes.append({
                "field": field,
                "label": label,
                "left": before.get(field),
                "right": after.get(field),
            })
    return {"available": True, "reason": None, "changes": changes}


def _insights(left, right, deltas, boss_matches, build_comparison):
    by_metric = {item["metric"]: item for item in deltas}
    insights = []
    deaths = by_metric["deaths"]
    if deaths["available"]:
        change = int(abs(deaths["change"]))
        if deaths["direction"] == "better":
            insights.append({
                "tone": "positive", "title": "You stayed alive longer",
                "body": (
                    f"The newer run currently has {change} fewer deaths."
                    if right.get("is_active") else
                    f"The newer run finished with {change} fewer deaths."
                ),
            })
        elif deaths["direction"] == "worse":
            insights.append({
                "tone": "warning", "title": "This run fought back",
                "body": (
                    f"The newer run currently has {change} more deaths."
                    if right.get("is_active") else
                    f"The newer run recorded {change} more deaths."
                ),
            })
        else:
            insights.append({
                "tone": "neutral", "title": "Deaths held steady",
                "body": (
                    "The current checkpoint and completed run have the same deaths."
                    if right.get("is_active") else
                    "Both runs finished with the same number of deaths."
                ),
            })

    boss_delta = by_metric["bosses_defeated"]
    if boss_delta["available"] and boss_delta["change"]:
        more_or_fewer = "more" if boss_delta["change"] > 0 else "fewer"
        insights.append({
            "tone": "positive" if boss_delta["change"] > 0 else "neutral",
            "title": "Boss progress changed",
            "body": (
                f"The newer run defeated {abs(int(boss_delta['change']))} "
                f"{more_or_fewer} tracked bosses."
            ),
        })

    improvements = [
        boss for boss in boss_matches
        if boss["left"]["defeated"] and boss["right"]["defeated"]
        and boss["recorded_deaths_change"] < 0
    ]
    if improvements:
        best = min(improvements, key=lambda boss: boss["recorded_deaths_change"])
        insights.append({
            "tone": "positive", "title": f"Biggest boss improvement: {best['name']}",
            "body": (
                f"You recorded {abs(best['recorded_deaths_change'])} fewer deaths "
                "before that clear."
            ),
        })

    if build_comparison["available"]:
        archetype = next((
            change for change in build_comparison["changes"]
            if change["field"] == "archetype"
        ), None)
        if archetype:
            insights.append({
                "tone": "neutral", "title": "Your build focus shifted",
                "body": f"{archetype['left']} became {archetype['right']}.",
            })
    return insights[:4]


def compare_owned_runs(db, user_id, left_token, right_token):
    """Return a deterministic owner-only comparison or a typed error."""
    left = _load_run(db, user_id, left_token)
    right = _load_run(db, user_id, right_token)
    if not left or not right:
        return None, "run_not_found"
    if left["token"] == right["token"]:
        return None, "same_run"
    if left.get("is_active") and right.get("is_active"):
        return None, "both_runs_active"
    if (
        left["game"] != right["game"]
        or left["game_mode"] != right["game_mode"]
    ):
        return None, "game_mode_mismatch"
    if left["started_at"] > right["started_at"]:
        left, right = right, left

    left_metrics, right_metrics = left["metrics"], right["metrics"]
    deltas = [
        _delta("deaths", "Deaths", left_metrics["deaths"], right_metrics["deaths"], lower_is_better=True),
        _delta("tracked_play_seconds", "Tracked play time", left_metrics["tracked_play_seconds"], right_metrics["tracked_play_seconds"], lower_is_better=None, unit="seconds"),
        _delta("elapsed_journey_seconds", "Journey duration", left_metrics["elapsed_journey_seconds"], right_metrics["elapsed_journey_seconds"], lower_is_better=None, unit="seconds"),
        _delta("longest_life_seconds", "Longest life", left_metrics["longest_life_seconds"], right_metrics["longest_life_seconds"], unit="seconds"),
        _delta("bosses_defeated", "Bosses defeated", left_metrics["bosses_defeated"], right_metrics["bosses_defeated"]),
        _delta("average_observed_attempts_per_clear", "Observed attempts per clear", left_metrics["average_observed_attempts_per_clear"], right_metrics["average_observed_attempts_per_clear"], lower_is_better=True),
        _delta("average_observed_attempts_per_major_clear", "Observed attempts per major clear", left_metrics["average_observed_attempts_per_major_clear"], right_metrics["average_observed_attempts_per_major_clear"], lower_is_better=True),
        _delta("recorded_deaths_per_clear", "Deaths per boss clear", left_metrics["recorded_deaths_per_clear"], right_metrics["recorded_deaths_per_clear"], lower_is_better=True),
        _delta("bosses_per_tracked_hour", "Boss clears per tracked hour", left_metrics["bosses_per_tracked_hour"], right_metrics["bosses_per_tracked_hour"]),
        _delta("items_found", "Items found", left_metrics["items_found"], right_metrics["items_found"]),
    ]
    boss_matches = _matched_bosses(left, right)
    build_comparison = _build_changes(left, right)
    return {
        "schema_version": SCHEMA_VERSION,
        "comparison_type": (
            "active_to_completed" if left.get("is_active")
            else "completed_to_active" if right.get("is_active")
            else "completed_to_completed"
        ),
        "is_live_comparison": bool(
            left.get("is_active") or right.get("is_active")
        ),
        "comparison_order": {"left": "earlier", "right": "newer"},
        "left": left,
        "right": right,
        "deltas": deltas,
        "boss_matches": boss_matches,
        "build_comparison": build_comparison,
        "insights": _insights(
            left, right, deltas, boss_matches, build_comparison
        ),
        "definitions": {
            "observed_attempts": (
                "Boss-attributed deaths plus one successful clear. QuestLog "
                "does not claim to see attempts that ended without a recorded death."
            ),
            "tracked_play_time": (
                "Time recorded by the connected QuestLog tracker or by the "
                "member's manual session controls."
            ),
            "elapsed_journey_time": (
                "Wall-clock time from run start to its end, or to the live "
                "checkpoint when the newer run is still active."
            ),
            "build_snapshot": (
                "Current build data is never substituted for missing history. "
                "Run comparison uses immutable run evidence, while in-run build "
                "revision performance is analyzed separately."
            ),
            "live_checkpoint": (
                "An active run is a live checkpoint. Its deaths, clears, and "
                "tracked time can continue to increase until the run ends."
            ),
        },
    }, None


def comparable_owned_runs(db, user_id, anchor_token):
    anchor = db.execute(text("""
        SELECT session_token, game, game_mode, build_name, started_at, ended_at
        FROM sl_collection_sessions
        WHERE session_token=:token AND user_id=:user_id
          AND game IN ('elden_ring', 'nrftw', 'mortal_shell_2', 'crimson_desert')
          AND COALESCE(is_archived, 0) != 2
        LIMIT 1
    """), {"token": anchor_token, "user_id": user_id}).mappings().first()
    if not anchor:
        return None, []
    if anchor.get("game") == "nrftw":
        mode_filter = "game_mode='early_access'"
    elif anchor.get("game") == MORTAL_SHELL_2_GAME_KEY:
        mode_filter = "game_mode='retail'"
    elif anchor.get("game") == "crimson_desert":
        mode_filter = "game_mode='retail'"
    else:
        mode = "err" if anchor.get("game_mode") == "err" else "vanilla"
        mode_filter = (
            "game_mode='err'" if mode == "err"
            else "COALESCE(game_mode, 'vanilla')!='err'"
        )
    status_filter = "AND ended_at IS NOT NULL" if anchor.get("ended_at") is None else ""
    rows = db.execute(text(f"""
        SELECT session_token, build_name, started_at, ended_at,
               COALESCE(death_count, 0) AS deaths
        FROM sl_collection_sessions
        WHERE user_id=:user_id AND COALESCE(is_archived, 0) != 2
          AND session_token!=:token AND game=:game AND {mode_filter}
          {status_filter}
        ORDER BY (ended_at IS NULL) DESC, started_at DESC
        LIMIT 50
    """), {
        "user_id": user_id,
        "token": anchor_token,
        "game": anchor.get("game") or "elden_ring",
    }).mappings().all()
    candidates = []
    for row in rows:
        item = dict(row)
        item["is_active"] = item.get("ended_at") is None
        item["status"] = "active" if item["is_active"] else "completed"
        candidates.append(item)
    anchor = dict(anchor)
    anchor["is_active"] = anchor.get("ended_at") is None
    return anchor, candidates


def _trend(values, *, lower_is_better=False):
    """Return a small least-squares trend without implying causation."""
    indexed = [
        (index, float(value))
        for index, value in enumerate(values)
        if value is not None
    ]
    clean = [value for _, value in indexed]
    if len(indexed) < 2:
        return {"available": False, "samples": len(indexed)}
    x_mean = mean(index for index, _ in indexed)
    y_mean = mean(clean)
    denominator = sum((index - x_mean) ** 2 for index, _ in indexed)
    slope = (
        sum(
            (index - x_mean) * (value - y_mean)
            for index, value in indexed
        ) / denominator
        if denominator else 0.0
    )
    if abs(slope) < 0.05:
        direction = "steady"
    elif lower_is_better is None:
        direction = "rising" if slope > 0 else "falling"
    elif (slope < 0) == lower_is_better:
        direction = "improving"
    else:
        direction = "rising"
    return {
        "available": True,
        "samples": len(clean),
        "first": _number(clean[0]),
        "latest": _number(clean[-1]),
        "change": _number(clean[-1] - clean[0]),
        "average": _number(mean(clean)),
        "slope_per_run": _number(slope, 2),
        "direction": direction,
        "standard_deviation": _number(pstdev(clean)),
        "minimum": _number(min(clean)),
        "maximum": _number(max(clean)),
    }


def _repeat_boss_trends(runs):
    encounters = {}
    for run_index, run in enumerate(runs):
        for boss in run["bosses"]:
            if not boss["defeated"] and not boss["recorded_deaths"]:
                continue
            record = encounters.setdefault(boss["identity"], {
                "identity": boss["identity"],
                "name": boss["name"],
                "runs": [],
            })
            record["runs"].append({
                "run_index": run_index,
                "token": run["token"],
                "started_at": run["started_at"],
                "defeated": boss["defeated"],
                "recorded_deaths": boss["recorded_deaths"],
                "observed_attempts": boss["observed_attempts"],
                "time_to_defeat_seconds": boss["time_to_defeat_seconds"],
            })

    repeated = []
    for record in encounters.values():
        if len(record["runs"]) < 2:
            continue
        clears = [item for item in record["runs"] if item["defeated"]]
        clear_deaths = [item["recorded_deaths"] for item in clears]
        clear_times = [
            item["time_to_defeat_seconds"] for item in clears
            if item["time_to_defeat_seconds"] is not None
        ]
        first, latest = record["runs"][0], record["runs"][-1]
        comparable_clears = first["defeated"] and latest["defeated"]
        change = (
            latest["recorded_deaths"] - first["recorded_deaths"]
            if comparable_clears else None
        )
        time_change = (
            latest["time_to_defeat_seconds"] - first["time_to_defeat_seconds"]
            if comparable_clears
            and latest["time_to_defeat_seconds"] is not None
            and first["time_to_defeat_seconds"] is not None
            else None
        )
        repeated.append({
            **record,
            "appearances": len(record["runs"]),
            "clears": len(clears),
            "clear_rate_percent": round(len(clears) * 100 / len(record["runs"]), 1),
            "average_deaths_per_clear": (
                round(mean(clear_deaths), 1) if clear_deaths else None
            ),
            "best_clear_deaths": min(clear_deaths) if clear_deaths else None,
            "first_clear_deaths": first["recorded_deaths"] if first["defeated"] else None,
            "latest_clear_deaths": latest["recorded_deaths"] if latest["defeated"] else None,
            "recorded_deaths_change": change,
            "average_time_to_defeat_seconds": (
                round(mean(clear_times)) if clear_times else None
            ),
            "best_time_to_defeat_seconds": min(clear_times) if clear_times else None,
            "time_to_defeat_change_seconds": time_change,
            "comparison_available": comparable_clears,
            "direction": (
                "improving" if change is not None and change < 0
                else "harder" if change is not None and change > 0
                else "steady" if change == 0 else "insufficient"
            ),
        })
    repeated.sort(key=lambda item: (
        item["comparison_available"],
        abs(item["recorded_deaths_change"] or 0),
        item["appearances"],
    ), reverse=True)
    return repeated


def _build_cohorts(runs):
    groups = {}
    for run in runs:
        build = run.get("build")
        if not build or not build.get("archetype"):
            continue
        cohort = groups.setdefault(build["archetype"], {
            "archetype": build["archetype"],
            "runs": [],
        })
        cohort["runs"].append(run)
    cohorts = []
    for cohort in groups.values():
        cohort_runs = cohort.pop("runs")
        deaths = [run["metrics"]["deaths"] for run in cohort_runs]
        bosses = [run["metrics"]["bosses_defeated"] for run in cohort_runs]
        attempts = [
            run["metrics"]["average_observed_attempts_per_clear"]
            for run in cohort_runs
            if run["metrics"]["average_observed_attempts_per_clear"] is not None
        ]
        tracked = [
            run["metrics"]["tracked_play_seconds"]
            for run in cohort_runs
            if run["metrics"]["tracked_play_seconds"] is not None
        ]
        pace = [
            run["metrics"]["bosses_per_tracked_hour"]
            for run in cohort_runs
            if run["metrics"]["bosses_per_tracked_hour"] is not None
        ]
        cohorts.append({
            **cohort,
            "run_count": len(cohort_runs),
            "comparison_ready": len(cohort_runs) >= 2,
            "average_deaths": round(mean(deaths), 1),
            "average_bosses_defeated": round(mean(bosses), 1),
            "average_observed_attempts_per_clear": (
                round(mean(attempts), 1) if attempts else None
            ),
            "average_tracked_play_seconds": (
                round(mean(tracked)) if tracked else None
            ),
            "average_bosses_per_tracked_hour": (
                round(mean(pace), 2) if pace else None
            ),
        })
    cohorts.sort(key=lambda item: (item["run_count"], item["archetype"]), reverse=True)
    return cohorts


def _build_version_key(build):
    if not build or not build.get("build_id"):
        return None
    version = build.get("snapshot_version")
    fingerprint = build.get("snapshot_fingerprint")
    if version is not None:
        return f"version:{version}"
    return f"snapshot:{fingerprint}" if fingerprint else None


def _version_signal(death_trend, efficiency_trend, pace_trend):
    favorable = sum((
        death_trend.get("direction") == "improving",
        efficiency_trend.get("direction") == "improving",
        pace_trend.get("direction") == "improving",
    ))
    unfavorable = sum((
        death_trend.get("direction") == "rising",
        efficiency_trend.get("direction") == "rising",
        pace_trend.get("direction") == "rising",
    ))
    if favorable > unfavorable:
        return "improving"
    if unfavorable > favorable:
        return "worsening"
    return "mixed"


def _snapshot_changes(before, after):
    changes = []
    for field, label in (
        ("level", "Level"),
        ("class_name", "Class"),
        ("rh1_name", "Right hand"),
        ("lh1_name", "Left hand"),
        ("archetype", "Stat focus"),
    ):
        if before.get(field) != after.get(field):
            changes.append({
                "field": field,
                "label": label,
                "before": before.get(field),
                "after": after.get(field),
            })
    before_stats, after_stats = before.get("stats") or {}, after.get("stats") or {}
    for stat in ANALYSIS_STATS:
        old, new = before_stats.get(stat), after_stats.get(stat)
        if old is not None and new is not None and old != new:
            changes.append({
                "field": stat,
                "label": stat.title(),
                "before": old,
                "after": new,
            })
    return changes


def _build_version_label(build):
    name = str(build.get("name") or "").strip()
    weapon = str(build.get("rh1_name") or "").strip()
    identity = " · ".join(
        value for value in (name, weapon if weapon != 'Empty' else '') if value
    )
    if build.get("snapshot_version") is not None:
        return (
            f"{identity}  -  Version {build['snapshot_version']}"
            if identity else f"Version {build['snapshot_version']}"
        )
    return f"{identity}  -  starting setup" if identity else "Starting setup"


def _build_version_short_label(build):
    version = build.get("snapshot_version")
    return f"Version {version}" if version is not None else "Starting setup"


def _revision_evidence_ready(metrics):
    """Require enough exposure before normalized rates become a verdict."""
    metrics = metrics or {}
    tracked = _integer(metrics.get("tracked_play_seconds"))
    return tracked >= REVISION_COMPARISON_MIN_SECONDS


def _revision_story(direction, before, after, metric_changes, changes):
    """Turn normalized revision metrics into a short player-facing result."""
    before_label = _build_version_short_label(before)
    after_label = _build_version_short_label(after)
    if direction == "better":
        title = f"You did better with {after_label}"
    elif direction == "worse":
        title = f"You did worse with {after_label}"
    elif direction == "mixed":
        title = f"{after_label} helped in some areas and hurt in others"
    else:
        return None

    by_metric = {item["metric"]: item for item in metric_changes}
    points = []
    death_rate = by_metric.get("deaths_per_tracked_hour")
    if death_rate:
        before_value = float(death_rate["before"])
        after_value = float(death_rate["after"])
        percent = (
            round(abs(after_value - before_value) * 100 / before_value)
            if before_value else None
        )
        qualifier = ""
        if percent is not None and after_value != before_value:
            qualifier = f" ({percent}% {'more' if after_value > before_value else 'less'})"
        points.append({
            "label": "Death rate",
            "value": f"{before_value:g} → {after_value:g} per hour{qualifier}",
            "direction": death_rate["direction"],
        })
    boss_pace = by_metric.get("bosses_per_tracked_hour")
    if boss_pace:
        before_value = float(boss_pace["before"])
        after_value = float(boss_pace["after"])
        percent = (
            round(abs(after_value - before_value) * 100 / before_value)
            if before_value else None
        )
        qualifier = ""
        if percent is not None and after_value != before_value:
            qualifier = f" ({percent}% {'faster' if after_value > before_value else 'slower'})"
        points.append({
            "label": "Boss-clear pace",
            "value": f"{before_value:g} → {after_value:g} per hour{qualifier}",
            "direction": boss_pace["direction"],
        })

    changed_labels = [item["label"] for item in changes]
    change_preview = ", ".join(changed_labels[:4])
    if len(changed_labels) > 4:
        change_preview += f", and {len(changed_labels) - 4} more"
    caveat = (
        f"This was a broad build change ({change_preview}), so the result cannot "
        "be credited to one weapon or stat alone."
        if len(changed_labels) > 1 else
        "This comparison reflects recorded play, but route and boss difficulty still matter."
    )
    return {
        "title": title,
        "summary": (
            f"Compared with {before_label}, the recorded results under "
            f"{after_label} were {direction}."
        ),
        "points": points,
        "caveat": caveat,
    }


def _revision_boss_outcomes(before_segment, after_segment):
    """Show boss evidence on both sides of an in-run revision boundary."""
    before = {
        boss["identity"]: boss for boss in before_segment.get("bosses") or []
    }
    after = {
        boss["identity"]: boss for boss in after_segment.get("bosses") or []
    }
    outcomes = []
    for identity in sorted(before.keys() | after.keys()):
        old = before.get(identity) or {}
        new = after.get(identity) or {}
        old_deaths = _integer(old.get("recorded_deaths"))
        new_deaths = _integer(new.get("recorded_deaths"))
        cleared_after = bool(new.get("cleared"))
        # A boss only fought before the respec does not compare the two builds.
        # Keep encounters with evidence after the boundary, including a clear.
        if not new_deaths and not cleared_after:
            continue
        if old_deaths and cleared_after:
            signal = "cleared_after_respec"
            label = "Cleared after the respec"
        elif old_deaths and new_deaths < old_deaths:
            signal = "fewer_deaths"
            label = "Fewer recorded deaths after the respec"
        elif new_deaths > old_deaths:
            signal = "more_deaths"
            label = "More recorded deaths after the respec"
        else:
            signal = "recorded"
            label = "Recorded around this respec"
        outcomes.append({
            "identity": identity,
            "name": new.get("name") or old.get("name") or "Unknown boss",
            "before_deaths": old_deaths,
            "after_deaths": new_deaths,
            "cleared_before": bool(old.get("cleared")),
            "cleared_after": cleared_after,
            "after_time_to_clear_seconds": new.get(
                "time_from_segment_start_to_clear_seconds"
            ),
            "signal": signal,
            "signal_label": label,
        })
    outcomes.sort(key=lambda item: (
        item["signal"] != "cleared_after_respec",
        item["signal"] != "fewer_deaths",
        -item["before_deaths"],
        item["name"].lower(),
    ))
    return outcomes


def _build_version_performance(runs):
    """Compare immutable build revisions inside runs, never whole runs."""
    grouped = {}
    eligible_segments = []
    for run in runs:
        for segment in run.get("build_segments") or []:
            build = segment.get("build") or {}
            version_key = _build_version_key(build)
            if not version_key:
                continue
            identity = (build["build_id"], version_key)
            grouped.setdefault(identity, []).append(segment)
            eligible_segments.append(segment)

    versions = []
    for (build_id, version_key), segments in grouped.items():
        build = segments[0]["build"]
        deaths_per_hour = [
            segment["metrics"].get("deaths_per_tracked_hour")
            for segment in segments
        ]
        efficiency = [
            segment["metrics"].get("recorded_deaths_per_clear")
            for segment in segments
        ]
        pace = [
            segment["metrics"].get("bosses_per_tracked_hour")
            for segment in segments
        ]
        death_trend = _trend(deaths_per_hour, lower_is_better=True)
        efficiency_trend = _trend(efficiency, lower_is_better=True)
        pace_trend = _trend(pace)
        comparison_ready = len(segments) >= 2
        has_recorded_activity = any(
            segment.get("has_recorded_activity")
            or segment.get("metrics", {}).get("tracked_play_seconds")
            or segment.get("metrics", {}).get("deaths")
            or segment.get("metrics", {}).get("bosses_defeated")
            for segment in segments
        )
        tracked_play_seconds = sum(
            segment["metrics"].get("tracked_play_seconds") or 0
            for segment in segments
        )
        bosses_defeated = sum(
            segment["metrics"].get("bosses_defeated") or 0
            for segment in segments
        )
        evidence_ready = tracked_play_seconds >= REVISION_COMPARISON_MIN_SECONDS
        versions.append({
            "build_id": build_id,
            "build_name": build.get("name") or segments[0]["run_name"],
            "version_key": version_key,
            "version": build.get("snapshot_version"),
            "version_label": _build_version_label(build),
            "short_label": _build_version_short_label(build),
            "snapshot_fingerprint": build.get("snapshot_fingerprint"),
            "segment_count": len(segments),
            "run_count": len({segment["run_token"] for segment in segments}),
            "comparison_ready": comparison_ready,
            "first_started_at": min(segment["starts_at"] for segment in segments),
            "latest_started_at": max(segment["starts_at"] for segment in segments),
            "has_recorded_activity": has_recorded_activity,
            "evidence_ready": evidence_ready,
            "evidence_state": (
                "ready" if evidence_ready else
                "early" if has_recorded_activity else "saved_only"
            ),
            "evidence_label": (
                "Enough evidence" if evidence_ready else
                "Early play data" if has_recorded_activity else "Saved only"
            ),
            "last_used_at": max(
                (
                    segment.get("last_activity_at")
                    or segment.get("ends_at")
                    or segment.get("starts_at")
                    or 0
                    for segment in segments
                    if (
                        segment.get("has_recorded_activity")
                        or segment.get("metrics", {}).get("tracked_play_seconds")
                        or segment.get("metrics", {}).get("deaths")
                        or segment.get("metrics", {}).get("bosses_defeated")
                    )
                ),
                default=0,
            ) or None,
            "average_deaths": round(mean(
                segment["metrics"]["deaths"] for segment in segments
            ), 1),
            "total_deaths": sum(
                segment["metrics"]["deaths"] for segment in segments
            ),
            "tracked_play_seconds": tracked_play_seconds,
            "bosses_defeated": bosses_defeated,
            "average_deaths_per_tracked_hour": (
                round(mean(value for value in deaths_per_hour if value is not None), 2)
                if any(value is not None for value in deaths_per_hour) else None
            ),
            "average_deaths_per_clear": (
                round(mean(value for value in efficiency if value is not None), 2)
                if any(value is not None for value in efficiency) else None
            ),
            "average_bosses_per_tracked_hour": (
                round(mean(value for value in pace if value is not None), 2)
                if any(value is not None for value in pace) else None
            ),
            "death_trend": death_trend,
            "efficiency_trend": efficiency_trend,
            "pace_trend": pace_trend,
            "signal": (
                _version_signal(death_trend, efficiency_trend, pace_trend)
                if comparison_ready else "insufficient"
            ),
            "level": build.get("level"),
            "class_name": build.get("class_name"),
            "rh1_name": build.get("rh1_name"),
            "lh1_name": build.get("lh1_name"),
            "archetype": build.get("archetype"),
            "detail": build.get("detail") or {},
        })
    versions.sort(key=lambda item: item["first_started_at"])

    transitions = []
    for run in runs:
        segments = sorted(
            run.get("build_segments") or [],
            key=lambda segment: (segment.get("starts_at") or 0,
                                 segment.get("segment_id") or 0),
        )
        for before_segment, after_segment in zip(segments, segments[1:]):
            before = before_segment.get("build") or {}
            after = after_segment.get("build") or {}
            before_key = _build_version_key(before)
            after_key = _build_version_key(after)
            if (
                not before_key or not after_key
                or before.get("build_id") != after.get("build_id")
                or before_key == after_key
            ):
                continue
            before_metrics = before_segment["metrics"]
            after_metrics = after_segment["metrics"]
            before_evidence_ready = _revision_evidence_ready(before_metrics)
            after_evidence_ready = _revision_evidence_ready(after_metrics)
            comparison_evidence_ready = (
                before_evidence_ready and after_evidence_ready
            )
            metric_changes = []
            votes = []
            for metric, label, lower_is_better in (
                ("deaths_per_tracked_hour", "Deaths per tracked hour", True),
                ("recorded_deaths_per_clear", "Deaths per boss clear", True),
                ("average_observed_attempts_per_clear", "Observed attempts per clear", True),
                ("bosses_per_tracked_hour", "Boss clears per tracked hour", False),
            ):
                if not comparison_evidence_ready:
                    continue
                before_value = before_metrics.get(metric)
                after_value = after_metrics.get(metric)
                if before_value is None or after_value is None:
                    continue
                change = round(after_value - before_value, 2)
                favorable = change < 0 if lower_is_better else change > 0
                direction = "same" if change == 0 else "better" if favorable else "worse"
                if direction != "same":
                    votes.append(direction)
                metric_changes.append({
                    "metric": metric,
                    "label": label,
                    "before": before_value,
                    "after": after_value,
                    "change": change,
                    "direction": direction,
                })
            better = votes.count("better")
            worse = votes.count("worse")
            direction = (
                "better" if better > worse else
                "worse" if worse > better else
                "mixed" if votes else "insufficient"
            )
            snapshot_changes = _snapshot_changes(before, after)
            transitions.append({
                "build_id": before["build_id"],
                "build_name": after.get("name") or run["build_name"],
                "run_token": run["token"],
                "run_name": run["build_name"],
                "run_is_active": run.get("is_active", False),
                "has_rollout_baseline": (
                    before_segment.get("evidence_quality") == "rollout_baseline"
                    or after_segment.get("evidence_quality") == "rollout_baseline"
                ),
                "from_version_key": before_key,
                "to_version_key": after_key,
                "from_version_label": _build_version_label(before),
                "to_version_label": _build_version_label(after),
                "from_short_label": _build_version_short_label(before),
                "to_short_label": _build_version_short_label(after),
                "before_segment_id": before_segment.get("segment_id"),
                "after_segment_id": after_segment.get("segment_id"),
                "death_change": (
                    after_metrics["deaths"] - before_metrics["deaths"]
                ),
                "direction": direction,
                "comparison_evidence_ready": comparison_evidence_ready,
                "before_evidence_ready": before_evidence_ready,
                "after_evidence_ready": after_evidence_ready,
                "metric_changes": metric_changes,
                "changes": snapshot_changes,
                "story": _revision_story(
                    direction, before, after, metric_changes, snapshot_changes,
                ),
                "before_detail": before.get("detail") or {},
                "after_detail": after.get("detail") or {},
                "boss_outcomes": _revision_boss_outcomes(
                    before_segment, after_segment,
                ),
                "evidence": {
                    "before_tracked_play_seconds": before_metrics.get(
                        "tracked_play_seconds"
                    ),
                    "after_tracked_play_seconds": after_metrics.get(
                        "tracked_play_seconds"
                    ),
                    "before_deaths": before_metrics.get("deaths"),
                    "after_deaths": after_metrics.get("deaths"),
                    "before_bosses_defeated": before_metrics.get(
                        "bosses_defeated"
                    ),
                    "after_bosses_defeated": after_metrics.get(
                        "bosses_defeated"
                    ),
                },
                "summary": (
                    "The two sides have enough play data for an early comparison. "
                    "Route and boss difficulty still matter; this does not prove "
                    "the build caused it."
                    if comparison_evidence_ready and metric_changes else
                    "Both sides recorded play, but they do not yet share a "
                    "normalized performance signal QuestLog can compare."
                    if comparison_evidence_ready else
                    "The change is saved, but one or both sides need at least 30 "
                    "minutes of tracked play before QuestLog judges it."
                ),
            })

    comparable = [version for version in versions if version["comparison_ready"]]
    better = [item for item in transitions if item["direction"] == "better"]
    worse = [item for item in transitions if item["direction"] == "worse"]
    mixed = [item for item in transitions if item["direction"] == "mixed"]
    tested_transitions = [
        item for item in transitions if item["direction"] != "insufficient"
    ]
    played_versions = [
        version for version in versions if version["has_recorded_activity"]
    ]
    unplayed_versions = [
        version for version in versions if not version["has_recorded_activity"]
    ]
    unresolved_transitions = [
        item for item in transitions if item["direction"] == "insufficient"
    ]
    if better and not worse:
        conclusion = {
            "status": "improving",
            "title": (
                better[0]["story"]["title"]
                if len(tested_transitions) == 1 else
                f"{len(better)} of {len(tested_transitions)} tested changes trended better"
            ),
            "body": (
                f"Compared with {better[0]['from_short_label']}, the recorded "
                f"results under {better[0]['to_short_label']} improved. "
                f"{len(unresolved_transitions)} other saved change"
                f"{'s' if len(unresolved_transitions) != 1 else ''} still "
                "need comparable evidence."
            ),
        }
    elif worse and not better:
        conclusion = {
            "status": "worsening",
            "title": (
                worse[0]["story"]["title"]
                if len(tested_transitions) == 1 else
                f"{len(worse)} of {len(tested_transitions)} tested changes trended worse"
            ),
            "body": (
                f"Compared with {worse[0]['from_short_label']}, the recorded "
                f"results under {worse[0]['to_short_label']} declined. "
                f"{len(unresolved_transitions)} other saved change"
                f"{'s' if len(unresolved_transitions) != 1 else ''} still "
                "need comparable evidence."
            ),
        }
    elif better or worse or mixed:
        conclusion = {
            "status": "mixed",
            "title": "The build swap changed the shape of the run",
            "body": "The in-run revision comparisons are mixed. More tracked time and comparable bosses will make the answer clearer.",
        }
    elif unresolved_transitions:
        conclusion = {
            "status": "insufficient",
            "title": "The latest revision is too early to judge",
            "body": (
                "QuestLog recorded the change, but it does not yet have enough "
                "comparable evidence on both sides. Brief tests are not judged "
                "against a much longer history."
            ),
        }
    else:
        conclusion = {
            "status": "insufficient",
            "title": "Make a build change during a tracked run",
            "body": "QuestLog will keep the run open, mark the revision boundary, and compare the performance recorded on each side.",
        }

    return {
        "available": bool(versions),
        "snapshot_run_count": len({segment["run_token"] for segment in eligible_segments}),
        "segment_count": len(eligible_segments),
        "version_count": len(versions),
        "comparable_version_count": len(comparable),
        "versions": versions,
        "played_versions": played_versions,
        "unplayed_versions": unplayed_versions,
        "played_version_count": len(played_versions),
        "unplayed_version_count": len(unplayed_versions),
        "transitions": transitions,
        "tested_transitions": tested_transitions,
        "pending_transitions": unresolved_transitions,
        "tested_transition_count": len(tested_transitions),
        "pending_transition_count": len(unresolved_transitions),
        "conclusion": conclusion,
    }


def _pearson(pairs):
    if len(pairs) < 3:
        return None
    xs = [float(pair[0]) for pair in pairs]
    ys = [float(pair[1]) for pair in pairs]
    x_mean, y_mean = mean(xs), mean(ys)
    numerator = sum((x - x_mean) * (y - y_mean) for x, y in zip(xs, ys))
    x_spread = sum((x - x_mean) ** 2 for x in xs)
    y_spread = sum((y - y_mean) ** 2 for y in ys)
    denominator = (x_spread * y_spread) ** 0.5
    return None if denominator == 0 else round(numerator / denominator, 3)


def _stat_correlations(runs):
    outcomes = (
        ("deaths", "Deaths", True),
        ("bosses_per_tracked_hour", "Boss clears per tracked hour", False),
        ("recorded_deaths_per_clear", "Deaths per boss clear", True),
    )
    results = []
    for stat in ANALYSIS_STATS:
        for outcome, outcome_label, lower_is_better in outcomes:
            pairs = []
            for run in runs:
                build = run.get("build") or {}
                stat_value = (build.get("stats") or {}).get(stat)
                outcome_value = run["metrics"].get(outcome)
                if stat_value is not None and outcome_value is not None:
                    pairs.append((stat_value, outcome_value))
            coefficient = _pearson(pairs)
            if coefficient is None:
                continue
            magnitude = abs(coefficient)
            strength = (
                "strong" if magnitude >= 0.7
                else "moderate" if magnitude >= 0.4 else "weak"
            )
            favorable = (
                coefficient < 0 if lower_is_better else coefficient > 0
            )
            results.append({
                "stat": stat,
                "stat_label": stat.title(),
                "outcome": outcome,
                "outcome_label": outcome_label,
                "coefficient": coefficient,
                "strength": strength,
                "sample_size": len(pairs),
                "association": "favorable" if favorable else "unfavorable",
                "summary": (
                    f"Higher {stat.title()} was associated with "
                    f"{'better' if favorable else 'worse'} {outcome_label.lower()} "
                    f"in this {len(pairs)}-run sample."
                ),
            })
    results.sort(key=lambda item: (abs(item["coefficient"]), item["sample_size"]), reverse=True)
    return results


def _trend_insights(result):
    runs = result["runs"]
    trends = result["trends"]
    insights = []
    version_conclusion = result["build_version_performance"]["conclusion"]
    if version_conclusion["status"] in {"improving", "worsening", "mixed", "confounded"}:
        insights.append({
            "title": version_conclusion["title"],
            "body": version_conclusion["body"],
            "tone": (
                "positive" if version_conclusion["status"] == "improving"
                else "warning" if version_conclusion["status"] == "worsening"
                else "neutral"
            ),
        })
    deaths = trends["deaths"]
    if deaths.get("available"):
        change = int(abs(deaths["change"]))
        if deaths["change"] < 0:
            body = f"Your latest run recorded {change} fewer deaths than the first run in this window."
            tone = "positive"
        elif deaths["change"] > 0:
            body = f"Your latest run recorded {change} more deaths than the first run in this window."
            tone = "warning"
        else:
            body = "The first and latest run in this window recorded the same deaths."
            tone = "neutral"
        insights.append({"title": "Death trend", "body": body, "tone": tone})

    improving_bosses = [
        boss for boss in result["repeat_bosses"]
        if boss["direction"] == "improving"
    ]
    if improving_bosses:
        best = min(improving_bosses, key=lambda boss: boss["recorded_deaths_change"])
        insights.append({
            "title": f"Most improved rematch: {best['name']}",
            "body": (
                f"The latest comparable clear took {abs(best['recorded_deaths_change'])} "
                "fewer recorded deaths than the first."
            ),
            "tone": "positive",
        })

    coverage = result["coverage"]
    if coverage["build_snapshot_runs"] < coverage["run_count"]:
        insights.append({
            "title": "Build analysis is still growing",
            "body": (
                f"{coverage['build_snapshot_runs']} of {coverage['run_count']} runs "
                "have a proven run-start build snapshot."
            ),
            "tone": "neutral",
        })
    if len(runs) == 1:
        insights.append({
            "title": "This is your starting point",
            "body": "Finish another run and QuestLog can make the first comparison.",
            "tone": "neutral",
        })
    elif len(runs) == 2:
        insights.append({
            "title": "One more run makes this stronger",
            "body": "Two runs can be compared. Three or more begin to show a real direction.",
            "tone": "neutral",
        })
    return insights[:4]


def owned_run_trends(
    db, user_id, *, game="elden_ring", game_mode="vanilla", window=10,
    include_revision_detail=False,
):
    """Compute owner-only metrics over ended runs and a live checkpoint."""
    game = (
        "nrftw" if game == "nrftw"
        else "crimson_desert" if game == "crimson_desert"
        else MORTAL_SHELL_2_GAME_KEY
        if game == MORTAL_SHELL_2_GAME_KEY
        else "elden_ring"
    )
    game_mode = (
        "early_access" if game == "nrftw"
        else "retail" if game == "crimson_desert"
        else "retail" if game == MORTAL_SHELL_2_GAME_KEY
        else "err" if game_mode == "err" else "vanilla"
    )
    window = max(2, min(20, _integer(window, 10)))
    if game == "nrftw":
        mode_filter = "COALESCE(game_mode, 'early_access')='early_access'"
    elif game in {MORTAL_SHELL_2_GAME_KEY, "crimson_desert"}:
        mode_filter = "COALESCE(game_mode, 'retail')='retail'"
    else:
        mode_filter = (
            "game_mode='err'" if game_mode == "err"
            else "COALESCE(game_mode, 'vanilla')!='err'"
        )
    tokens = db.execute(text(f"""
        SELECT session_token
        FROM sl_collection_sessions
        WHERE user_id=:user_id AND game=:game
          AND COALESCE(is_archived, 0) != 2
          AND {mode_filter}
        ORDER BY started_at DESC
        LIMIT {window}
    """), {"user_id": user_id, "game": game}).scalars().all()
    runs = [
        run for run in (
            _load_run(
                db, user_id, token,
                include_build_detail=include_revision_detail,
            ) for token in reversed(tokens)
        ) if run
    ]
    death_values = [run["metrics"]["deaths"] for run in runs]
    tracked_values = [run["metrics"]["tracked_play_seconds"] for run in runs]
    boss_values = [run["metrics"]["bosses_defeated"] for run in runs]
    completion_values = [
        run["metrics"]["boss_completion_percent"] for run in runs
    ]
    attempt_values = [
        run["metrics"]["average_observed_attempts_per_clear"] for run in runs
    ]
    deaths_per_clear_values = [
        run["metrics"]["recorded_deaths_per_clear"] for run in runs
    ]
    pace_values = [run["metrics"]["bosses_per_tracked_hour"] for run in runs]
    major_attempt_values = [
        run["metrics"]["average_observed_attempts_per_major_clear"]
        for run in runs
    ]
    repeat_bosses = _repeat_boss_trends(runs)
    cohorts = _build_cohorts(runs)
    correlations = _stat_correlations(runs)
    version_performance = _build_version_performance(runs)
    result = {
        "schema_version": "soulslike.run-trends.v1",
        "game": game,
        "game_mode": game_mode,
        "game_label": (
            "No Rest for the Wicked" if game == "nrftw"
            else "Mortal Shell II" if game == MORTAL_SHELL_2_GAME_KEY
            else "Crimson Desert" if game == "crimson_desert"
            else "Elden Ring Reforged" if game_mode == "err"
            else "Elden Ring"
        ),
        "window_requested": window,
        "run_count": len(runs),
        "completed_run_count": sum(not run.get("is_active") for run in runs),
        "active_run_count": sum(bool(run.get("is_active")) for run in runs),
        "runs": runs,
        "coverage": {
            "run_count": len(runs),
            "tracked_time_runs": sum(value is not None for value in tracked_values),
            "boss_clear_runs": sum(value is not None for value in attempt_values),
            "build_snapshot_runs": sum(bool(run.get("build")) for run in runs),
            "comparable_build_versions": version_performance[
                "comparable_version_count"
            ],
        },
        "totals": {
            "deaths": sum(death_values),
            "tracked_play_seconds": sum(value or 0 for value in tracked_values),
            "bosses_defeated": sum(boss_values),
        },
        "trends": {
            "deaths": _trend(death_values, lower_is_better=True),
            "tracked_play_seconds": _trend(tracked_values, lower_is_better=None),
            "bosses_defeated": _trend(boss_values),
            "boss_completion_percent": _trend(completion_values),
            "average_observed_attempts_per_clear": _trend(
                attempt_values, lower_is_better=True,
            ),
            "recorded_deaths_per_clear": _trend(
                deaths_per_clear_values, lower_is_better=True,
            ),
            "bosses_per_tracked_hour": _trend(pace_values),
            "average_observed_attempts_per_major_clear": _trend(
                major_attempt_values, lower_is_better=True,
            ),
        },
        "repeat_bosses": repeat_bosses,
        "build_cohorts": cohorts,
        "build_version_performance": version_performance,
        "stat_correlations": correlations,
        "definitions": {
            "trend": (
                "A least-squares direction across the selected ended runs plus "
                "the current run checkpoint when one is active. Live totals can "
                "still rise, and the direction does not prove causation."
            ),
            "consistency": (
                "Population standard deviation across the selected runs. A "
                "smaller spread means the recorded result varied less."
            ),
            "build_cohort": (
                "Runs grouped by the two highest combat stats in the immutable "
                "run-start build snapshot."
            ),
            "build_version_performance": (
                "A linked run is divided at each saved build revision. Deaths, "
                "tracked time, boss clears, and observed attempts are attributed "
                "to the revision active at that point. Revision comparisons use "
                "normalized rates and still do not prove the build caused a change."
            ),
            "correlation": (
                "Pearson association over at least three runs with pinned build "
                "snapshots and varying values. Association does not prove cause."
            ),
            "major_boss": (
                "Great Enemy, Legend, Demigod, and God tiers. Major-boss "
                "attempts remain observed attempts: recorded deaths plus one "
                "successful clear, not unseen controller attempts."
            ),
        },
    }
    result["insights"] = _trend_insights(result)
    return result
