"""Validated, build-pinned Dragon's Dogma 2 V7 authority importer."""

from __future__ import annotations

from collections import defaultdict
import hashlib
import json
import mimetypes
from pathlib import Path, PurePosixPath
import shutil
import time
import zipfile

from sqlalchemy import text

from app.db import get_engine
from .dd2_wiki import GAME_ID, MANIFEST_SHA256, RELEASE_ID, STEAM_BUILD_ID
from .game_wiki import stable_route_key


EXPECTED_COUNTS = {
    "item": 609,
    "weapon": 462,
    "armor": 539,
    "ring": 90,
    "vocation": 10,
    "skill": 363,
    "augment": 53,
    "enemy": 239,
    "boss": 86,
    "enhancement": 466,
    "enemy_status": 239,
    "status_profile": 200,
    "status_target": 253,
    "level_increment": 998,
}
SAFE_MIME = {"image/png"}


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_bytes(value):
    return hashlib.sha256(value).hexdigest()


def _safe_archive_name(name):
    path = PurePosixPath(name)
    return bool(name) and not path.is_absolute() and ".." not in path.parts and "\\" not in name


class DD2Authority:
    def __init__(self, archive_path):
        self.archive_path = Path(archive_path).resolve()
        self.zip = zipfile.ZipFile(self.archive_path)
        names = self.zip.namelist()
        if not names or any(not _safe_archive_name(name) for name in names):
            raise ValueError("The DD2 authority contains an unsafe path.")
        if len(names) != len(set(names)):
            raise ValueError("The DD2 authority contains duplicate paths.")
        self.names = set(names)
        self.package_manifest = self.json("PACKAGE_MANIFEST.json")
        self._verify_package()
        self.manifest = self.json("handoff/manifest.json")
        self._verify_handoff()
        self.readiness = self.json("handoff/release_readiness.json")
        self.import_contract = self.json("handoff/import_contract.json")
        self._verify_identity()
        self._verify_receipts()

    def close(self):
        self.zip.close()

    def read(self, path):
        if path not in self.names:
            raise ValueError(f"Required authority file is missing: {path}")
        return self.zip.read(path)

    def json(self, path):
        try:
            return json.loads(self.read(path).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError(f"Invalid JSON authority file: {path}") from exc

    def jsonl(self, path):
        rows = []
        for number, line in enumerate(self.read(path).decode("utf-8").splitlines(), 1):
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSONL at {path}:{number}") from exc
            if not isinstance(value, dict):
                raise ValueError(f"Non-object JSONL record at {path}:{number}")
            rows.append(value)
        return rows

    def _verify_entries(self, entries, prefix=""):
        seen = set()
        for entry in entries:
            path = f"{prefix}{entry.get('path') or ''}"
            if path in seen or path not in self.names or not _safe_archive_name(path):
                raise ValueError(f"Invalid manifest path: {path}")
            seen.add(path)
            content = self.read(path)
            if len(content) != int(entry.get("bytes") or -1):
                raise ValueError(f"Manifest size mismatch: {path}")
            if _sha256_bytes(content) != entry.get("sha256"):
                raise ValueError(f"Manifest hash mismatch: {path}")

    def _verify_package(self):
        manifest = self.package_manifest
        if manifest.get("release_id") != RELEASE_ID:
            raise ValueError("Unexpected DD2 package release ID.")
        if int(manifest.get("steam_build_id") or 0) != STEAM_BUILD_ID:
            raise ValueError("Unexpected DD2 package build ID.")
        self._verify_entries(manifest.get("files") or [])

    def _verify_handoff(self):
        digest = _sha256_bytes(self.read("handoff/manifest.json"))
        if digest != MANIFEST_SHA256:
            raise ValueError("Unexpected DD2 handoff manifest hash.")
        if digest != self.package_manifest.get("handoff_manifest_sha256"):
            raise ValueError("Package and handoff manifest identities differ.")
        self._verify_entries(self.manifest.get("files") or [], "handoff/")

    def _verify_identity(self):
        contracts = (
            "handoff/manifest.json", "handoff/release_readiness.json",
            "handoff/import_contract.json", "handoff/game_hub_integration.json",
            "handoff/security_acceptance.json",
            "handoff/evidence/enhancement_master_join.validation.json",
        )
        for path in contracts:
            if self.json(path).get("release_id") != RELEASE_ID:
                raise ValueError(f"Unexpected release identity in {path}")
        if self.readiness.get("blocked"):
            raise ValueError("The DD2 authority declares release blockers.")

    def _verify_receipts(self):
        for path in (
            "validation/site_handoff_v7r2.core.validation.json",
            "validation/site_handoff_v7r2.validation.json",
        ):
            receipt = self.json(path)
            if receipt.get("complete") is not True:
                raise ValueError(f"Incomplete authority receipt: {path}")
            if receipt.get("release_id") != RELEASE_ID:
                raise ValueError(f"Unexpected receipt release identity: {path}")
            if receipt.get("manifest_sha256") != MANIFEST_SHA256:
                raise ValueError(f"Unexpected receipt manifest identity: {path}")
            if any(check.get("passed") is not True for check in receipt.get("checks") or []):
                raise ValueError(f"Failed authority receipt check: {path}")


def _name(record, fallback):
    value = record.get("name")
    if isinstance(value, dict):
        value = value.get("en")
    return " ".join(str(value or fallback).replace("\r", " ").replace("\n", " ").split())[:255]


def _description(record):
    value = record.get("description")
    if isinstance(value, dict):
        value = value.get("en")
    return " ".join(str(value or "").replace("\r", " ").replace("\n", " ").split())


def _spoiler_hidden(record):
    spoiler = record.get("spoiler") or {}
    reveal = spoiler.get("reveal")
    safe_default = spoiler.get("safe_default")
    visible_states = {None, "show"}
    concealed_states = {
        "hide", "conceal", "hide_details", "hide_name_and_details",
        "show_name_hide_encounter_details",
        "hide_location_and_encounter_details",
    }
    for value in (reveal, safe_default):
        if value not in visible_states | concealed_states:
            raise ValueError(f"Unknown DD2 spoiler state: {value}")
    return bool(
        spoiler.get("hidden_by_default")
        or reveal in concealed_states
        or safe_default in concealed_states
    )


def _icon_id(record):
    icon = record.get("icon") or record.get("icon_ref") or {}
    return str(icon.get("sprite_id") or "")[:191] or None


def _search_aliases(record):
    values = []
    for key in ("aliases", "alternate_names", "name_aliases"):
        raw = record.get(key)
        if isinstance(raw, dict):
            candidates = tuple(raw.values())
        elif isinstance(raw, str):
            candidates = (raw,)
        elif isinstance(raw, (list, tuple, set)):
            candidates = raw
        else:
            candidates = ()
        for candidate in candidates:
            if isinstance(candidate, str):
                value = " ".join(candidate.split())[:255]
                if value:
                    values.append(value)
        if len(values) >= 20:
            break
    return values[:20]


def _entity(record, entity_type, stable_id, fallback, *, public=True):
    stable_id = str(stable_id or "")[:191]
    if not stable_id:
        raise ValueError(f"Missing stable ID for {entity_type}")
    hidden = _spoiler_hidden(record)
    label = _name(record, fallback)
    safe = str(record.get("safe_public_name") or "").strip()
    if hidden and not safe:
        safe = f"Undiscovered {entity_type.replace('_', ' ')}"
    if not hidden:
        safe = label
    search = safe if hidden else " ".join((
        label, *_search_aliases(record), _description(record),
    ))
    content_scope = str(
        record.get("content_scope")
        or (record.get("content_attribution") or {}).get("content_scope")
        or "unresolved"
    )[:64]
    return {
        "entity_type": entity_type,
        "stable_id": stable_id,
        "route_key": stable_route_key(stable_id),
        "canonical_label": label,
        "safe_label": safe[:255],
        "content_scope": content_scope,
        "icon_stable_id": _icon_id(record),
        "spoiler_hidden": 1 if hidden else 0,
        "is_public": 1 if public else 0,
        "search_text": search[:8000],
        "payload_json": _canonical(record),
    }


def build_import_plan(authority):
    datasets = "handoff/datasets/"
    entities = {}
    relations = set()

    def add(record, entity_type, stable_id, fallback, public=True):
        value = _entity(record, entity_type, stable_id, fallback, public=public)
        key = value["stable_id"]
        if key in entities:
            raise ValueError(f"Duplicate active stable ID: {key}")
        entities[key] = value
        return key

    def relate(source, relation_type, target, payload=None):
        if not source or not target or source == target:
            return
        relations.add((str(source)[:191], str(relation_type)[:64], str(target)[:191], _canonical(payload or {})))

    items_doc = authority.json(datasets + "items.json")
    item_records = {row["id"]: row for row in items_doc.get("items") or []}
    specialized = {}
    for file_name, key, entity_type in (
        ("weapons.json", "weapons", "weapon"),
        ("armor.json", "armor", "armor"),
        ("rings.json", "rings", "ring"),
    ):
        for row in authority.json(datasets + file_name).get(key) or []:
            specialized[row["id"]] = (row, entity_type)
    for stable_id, base in item_records.items():
        record, entity_type = specialized.get(stable_id, (base, "item"))
        add(record, entity_type, stable_id, f"Item {record.get('game_item_id')}")
    for row in authority.json(datasets + "unpublished_items.json").get("items") or []:
        stable_id = f"dd2:item:{row.get('game_item_id')}"
        add(
            row, "internal_item", stable_id,
            f"Internal item {row.get('game_item_id')}", public=False,
        )

    for file_name, key, entity_type, id_key in (
        ("areas.json", "areas", "area", "id"),
        ("vocations.json", "vocations", "vocation", "entity_id"),
        ("skills.json", "skills", "skill", "entity_id"),
        ("augments.json", "augments", "augment", "entity_id"),
        ("locations.json", "locations", "location", "entity_id"),
        ("map_markers.json", "markers", "map_marker", "entity_id"),
    ):
        for row in authority.json(datasets + file_name).get(key) or []:
            add(row, entity_type, row.get(id_key), entity_type.title())

    matchup_by_enemy = {
        row.get("entity_id"): row
        for row in authority.json(datasets + "enemy_matchups.json").get("profiles") or []
    }
    status_by_enemy = {
        row.get("entity_id"): row
        for row in authority.json(datasets + "enemy_status_profiles.json").get("entities") or []
    }
    for row in authority.json(datasets + "enemies.json").get("enemies") or []:
        entity_id = row.get("entity_id")
        matchup = matchup_by_enemy.get(entity_id)
        status = status_by_enemy.get(entity_id)
        if not matchup or not status:
            raise ValueError(f"Enemy matchup join is incomplete: {entity_id}")
        enriched = {
            **row,
            "combat_modes": matchup.get("combat_modes") or [],
            "acquisition": matchup.get("acquisition") or {},
            "locations": matchup.get("locations") or {},
            "matchup_readiness": matchup.get("matchup_readiness") or {},
            "status_profile": status,
        }
        add(enriched, "enemy", entity_id, "Enemy")

    for row in status_by_enemy.values():
        entity_id = str(row.get("entity_id") or "")
        stable_id = f"dd2:enemy-status:{hashlib.sha256(entity_id.encode()).hexdigest()[:24]}"
        add(row, "enemy_status", stable_id, "Enemy status", public=False)
        relate(entity_id, "has_status_profile", stable_id)

    enhancements = authority.json(datasets + "equipment_enhancements.json")
    if enhancements.get("orphans") != []:
        raise ValueError("Active enhancement orphans are forbidden.")
    excluded = enhancements.get("excluded_source_records") or []
    if {row.get("item_id") for row in excluded} != {1014, 2008}:
        raise ValueError("Unexpected excluded enhancement partition.")
    for row in enhancements.get("profiles") or []:
        stable_id = add(row, "enhancement", row.get("id"), "Enhancement profile")
        relate(stable_id, "enhances", (row.get("equipment") or {}).get("entity_id"))

    for row in authority.json(datasets + "boss_matchups.json").get("profiles") or []:
        source_id = str(row.get("entity_id") or "")
        stable_id = f"dd2:boss:{hashlib.sha256(source_id.encode()).hexdigest()[:24]}"
        enriched = {**row, "source_entity_id": source_id}
        add(enriched, "boss", stable_id, "Boss")
        relate(stable_id, "boss_profile_for", source_id)
        for drop in (row.get("acquisition") or {}).get("drops") or []:
            target = drop.get("entity_id") or (f"dd2:item:{drop.get('item_id')}" if drop.get("item_id") is not None else "")
            relate(stable_id, "drops", target, drop)

    for row in authority.json(datasets + "status_profiles.json").get("profiles") or []:
        stable_id = f"dd2:status-profile:{row.get('profile_hash')}"
        add(row, "status_profile", stable_id, "Status profile", public=False)

    for row in authority.json(datasets + "status_target_index.json").get("targets") or []:
        stable_id = f"dd2:status-target:{int(row.get('target_index') or 0)}"
        add(row, "status_target", stable_id, "Status target", public=False)
        profile_hash = row.get("effective_profile_hash")
        if profile_hash:
            relate(stable_id, "uses_status_profile", f"dd2:status-profile:{profile_hash}")

    progression = authority.json("handoff/formulas/player_stat_progression.json")
    for row in progression.get("level_increments") or []:
        stable_id = f"dd2:level-increment:{int(row.get('level') or 0)}"
        add(row, "level_increment", stable_id, "Level increment", public=False)

    for name in (
        "player_stat_progression", "player_stat_formula", "combat_formula",
    ):
        row = authority.json(f"handoff/formulas/{name}.json")
        add(row, "formula", f"dd2:formula:{name}", name, public=False)
    calculation_scope = authority.json("handoff/calculation_scope.json")
    add(
        calculation_scope, "formula", "dd2:formula:calculation_scope",
        "calculation scope", public=False,
    )

    sources = authority.jsonl(datasets + "acquisition_sources.jsonl")
    for row in sources:
        add(row, "acquisition_source", row.get("id"), "Acquisition source")
    placements = authority.jsonl(datasets + "generation_placements.jsonl")
    for row in placements:
        add(row, "placement", row.get("id"), "Placement")

    edges = authority.jsonl(datasets + "acquisition_edges.jsonl")
    for row in edges:
        item_id = row.get("item_id")
        source = f"dd2:item:{item_id}" if item_id is not None else ""
        relate(source, "acquired_from", row.get("source_id"), row)
    for row in sources:
        for placement_id in row.get("placement_ids") or []:
            relate(row.get("id"), "has_placement", placement_id)
    for row in placements:
        for area in (row.get("region") or {}).get("player_facing_areas") or []:
            area_id = area.get("area_id")
            target = f"dd2:area:{area_id}" if area_id is not None else ""
            relate(row.get("id"), "located_in", target, area)

    for stable_id, value in tuple(entities.items()):
        payload = json.loads(value["payload_json"])
        for relation in payload.get("relations") or []:
            relate(stable_id, relation.get("relation") or "related_to", relation.get("entity_id"), relation)
        if value["entity_type"] in {"item", "weapon", "armor", "ring"}:
            profile_id = payload.get("enhancement_profile_id")
            if profile_id:
                relate(stable_id, "has_enhancement", profile_id)
        if value["entity_type"] == "vocation":
            for equipment in payload.get("starting_equipment") or []:
                item_id = equipment.get("ItemId")
                if item_id is not None:
                    relate(stable_id, "starts_with", f"dd2:item:{item_id}", equipment)

    active_ids = set(entities)
    required_missing = sorted({
        target for source, relation_type, target, _payload in relations
        if relation_type in {"has_enhancement", "enhances"}
        and target not in active_ids
    })
    if required_missing:
        raise ValueError(f"Required DD2 joins are missing: {required_missing[:5]}")
    relations = {
        row for row in relations if row[0] in active_ids and row[2] in active_ids
    }
    reciprocal = set(relations)
    reciprocal.update(
        (target, f"inverse_{relation_type}"[:64], source, payload)
        for source, relation_type, target, payload in relations
    )
    grouped_relations = defaultdict(list)
    for source, relation_type, target, payload in reciprocal:
        grouped_relations[(source, relation_type, target)].append(payload)
    reciprocal = {
        (
            source,
            relation_type,
            target,
            _canonical(
                json.loads(payloads[0]) if len(payloads) == 1
                else {"edges": [json.loads(payload) for payload in sorted(payloads)]}
            ),
        )
        for (source, relation_type, target), payloads in grouped_relations.items()
    }

    counts = defaultdict(int)
    for value in entities.values():
        counts[value["entity_type"]] += 1
    for key, expected in EXPECTED_COUNTS.items():
        if counts[key] != expected:
            raise ValueError(f"Unexpected {key} count: {counts[key]} != {expected}")

    icons = authority.json(datasets + "icon_manifest.json").get("icons") or []
    assets = []
    for icon in icons:
        relative = str(icon.get("site_asset_path") or "")
        source_path = f"handoff/{relative}"
        mime = mimetypes.guess_type(relative)[0] or ""
        usable = icon.get("asset_status") == "usable"
        if not _safe_archive_name(source_path) or source_path not in authority.names:
            if usable:
                raise ValueError(f"Usable icon is missing: {relative}")
            continue
        content = authority.read(source_path)
        if _sha256_bytes(content) != icon.get("sha256"):
            raise ValueError(f"Icon hash mismatch: {relative}")
        if usable and mime not in SAFE_MIME:
            raise ValueError(f"Icon MIME is not allowed: {relative}")
        assets.append({
            "stable_id": str(icon.get("sprite_id") or "")[:191],
            "relative_path": relative[:512], "sha256": icon.get("sha256"),
            "mime_type": mime[:64], "byte_count": len(content),
            "width": icon.get("width"), "height": icon.get("height"),
            "is_usable": 1 if usable else 0,
            "content": content,
        })
    if len(assets) != int(authority.readiness["counts"]["icons"]):
        raise ValueError("Unexpected icon manifest count.")

    return {
        "entities": list(entities.values()),
        "relations": sorted(reciprocal),
        "assets": assets,
        "counts": dict(counts),
        "excluded_source_records": excluded,
    }


def _stage_assets(plan, asset_root):
    root = Path(asset_root).resolve()
    release_root = root / RELEASE_ID
    staging = root / f".{RELEASE_ID}.staging"
    if staging.exists():
        shutil.rmtree(staging)
    staging.mkdir(parents=True, exist_ok=False)
    for asset in plan["assets"]:
        target = (staging / asset["relative_path"]).resolve()
        if staging not in target.parents:
            raise ValueError("Asset path escaped the release root.")
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(asset["content"])
    if release_root.exists():
        for asset in plan["assets"]:
            existing = (release_root / asset["relative_path"]).resolve()
            if release_root not in existing.parents or not existing.is_file():
                raise ValueError("Existing DD2 asset release is incomplete.")
            content = existing.read_bytes()
            if len(content) != asset["byte_count"] or _sha256_bytes(content) != asset["sha256"]:
                raise ValueError("Existing DD2 asset release failed hash verification.")
        shutil.rmtree(staging)
    else:
        staging.rename(release_root)
    return release_root


def import_authority(archive_path, asset_root, *, activate=False, dry_run=False):
    authority = DD2Authority(archive_path)
    try:
        plan = build_import_plan(authority)
        receipt = {
            "schema_version": "questlog.dd2-import-receipt.v1",
            "release_id": RELEASE_ID,
            "game_id": GAME_ID,
            "steam_build_id": STEAM_BUILD_ID,
            "manifest_sha256": MANIFEST_SHA256,
            "archive_sha256": hashlib.sha256(Path(archive_path).read_bytes()).hexdigest(),
            "entity_counts": plan["counts"],
            "relation_count": len(plan["relations"]),
            "asset_count": len(plan["assets"]),
            "excluded_enhancement_ids": [1014, 2008],
            "activated": bool(activate),
            "dry_run": bool(dry_run),
            "timestamp": int(time.time()),
        }
        if dry_run:
            return receipt
        release_root = _stage_assets(plan, asset_root)
        with get_engine().begin() as connection:
            existing = connection.execute(text("""
                SELECT id, status FROM sl_wiki_releases
                WHERE game_id=:game_id AND steam_build_id=:build_id
                  AND release_id=:release_id AND manifest_sha256=:manifest
                LIMIT 1
            """), {
                "game_id": GAME_ID, "build_id": STEAM_BUILD_ID,
                "release_id": RELEASE_ID, "manifest": MANIFEST_SHA256,
            }).mappings().first()
            if existing:
                if activate and existing["status"] != "active":
                    connection.execute(text("""
                        UPDATE sl_wiki_releases SET status='archived'
                        WHERE game_id=:game_id AND status='active'
                    """), {"game_id": GAME_ID})
                    connection.execute(text("""
                        UPDATE sl_wiki_releases
                        SET status='active', activated_at=:activated
                        WHERE id=:release_row_id
                    """), {
                        "activated": int(time.time()),
                        "release_row_id": existing["id"],
                    })
                receipt["idempotent"] = True
                receipt["release_row_id"] = existing["id"]
                receipt["activated"] = bool(
                    activate or existing["status"] == "active"
                )
                return receipt
            result = connection.execute(text("""
                INSERT INTO sl_wiki_releases
                    (game_id, steam_build_id, release_id, schema_version,
                     manifest_sha256, status, import_receipt_json, created_at)
                VALUES
                    (:game_id, :build_id, :release_id, :schema_version,
                     :manifest, 'staged', :receipt, :created_at)
            """), {
                "game_id": GAME_ID, "build_id": STEAM_BUILD_ID,
                "release_id": RELEASE_ID, "schema_version": "7r2",
                "manifest": MANIFEST_SHA256, "receipt": _canonical(receipt),
                "created_at": receipt["timestamp"],
            })
            release_row_id = result.lastrowid
            entity_rows = [{
                **row, "release_row_id": release_row_id, "game_id": GAME_ID,
                "steam_build_id": STEAM_BUILD_ID,
            } for row in plan["entities"]]
            connection.execute(text("""
                INSERT INTO sl_wiki_entities
                    (release_row_id, game_id, steam_build_id, entity_type,
                     stable_id, route_key, canonical_label, safe_label,
                     content_scope, icon_stable_id, spoiler_hidden, is_public,
                     search_text, payload_json)
                VALUES
                    (:release_row_id, :game_id, :steam_build_id, :entity_type,
                     :stable_id, :route_key, :canonical_label, :safe_label,
                     :content_scope, :icon_stable_id, :spoiler_hidden,
                     :is_public, :search_text, :payload_json)
            """), entity_rows)
            relation_rows = [{
                "release_row_id": release_row_id, "source": source,
                "relation": relation, "target": target, "payload": payload,
            } for source, relation, target, payload in plan["relations"]]
            if relation_rows:
                connection.execute(text("""
                    INSERT INTO sl_wiki_relations
                        (release_row_id, source_stable_id, relation_type,
                         target_stable_id, payload_json)
                    VALUES (:release_row_id, :source, :relation, :target, :payload)
                """), relation_rows)
            asset_rows = [{
                **{key: value for key, value in row.items() if key != "content"},
                "release_row_id": release_row_id,
            } for row in plan["assets"]]
            connection.execute(text("""
                INSERT INTO sl_wiki_assets
                    (release_row_id, stable_id, relative_path, sha256,
                     mime_type, byte_count, width, height, is_usable)
                VALUES
                    (:release_row_id, :stable_id, :relative_path, :sha256,
                     :mime_type, :byte_count, :width, :height, :is_usable)
            """), asset_rows)
            if activate:
                connection.execute(text("""
                    UPDATE sl_wiki_releases SET status='archived'
                    WHERE game_id=:game_id AND status='active'
                """), {"game_id": GAME_ID})
                connection.execute(text("""
                    UPDATE sl_wiki_releases
                    SET status='active', activated_at=:activated,
                        import_receipt_json=:receipt
                    WHERE id=:release_row_id
                """), {
                    "activated": int(time.time()), "receipt": _canonical(receipt),
                    "release_row_id": release_row_id,
                })
            receipt.update({
                "idempotent": False, "release_row_id": release_row_id,
                "asset_root": str(release_root),
            })
        return receipt
    finally:
        authority.close()
