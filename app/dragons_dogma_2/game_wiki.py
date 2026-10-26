"""Shared game-neutral wiki registry, projections, and database reads."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
import hashlib
import json
import re
from typing import Callable

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.db import get_db_session


@dataclass(frozen=True)
class WikiGameAdapter:
    game_id: str
    display_name: str
    route_slug: str
    theme: str
    entity_types: tuple[str, ...]
    builder_slots: tuple[tuple[str, str], ...]
    presenter: Callable[[dict, bool], dict]


_ADAPTERS: dict[str, WikiGameAdapter] = {}
_SLUGS: dict[str, str] = {}


def register_wiki_adapter(adapter: WikiGameAdapter):
    if not re.fullmatch(r"[a-z0-9_]{2,64}", adapter.game_id):
        raise ValueError("Invalid wiki game ID")
    if not re.fullmatch(r"[a-z0-9-]{2,80}", adapter.route_slug):
        raise ValueError("Invalid wiki route slug")
    if adapter.game_id in _ADAPTERS or adapter.route_slug in _SLUGS:
        raise ValueError("Duplicate wiki adapter")
    _ADAPTERS[adapter.game_id] = adapter
    _SLUGS[adapter.route_slug] = adapter.game_id
    return adapter


def wiki_adapter(game_id):
    return _ADAPTERS.get(str(game_id or "").strip().casefold())


def wiki_adapter_for_slug(route_slug):
    return wiki_adapter(_SLUGS.get(str(route_slug or "").strip().casefold()))


def active_release(game_id):
    try:
        with get_db_session() as db:
            row = db.execute(text("""
                SELECT id, game_id, steam_build_id, release_id, schema_version,
                       manifest_sha256, import_receipt_json, activated_at
                FROM sl_wiki_releases
                WHERE game_id=:game_id AND status='active'
                ORDER BY activated_at DESC, id DESC LIMIT 1
            """), {"game_id": game_id}).mappings().first()
    except SQLAlchemyError:
        return None
    if not row:
        return None
    value = dict(row)
    try:
        value["import_receipt"] = json.loads(value.pop("import_receipt_json"))
    except (TypeError, ValueError, json.JSONDecodeError):
        value["import_receipt"] = {}
    return value


def _load_payload(row):
    value = dict(row)
    try:
        payload = json.loads(value.pop("payload_json"))
    except (TypeError, ValueError, json.JSONDecodeError):
        payload = {}
    value["payload"] = payload if isinstance(payload, dict) else {}
    return value


def project_entity(row, adapter, reveal=False):
    """Apply spoilers before a record reaches templates or JSON serialization."""
    value = _load_payload(row)
    hidden = bool(value.get("spoiler_hidden")) and not reveal
    if hidden:
        value.update({
            "is_concealed": True,
            "label": value.get("safe_label") or "Undiscovered entry",
            "canonical_label": "",
            "icon_stable_id": None,
            "payload": {
                "spoiler": {"hidden": True},
                "content_scope": value.get("content_scope") or "unresolved",
            },
        })
    else:
        value["is_concealed"] = False
        value["label"] = value.get("canonical_label") or value.get("safe_label")
    return adapter.presenter(value, reveal)


def entity_page(game_id, entity_type, *, limit=50, cursor="", reveal=False):
    adapter = wiki_adapter(game_id)
    if not adapter or entity_type not in adapter.entity_types:
        return None, []
    release = active_release(game_id)
    if not release:
        return None, []
    params = {
        "release_id": release["id"],
        "entity_type": entity_type,
        "cursor": cursor[:255],
        "limit": max(1, min(int(limit), 100)) + 1,
    }
    with get_db_session() as db:
        rows = db.execute(text("""
            SELECT stable_id, route_key, entity_type, canonical_label,
                   safe_label, content_scope, icon_stable_id,
                   spoiler_hidden, payload_json
            FROM sl_wiki_entities
            WHERE release_row_id=:release_id AND entity_type=:entity_type
              AND is_public=1 AND stable_id > :cursor
            ORDER BY stable_id LIMIT :limit
        """), params).mappings().all()
    has_more = len(rows) > params["limit"] - 1
    rows = rows[:params["limit"] - 1]
    projected = [project_entity(row, adapter, reveal) for row in rows]
    next_cursor = rows[-1]["stable_id"] if rows and has_more else ""
    return release, projected, next_cursor


def entity_detail(game_id, entity_type, route_key, *, reveal=False):
    adapter = wiki_adapter(game_id)
    if not adapter or entity_type not in adapter.entity_types:
        return None, None, []
    release = active_release(game_id)
    if not release:
        return None, None, []
    with get_db_session() as db:
        row = db.execute(text("""
            SELECT stable_id, route_key, entity_type, canonical_label,
                   safe_label, content_scope, icon_stable_id,
                   spoiler_hidden, payload_json
            FROM sl_wiki_entities
            WHERE release_row_id=:release_id AND entity_type=:entity_type
              AND route_key=:route_key AND is_public=1 LIMIT 1
        """), {
            "release_id": release["id"], "entity_type": entity_type,
            "route_key": route_key[:191],
        }).mappings().first()
        if not row:
            return release, None, []
        relation_rows = db.execute(text("""
            SELECT r.relation_type, r.payload_json AS relation_payload_json,
                   e.stable_id, e.route_key, e.entity_type,
                   e.canonical_label, e.safe_label, e.content_scope,
                   e.icon_stable_id, e.spoiler_hidden, e.payload_json
            FROM sl_wiki_relations r
            JOIN sl_wiki_entities e
              ON e.release_row_id=r.release_row_id
             AND e.stable_id=r.target_stable_id
            WHERE r.release_row_id=:release_id
              AND r.source_stable_id=:stable_id AND e.is_public=1
              AND (:reveal=1 OR r.spoiler_hidden=0)
            ORDER BY r.relation_type, e.canonical_label LIMIT 500
        """), {
            "release_id": release["id"], "stable_id": row["stable_id"],
            "reveal": 1 if reveal else 0,
        }).mappings().all()
    relations = []
    for relation in relation_rows:
        relation_type = relation["relation_type"]
        projected = project_entity(relation, adapter, reveal)
        if projected.get("is_public_displayable") is False:
            continue
        projected["relation_type"] = relation_type
        try:
            projected["relation_payload"] = json.loads(
                projected.pop("relation_payload_json") or "{}"
            )
        except (TypeError, ValueError, json.JSONDecodeError):
            projected["relation_payload"] = {}
        relations.append(projected)
    entity = project_entity(row, adapter, reveal)
    if entity.get("is_public_displayable") is False:
        entity = None
    return release, entity, relations


def search_entities(
    game_id, query, *, entity_type="", related_to="", limit=20, reveal=False,
    revealed_route_keys=(), allow_fuzzy=True,
):
    """Search one game's public entities.

    ``allow_fuzzy=False`` skips the typo-tolerant fallback, which scans up to
    10,000 labels with ``SequenceMatcher``. Latency-sensitive callers such as
    the global header search disable it.
    """
    adapter = wiki_adapter(game_id)
    query = " ".join(str(query or "").split())[:100]
    related_to = str(related_to or "")[:191]
    if not adapter or (len(query) < 2 and not related_to):
        return None, []
    if entity_type and entity_type not in adapter.entity_types:
        return None, []
    release = active_release(game_id)
    if not release:
        return None, []
    params = {
        "release_id": release["id"],
        "pattern": f"%{query.casefold()}%" if query else "%",
        "entity_type": entity_type, "related_to": related_to,
        "limit": max(1, min(int(limit), 50)),
        "reveal": 1 if reveal else 0,
    }
    type_clause = "AND entity_type=:entity_type" if entity_type else ""
    relation_clause = """AND stable_id IN (
        SELECT target_stable_id FROM sl_wiki_relations
        WHERE release_row_id=:release_id AND source_stable_id=:related_to
          AND (:reveal=1 OR spoiler_hidden=0)
        UNION
        SELECT source_stable_id FROM sl_wiki_relations
        WHERE release_row_id=:release_id AND target_stable_id=:related_to
          AND (:reveal=1 OR spoiler_hidden=0)
    )""" if related_to else ""
    search_column = "search_text" if reveal else (
        "CASE WHEN spoiler_hidden=1 THEN safe_label ELSE search_text END"
    )
    order_column = "canonical_label" if reveal else (
        "CASE WHEN spoiler_hidden=1 THEN safe_label ELSE canonical_label END"
    )
    with get_db_session() as db:
        rows = db.execute(text(f"""
            SELECT stable_id, route_key, entity_type, canonical_label,
                   safe_label, content_scope, icon_stable_id,
                   spoiler_hidden, payload_json
            FROM sl_wiki_entities
            WHERE release_row_id=:release_id AND is_public=1 {type_clause}
              {relation_clause}
              AND LOWER({search_column}) LIKE :pattern
            ORDER BY {order_column}, stable_id LIMIT :limit
        """), params).mappings().all()
        if allow_fuzzy and not rows and len(query) >= 3:
            # Rank on labels only; load full payloads for the few winners.
            candidates = db.execute(text(f"""
                SELECT stable_id, canonical_label, safe_label, spoiler_hidden
                FROM sl_wiki_entities
                WHERE release_row_id=:release_id AND is_public=1 {type_clause}
                  {relation_clause}
                ORDER BY stable_id LIMIT 10000
            """), params).mappings().all()
            needle = query.casefold()
            ranked = []
            for candidate in candidates:
                label = (
                    candidate["safe_label"]
                    if candidate["spoiler_hidden"] and not reveal
                    else candidate["canonical_label"]
                )
                score = SequenceMatcher(
                    None, needle, str(label or "").casefold(), autojunk=False,
                ).ratio()
                if score >= 0.62:
                    ranked.append((score, candidate["stable_id"]))
            ranked.sort(key=lambda value: (-value[0], value[1]))
            winners = [stable_id for _score, stable_id in ranked[:params["limit"]]]
            if winners:
                placeholders = ",".join(
                    f":winner_{index}" for index in range(len(winners))
                )
                winner_params = {
                    "release_id": release["id"],
                    **{f"winner_{index}": value
                       for index, value in enumerate(winners)},
                }
                found = {
                    row["stable_id"]: row for row in db.execute(text(f"""
                        SELECT stable_id, route_key, entity_type,
                               canonical_label, safe_label, content_scope,
                               icon_stable_id, spoiler_hidden, payload_json
                        FROM sl_wiki_entities
                        WHERE release_row_id=:release_id AND is_public=1
                          AND stable_id IN ({placeholders})
                    """), winner_params).mappings().all()
                }
                rows = [found[value] for value in winners if value in found]
    revealed_route_keys = {
        str(value or "")[:24] for value in revealed_route_keys if value
    }
    projected_rows = [
        project_entity(
            row, adapter,
            reveal or str(row.get("route_key") or "") in revealed_route_keys,
        )
        for row in rows
    ]
    return release, [
        row for row in projected_rows
        if row.get("is_public_displayable") is not False
    ]


def entities_by_route_keys(game_id, route_keys, *, reveal=False, limit=20):
    """Resolve a bounded ordered set of opaque recent-record keys."""
    adapter = wiki_adapter(game_id)
    keys = list(dict.fromkeys(
        str(value or "")[:191] for value in route_keys if value
    ))[:max(1, min(int(limit), 50))]
    release = active_release(game_id)
    if not adapter or not release or not keys:
        return release, []
    placeholders = ",".join(f":key_{index}" for index, _key in enumerate(keys))
    params = {"release_id": release["id"]}
    params.update({f"key_{index}": key for index, key in enumerate(keys)})
    with get_db_session() as db:
        rows = db.execute(text(f"""
            SELECT stable_id, route_key, entity_type, canonical_label,
                   safe_label, content_scope, icon_stable_id,
                   spoiler_hidden, payload_json
            FROM sl_wiki_entities
            WHERE release_row_id=:release_id AND is_public=1
              AND route_key IN ({placeholders})
        """), params).mappings().all()
    by_key = {
        row["route_key"]: project_entity(row, adapter, reveal) for row in rows
    }
    return release, [by_key[key] for key in keys if key in by_key]


def stable_route_key(stable_id):
    """Produce an opaque deterministic key that never embeds a spoiler name."""
    raw = str(stable_id or "").encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def reveal_requested(request, route_key=None):
    """Use the existing session boundary; anonymous reveal remains local per session."""
    if request.session.get("soulslike_spoilers_revealed", False):
        return True
    if route_key:
        return route_key in set(request.session.get("soulslike_spoiler_entries") or [])
    return False
