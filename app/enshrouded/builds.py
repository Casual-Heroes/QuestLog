"""Owned and shareable Enshrouded build records.

Enshrouded uses the same game-neutral build/version tables as the DD2
builder.  This keeps ownership, public sharing, revision history, and Journey
connections consistent without forcing Enshrouded into the Soulslike UI.
"""

from __future__ import annotations

import json
import secrets
import time

from sqlalchemy import text

from app.public_errors import PublicInputError
from app.db import get_db_session

from .builder import MAX_SKILL_POINTS, builder_catalog


GAME_ID = "enshrouded"
MAX_BUILDS = 50


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def normalize_build_state(value, *, trim_over_budget=False):
    """Return a bounded build state containing only current catalog IDs."""
    if not isinstance(value, dict):
        raise PublicInputError("The build data is invalid.")
    payload = builder_catalog()
    slot_by_key = {row["key"]: row for row in payload["slots"]}
    valid_slots = set(slot_by_key)
    gear_by_id = {row["id"]: row for row in payload["gear"]}
    valid_gear = set(gear_by_id)
    node_by_id = {row["id"]: row for row in payload["skill_nodes"]}

    raw_slots = value.get("slots") or {}
    if not isinstance(raw_slots, dict):
        raise PublicInputError("The equipment selection is invalid.")
    slots = {}
    for key, item_id in raw_slots.items():
        key, item_id = str(key), str(item_id)
        item = gear_by_id.get(item_id)
        if (
            key in valid_slots and item
            and item.get("slot") in slot_by_key[key]["game_slots"]
        ):
            slots[key] = item_id
    raw_options = value.get("slot_options") or {}
    if not isinstance(raw_options, dict):
        raise PublicInputError("The equipment configuration is invalid.")
    rarity_upgrades = {
        "Common": 1, "Uncommon": 2, "Rare": 3, "Epic": 4, "Legendary": 5,
    }
    slot_options = {}
    for key, raw in raw_options.items():
        key = str(key)
        item = gear_by_id.get(slots.get(key, ""))
        if not item or not item.get("can_configure") or not isinstance(raw, dict):
            continue
        try:
            level = int(raw.get("level") or item["level_min"])
            upgrade = int(raw.get("upgrade") or 0)
        except (TypeError, ValueError):
            continue
        level = max(int(item["level_min"]), min(int(item["level_max"]), level))
        rarities = item.get("possible_rarities") or [item["rarity"]]
        rarity = str(raw.get("rarity") or item["rarity"])
        if rarity not in rarities:
            rarity = item["rarity"] if item["rarity"] in rarities else rarities[0]
        upgrade_cap = rarity_upgrades.get(rarity, 0)
        upgrade = max(0, min(upgrade_cap, 55 - level, upgrade))
        slot_options[key] = {
            "level": level, "rarity": rarity, "upgrade": upgrade,
        }

    raw_skills = value.get("skills") or {}
    if isinstance(raw_skills, list):
        raw_skills = {str(node_id): 1 for node_id in raw_skills}
    if not isinstance(raw_skills, dict):
        raise PublicInputError("The skill selection is invalid.")
    skills = {}
    for node_id, raw_rank in raw_skills.items():
        node = node_by_id.get(str(node_id))
        if not node:
            continue
        try:
            rank = int(raw_rank)
        except (TypeError, ValueError):
            continue
        if rank > 0:
            skills[str(node_id)] = min(rank, int(node["max_rank"]))
    points_used = sum(
        rank * max(0, int(node_by_id[node_id].get("cost") or 0))
        for node_id, rank in skills.items()
    )
    if points_used > MAX_SKILL_POINTS and trim_over_budget:
        # Older browser/server drafts predate budget enforcement. Remove the
        # most recently stored ranks first, preferring an exact reduction so
        # the retained build stays as close to 212 points as possible.
        while points_used > MAX_SKILL_POINTS:
            excess = points_used - MAX_SKILL_POINTS
            candidates = [
                (node_id, max(0, int(node_by_id[node_id].get("cost") or 0)))
                for node_id in reversed(skills)
                if skills[node_id] > 0
                and max(0, int(node_by_id[node_id].get("cost") or 0)) > 0
            ]
            if not candidates:
                break
            fitting = [candidate for candidate in candidates if candidate[1] <= excess]
            node_id, cost = fitting[0] if fitting else min(candidates, key=lambda row: row[1])
            skills[node_id] -= 1
            if skills[node_id] <= 0:
                del skills[node_id]
            points_used -= cost
    if points_used > MAX_SKILL_POINTS:
        raise PublicInputError(
            f"An Enshrouded 1.0 build cannot use more than {MAX_SKILL_POINTS} skill points."
        )
    return {
        "schema_version": 2, "slots": slots,
        "slot_options": slot_options, "skills": skills,
    }


def load_builder_context(*, user_id=None, build_id=0, share_token=""):
    saved_builds = []
    initial = None
    if not user_id and not share_token:
        return saved_builds, initial
    with get_db_session() as db:
        if user_id:
            saved_builds = [dict(row) for row in db.execute(text("""
                SELECT id, name, is_public, share_token, updated_at
                FROM sl_wiki_builds
                WHERE user_id=:user_id AND game_id=:game_id
                ORDER BY updated_at DESC LIMIT 50
            """), {"user_id": user_id, "game_id": GAME_ID}).mappings().all()]
        if build_id and user_id:
            initial = db.execute(text("""
                SELECT id, name, description, state_json, is_public, share_token
                FROM sl_wiki_builds
                WHERE id=:build_id AND user_id=:user_id AND game_id=:game_id
                LIMIT 1
            """), {
                "build_id": build_id, "user_id": user_id, "game_id": GAME_ID,
            }).mappings().first()
        elif share_token:
            initial = db.execute(text("""
                SELECT id, name, description, state_json, is_public, share_token,
                       user_id
                FROM sl_wiki_builds
                WHERE share_token=:token AND game_id=:game_id AND is_public=1
                LIMIT 1
            """), {"token": share_token, "game_id": GAME_ID}).mappings().first()
        if initial:
            initial = dict(initial)
            initial["is_owner"] = bool(user_id and int(initial.get("user_id") or user_id) == int(user_id))
            initial["state"] = normalize_build_state(
                json.loads(initial.pop("state_json")), trim_over_budget=True
            )
    return saved_builds, initial


class BuildNotFound(LookupError):
    public_message = "Build not found."

    def __init__(self):
        super().__init__(self.public_message)


class BuildLimitReached(OverflowError):
    public_message = "You have reached the 50-build limit."

    def __init__(self):
        super().__init__(self.public_message)


def save_build(*, user_id, data):
    state = normalize_build_state(data.get("state") or {})
    try:
        build_id = max(0, int(data.get("build_id") or 0))
    except (TypeError, ValueError):
        build_id = 0
    name = " ".join(str(data.get("name") or "Enshrouded Build").split())[:200]
    if not name:
        raise PublicInputError("Enter a build name.")
    description = str(data.get("description") or "").strip()[:2000]
    is_public = 1 if data.get("is_public") else 0
    state_json = _canonical(state)
    now = int(time.time())
    release_id = str(builder_catalog()["revision"])
    with get_db_session() as db:
        if build_id:
            existing = db.execute(text("""
                SELECT id, share_token FROM sl_wiki_builds
                WHERE id=:build_id AND user_id=:user_id AND game_id=:game_id
                FOR UPDATE
            """), {
                "build_id": build_id, "user_id": user_id, "game_id": GAME_ID,
            }).mappings().first()
            if not existing:
                raise BuildNotFound
            token = existing["share_token"]
            db.execute(text("""
                UPDATE sl_wiki_builds SET name=:name, description=:description,
                    state_json=:state, is_public=:is_public,
                    source_release_id=:release_id, updated_at=:updated_at
                WHERE id=:build_id AND user_id=:user_id AND game_id=:game_id
            """), {
                "name": name, "description": description, "state": state_json,
                "is_public": is_public, "release_id": release_id,
                "updated_at": now, "build_id": build_id, "user_id": user_id,
                "game_id": GAME_ID,
            })
        else:
            count = db.execute(text("""
                SELECT COUNT(*) FROM sl_wiki_builds
                WHERE user_id=:user_id AND game_id=:game_id
            """), {"user_id": user_id, "game_id": GAME_ID}).scalar() or 0
            if int(count) >= MAX_BUILDS:
                raise BuildLimitReached
            token = secrets.token_urlsafe(12)
            result = db.execute(text("""
                INSERT INTO sl_wiki_builds
                    (user_id, game_id, source_release_id, name, description,
                     state_json, is_public, share_token, created_at, updated_at)
                VALUES
                    (:user_id, :game_id, :release_id, :name, :description,
                     :state, :is_public, :token, :created_at, :updated_at)
            """), {
                "user_id": user_id, "game_id": GAME_ID,
                "release_id": release_id, "name": name,
                "description": description, "state": state_json,
                "is_public": is_public, "token": token,
                "created_at": now, "updated_at": now,
            })
            build_id = int(result.lastrowid)
        latest = db.execute(text("""
            SELECT version_number, state_json FROM sl_wiki_build_versions
            WHERE build_id=:build_id ORDER BY version_number DESC LIMIT 1
        """), {"build_id": build_id}).mappings().first()
        if not latest or latest["state_json"] != state_json:
            version = int(latest["version_number"] if latest else 0) + 1
            db.execute(text("""
                INSERT INTO sl_wiki_build_versions
                    (build_id, version_number, state_json, changes_json,
                     change_reason, created_at)
                VALUES (:build_id, :version, :state, :changes, 'save', :created_at)
            """), {
                "build_id": build_id, "version": version, "state": state_json,
                "changes": '["Build saved"]', "created_at": now,
            })
        db.commit()
    return {"build_id": build_id, "share_token": token, "is_public": bool(is_public)}


def delete_build(*, user_id, build_id):
    with get_db_session() as db:
        owned = db.execute(text("""
            SELECT id FROM sl_wiki_builds
            WHERE id=:build_id AND user_id=:user_id AND game_id=:game_id
        """), {
            "build_id": build_id, "user_id": user_id, "game_id": GAME_ID,
        }).scalar()
        if not owned:
            raise BuildNotFound
        db.execute(text("DELETE FROM sl_wiki_build_versions WHERE build_id=:build_id"), {"build_id": build_id})
        db.execute(text("""
            DELETE FROM sl_wiki_builds
            WHERE id=:build_id AND user_id=:user_id AND game_id=:game_id
        """), {"build_id": build_id, "user_id": user_id, "game_id": GAME_ID})
        db.commit()
