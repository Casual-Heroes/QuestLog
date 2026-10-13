"""Validated, build-pinned Dragon's Dogma 2 V7 authority importer."""

from __future__ import annotations

from collections import defaultdict
import hashlib
import io
import json
import math
import mimetypes
from pathlib import Path, PurePosixPath
import re
import shutil
import time
import zipfile

from sqlalchemy import text

from app.db import get_engine
from .dd2_wiki import (
    ARCHIVE_SHA256, GAME_ID, MANIFEST_SHA256, RELEASE_ID, RELEASE_REVISION,
    STEAM_BUILD_ID,
)
from .game_wiki import stable_route_key


EXPECTED_COUNTS = {
    "item": 609,
    "weapon": 462,
    "armor": 539,
    "ring": 90,
    "vocation": 10,
    "skill": 363,
    "augment": 53,
    "enemy": 96,
    "enemy_variant": 239,
    "boss": 86,
    "enhancement": 466,
    "enemy_status": 239,
    "status_profile": 200,
    "status_target": 253,
    "level_increment": 998,
    "quest": 164,
    "quest_reward": 223,
    "npc": 1706,
    "npc_schedule": 5010,
    "affinity_action": 44,
    "affinity": 2,
    "pawn_badge": 59,
    "merchant": 51,
    "internal_shop_table": 45,
    "asset": 29,
    "tutorial": 138,
    "loading_tip": 357,
    "pawn_inclination": 4,
    "pawn_specialization": 9,
    "pawn_generation_rule": 16,
    "pawn_runtime_catalog": 8,
}
EXPECTED_PUBLIC_COUNTS = {
    "quest": 123,
    "quest_reward": 184,
    "npc": 1058,
    "npc_schedule": 5008,
    "pawn_badge": 19,
    "merchant": 51,
    "enemy": 70,
    "tutorial": 115,
    "loading_tip": 353,
    "pawn_inclination": 4,
    "pawn_specialization": 9,
}
SAFE_MIME = {"image/png", "image/webp", "image/avif"}

R7_REQUIRED_DATASET_ORDER = (
    "datasets/npcs.json",
    "datasets/npc_schedules.jsonl",
    "datasets/quests.json",
    "datasets/quest_rewards.json",
    "datasets/affinity.json",
    "datasets/tutorials.json",
    "datasets/loading_tips.json",
    "datasets/pawn_inclinations.json",
    "datasets/pawn_specializations.json",
    "datasets/pawn_generation_rules.json",
    "datasets/pawn_runtime_rules.json",
    "datasets/pawn_badges.json",
    "datasets/pawn_badge_icons.json",
    "datasets/merchants.json",
    "datasets/enemies.json",
    "datasets/enemy_matchups.json",
    "datasets/enemy_families.json",
    "datasets/enemy_status_profiles.json",
    "datasets/maps/player_facing_regions.json",
    "datasets/maps/local_map_layers.json",
    "datasets/maps/full_map_assets.json",
    "datasets/maps/full_map_coordinate_transform.json",
    "datasets/maps/manual_placements.jsonl",
    "datasets/maps/enemy_placements.json",
    "datasets/maps/npc_placements.json",
    "datasets/maps/location_loot.json",
)


def _canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256_bytes(value):
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_archive_name(name):
    path = PurePosixPath(name)
    return bool(name) and not path.is_absolute() and ".." not in path.parts and "\\" not in name


class DD2Authority:
    def __init__(self, archive_path):
        self.archive_path = Path(archive_path).resolve()
        self.archive_sha256 = _sha256_file(self.archive_path)
        if self.archive_sha256 != ARCHIVE_SHA256:
            raise ValueError("Unexpected DD2 authority archive hash.")
        self.zip = zipfile.ZipFile(self.archive_path)
        names = self.zip.namelist()
        if not names or any(not _safe_archive_name(name) for name in names):
            raise ValueError("The DD2 authority contains an unsafe path.")
        if len(names) != len(set(names)):
            raise ValueError("The DD2 authority contains duplicate paths.")
        self.names = set(names)
        self.manifest = self.json("manifest.json")
        self.package_manifest = self.manifest
        self._verify_package()
        self.readiness = self.json("release_readiness.json")
        self.import_contract = self.json("import_contract.json")
        self._verify_identity()
        self._verify_receipts()
        load_order = self.import_contract.get("load_order") or []
        if len(load_order) != len(set(load_order)):
            raise ValueError("The DD2 import load order contains duplicates.")
        try:
            positions = [load_order.index(path) for path in R7_REQUIRED_DATASET_ORDER]
        except ValueError as exc:
            raise ValueError("The DD2 R7 import load order is incomplete.") from exc
        if positions != sorted(positions):
            raise ValueError("The DD2 R7 import load order is invalid.")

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
        return list(self.iter_jsonl(path))

    def iter_jsonl(self, path):
        if path not in self.names:
            raise ValueError(f"Required authority file is missing: {path}")
        with self.zip.open(path) as raw:
            with io.TextIOWrapper(raw, encoding="utf-8") as stream:
                for number, line in enumerate(stream, 1):
                    if not line.strip():
                        continue
                    try:
                        value = json.loads(line)
                    except json.JSONDecodeError as exc:
                        raise ValueError(
                            f"Invalid JSONL at {path}:{number}"
                        ) from exc
                    if not isinstance(value, dict):
                        raise ValueError(
                            f"Non-object JSONL record at {path}:{number}"
                        )
                    yield value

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
        return seen

    def _verify_package(self):
        manifest = self.package_manifest
        if manifest.get("release_id") != RELEASE_ID:
            raise ValueError("Unexpected DD2 package release ID.")
        if int(manifest.get("steam_build_id") or 0) != STEAM_BUILD_ID:
            raise ValueError("Unexpected DD2 package build ID.")
        if int(manifest.get("release_revision") or 0) != RELEASE_REVISION:
            raise ValueError("Unexpected DD2 package revision.")
        files = manifest.get("files") or []
        listed = self._verify_entries(files)
        if self.names != listed | {"manifest.json"}:
            raise ValueError("DD2 package paths do not exactly match its manifest.")
        if len(files) != int(manifest.get("file_count") or -1):
            raise ValueError("Unexpected DD2 package file count.")
        digest = _sha256_bytes(self.read("manifest.json"))
        if digest != MANIFEST_SHA256:
            raise ValueError("Unexpected DD2 manifest hash.")

    def _verify_identity(self):
        contracts = (
            "manifest.json", "release_readiness.json", "import_contract.json",
            "game_hub_integration.json", "security_acceptance.json",
        )
        for path in contracts:
            document = self.json(path)
            if document.get("release_id") != RELEASE_ID:
                raise ValueError(f"Unexpected release identity in {path}")
            if int(document.get("release_revision") or 0) != RELEASE_REVISION:
                raise ValueError(f"Unexpected release revision in {path}")
        if self.readiness.get("blocked"):
            raise ValueError("The DD2 authority declares release blockers.")

    def _verify_receipts(self):
        enhancement = self.json("evidence/enhancement_master_join.validation.json")
        if enhancement.get("complete") is not True:
            raise ValueError("The enhancement master join receipt is incomplete.")
        receipt = self.json("evidence/enemy_wiki_correction.validation.json")
        if receipt.get("complete") is not True:
            raise ValueError("The enemy-wiki correction receipt is incomplete.")
        if receipt.get("unresolved_public_family_requirements"):
            raise ValueError("A public enemy family failed the R5 coverage gate.")
        if receipt.get("unresolved_publishable_variant_core"):
            raise ValueError("A publishable enemy variant failed the R5 coverage gate.")
        map_acceptance = self.json(
            "evidence/maps/global_manual_placement_acceptance.json"
        )
        required_map_checks = {
            "enemy_index_refs_complete", "loot_index_refs_complete",
            "npc_index_refs_complete", "no_invalid_records",
            "no_publishable_low_confidence_regions",
            "single_exact_internal_map_exclusion",
            "spoiler_partition_complete", "stable_ids_unique",
        }
        checks = map_acceptance.get("checks") or {}
        if map_acceptance.get("passed") is not True or not all(
            checks.get(key) is True for key in required_map_checks
        ):
            raise ValueError("The R7 global map acceptance receipt is incomplete.")
        map_contract = self.json("contracts/map_platform_contract.json")
        if (
            map_contract.get("release_id") != RELEASE_ID
            or map_contract.get("game_id") != GAME_ID
            or int(map_contract.get("steam_build_id") or 0) != STEAM_BUILD_ID
            or map_contract.get("primary_coordinate_space")
            != "field_1_complete_map_8192"
        ):
            raise ValueError("The R7 map platform contract identity is invalid.")
        extension = self.json("evidence/pawn_tutorial_extension.validation.json")
        if extension.get("status") != "pass" or extension.get("promotion_allowed") is not True:
            raise ValueError("The Pawn/tutorial extension receipt is not releasable.")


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


def _humanize_identifier(value):
    value = str(value or "").strip().replace("_", " ")
    value = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", value)
    return " ".join(value.split()).capitalize()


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
    datasets = "datasets/"
    entities = {}
    relations = set()

    def add(record, entity_type, stable_id, fallback, public=True):
        value = _entity(record, entity_type, stable_id, fallback, public=public)
        key = value["stable_id"]
        if key in entities:
            raise ValueError(f"Duplicate active stable ID: {key}")
        entities[key] = value
        return key

    def relate(source, relation_type, target, payload=None, *, spoiler_hidden=False):
        if not source or not target or source == target:
            return
        relations.add((
            str(source)[:191], str(relation_type)[:64], str(target)[:191],
            1 if spoiler_hidden else 0, _canonical(payload or {}),
        ))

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
    unpublished_records = authority.json(
        datasets + "unpublished_items.json"
    ).get("items") or []
    all_item_records = dict(item_records)
    for row in unpublished_records:
        stable_id = f"dd2:item:{row.get('game_item_id')}"
        all_item_records[stable_id] = row
        add(
            row, "internal_item", stable_id,
            f"Internal item {row.get('game_item_id')}", public=False,
        )

    quests_doc = authority.json(datasets + "quests.json")
    quests = quests_doc.get("quests") or []
    quest_rows = {row["id"]: row for row in quests}
    public_quest_ids = {
        row["id"] for row in quests
        if row.get("publication_status") == "publishable"
    }
    for row in quests:
        log_entries = row.get("log_entries") or []
        summary = next((
            entry.get("en") for entry in log_entries[1:]
            if entry.get("en")
        ), "")
        value = {**row, "name": row.get("title"), "description": summary, "quest": {
            "recommended_level": row.get("recommended_level"),
            "exclusive": row.get("exclusive"),
        }}
        add(
            value, "quest", row.get("id"), f"Quest {row.get('quest_id')}",
            public=row.get("publication_status") == "publishable",
        )

    rewards = authority.json(datasets + "quest_rewards.json").get("rewards") or []
    quest_reward_edges = {
        (row["id"], reward_ref)
        for row in quests for reward_ref in row.get("reward_refs") or []
    }
    reward_quest_edges = {
        (quest_ref, row["id"])
        for row in rewards for quest_ref in row.get("quest_refs") or []
    }
    if quest_reward_edges != reward_quest_edges:
        raise ValueError("Quest and reward relationships are not reciprocal.")
    for row in rewards:
        linked_quests = [quest_rows[ref] for ref in row.get("quest_refs") or [] if ref in quest_rows]
        inherited_hidden = any(_spoiler_hidden(quest) for quest in linked_quests)
        linked_quest_names = [
            _name(quest, "") for quest in linked_quests if _name(quest, "")
        ]
        reward_name = (
            f"Rewards for {', '.join(linked_quest_names)}"
            if linked_quest_names else "Quest rewards"
        )
        value = {
            **row,
            "name": reward_name,
            "spoiler": {"hidden_by_default": inherited_hidden},
            "quest_reward": {
                "experience": row.get("experience"),
                "discipline": row.get("discipline"),
                "gold": row.get("gold"),
                "rift_crystals": row.get("rift_crystals"),
                "items": row.get("items") or [],
            },
        }
        add(
            value, "quest_reward", row.get("id"),
            reward_name,
            public=row.get("quest_join_status") == "resolved",
        )

    npcs = authority.json(datasets + "npcs.json").get("npcs") or []
    npc_rows = {row["id"]: row for row in npcs}
    public_npc_ids = {
        row["id"] for row in npcs
        if row.get("publication_status") == "publishable"
    }
    npc_ids = set(npc_rows)
    if any(
        ref not in npc_ids
        for row in quests for ref in row.get("npc_refs") or []
    ):
        raise ValueError("A quest references an unknown NPC.")
    for row in npcs:
        add(
            row, "npc", row.get("id"), f"NPC {row.get('character_id')}",
            public=row.get("publication_status") == "publishable",
        )

    schedules = []
    for row in authority.iter_jsonl(datasets + "npc_schedules.jsonl"):
        if row.get("npc_ref") not in npc_ids:
            raise ValueError("An NPC schedule references an unknown NPC.")
        schedules.append(row)
        npc = npc_rows.get(row.get("npc_ref")) or {}
        npc_name = _name(npc, f"NPC {row.get('npc_id')}")
        schedule_hidden = bool(
            (row.get("spoiler") or {}).get("hidden_by_default")
            or (npc.get("spoiler") or {}).get("relationships_hidden_by_default")
        )
        value = {
            **row, "name": f"{npc_name} schedule",
            "spoiler": {
                **(row.get("spoiler") or {}),
                "hidden_by_default": schedule_hidden,
            },
            "schedule": {
                key: row.get(key) for key in (
                    "layer", "start_week", "end_week", "start_day", "end_day",
                    "start_hour", "end_hour", "local_area_id", "local_area_symbol",
                    "ai_area_id", "ai_area_symbol", "key_location_id", "priority",
                    "decode_status",
                )
            },
        }
        add(
            value, "npc_schedule", row.get("id"), "NPC schedule",
            public=row.get("npc_ref") in public_npc_ids,
        )

    affinity = authority.json(datasets + "affinity.json")
    npc_affinity_id = add({
        "name": "NPC affinity",
        "description": "How conversations, gifts, quests, and actions change an NPC's affinity.",
        "affinity": {"kind": "npc", "actions_named": True},
    }, "affinity", "dd2:affinity:npc", "NPC affinity")
    pawn_affinity_id = add({
        "name": "Main Pawn affinity",
        "description": affinity.get("semantics"),
        "affinity": {"kind": "main_pawn", **(affinity.get("main_pawn") or {})},
    }, "affinity", "dd2:affinity:main_pawn", "Main Pawn affinity")
    for row in affinity.get("npc_affinity_actions") or []:
        value = {
            **row,
            "name": _humanize_identifier(row.get("engine_name"))
            or f"NPC affinity action {row.get('action_id')}",
            "affinity": {"kind": "npc_action", **row},
        }
        stable_id = add(value, "affinity_action", row.get("id"), "NPC affinity action")
        relate(npc_affinity_id, "has_action", stable_id)
    for row in (affinity.get("main_pawn") or {}).get("actions") or []:
        action_name = (
            _humanize_identifier(row.get("player_facing_name"))
            if row.get("player_facing_name")
            else f"Main Pawn action {str(row.get('engine_name') or '').replace('_', ' ')}"
        )
        value = {
            **row,
            "name": action_name,
            "affinity": {"kind": "main_pawn_action", **row},
        }
        stable_id = add(value, "affinity_action", row.get("id"), "Main Pawn affinity action")
        relate(pawn_affinity_id, "has_action", stable_id)
    for equipment in (affinity.get("main_pawn") or {}).get("special_equipment") or []:
        if equipment.get("item_ref") not in all_item_records:
            raise ValueError("Affinity equipment references an unknown item.")
        relate(pawn_affinity_id, "uses_equipment", equipment.get("item_ref"), equipment)

    tutorials = authority.json(datasets + "tutorials.json").get("tutorials") or []
    for row in tutorials:
        pages = row.get("pages") or []
        first_page = next(
            (
                (page.get("text") or {}).get("en")
                for page in pages if (page.get("text") or {}).get("en")
            ),
            "",
        )
        value = {
            **row,
            "name": row.get("title"),
            "description": first_page,
            "tutorial": {
                "category": row.get("category"),
                "opened_by_default": row.get("opened_by_default"),
                "notice_only": row.get("notice_only"),
                "pages": pages,
                "trigger": row.get("trigger") or {},
            },
        }
        add(
            value, "tutorial", row.get("id"),
            f"Tutorial {row.get('tutorial_id')}",
            public=row.get("publication_status") == "publishable",
        )

    loading_tips = authority.json(datasets + "loading_tips.json").get("tips") or []
    for row in loading_tips:
        message = row.get("message") or {}
        order = int(row.get("order_in_engine_catalog") or 0) + 1
        add(
            {
                **row,
                "name": f"Loading tip {order}",
                "description": message.get("en"),
                "loading_tip": {
                    "message": message,
                    "availability": row.get("availability") or {},
                    "order": order,
                },
            },
            "loading_tip", row.get("id"), f"Loading tip {order}",
            public=row.get("publication_status") == "publishable",
        )

    inclinations = authority.json(
        datasets + "pawn_inclinations.json"
    ).get("inclinations") or []
    for row in inclinations:
        add(
            {
                **row,
                "name": row.get("name"),
                "description": row.get("description"),
                "pawn_inclination": {
                    "personality_id": row.get("personality_id"),
                    "short_description": row.get("short_description"),
                    "behavior_weights": row.get("behavior_weights_by_personality_id") or {},
                },
            },
            "pawn_inclination", row.get("id"), "Pawn inclination",
            public=row.get("publication_status") == "publishable",
        )

    specializations = authority.json(
        datasets + "pawn_specializations.json"
    ).get("specializations") or []
    for row in specializations:
        add(
            {
                **row,
                "name": row.get("name"),
                "description": row.get("description"),
                "pawn_specialization": {
                    "specialization_id": row.get("specialization_id"),
                    "effect_messages": row.get("effect_messages") or [],
                },
            },
            "pawn_specialization", row.get("id"), "Pawn specialization",
            public=row.get("publication_status") == "publishable",
        )

    pawn_generation_rules = authority.json(
        datasets + "pawn_generation_rules.json"
    ).get("rule_sets") or []
    for row in pawn_generation_rules:
        add(
            {**row, "name": _humanize_identifier(row.get("name") or row.get("id"))},
            "pawn_generation_rule", row.get("id"), "Pawn generation rule",
            public=False,
        )
    pawn_runtime_catalogs = authority.json(
        datasets + "pawn_runtime_rules.json"
    ).get("catalogs") or []
    for row in pawn_runtime_catalogs:
        add(
            {**row, "name": _humanize_identifier(row.get("name"))},
            "pawn_runtime_catalog", row.get("id"), "Pawn runtime catalog",
            public=False,
        )

    badge_icons = authority.json(datasets + "pawn_badge_icons.json").get("icons") or []
    for row in badge_icons:
        add(
            {**row, "name": f"Pawn badge icon {row.get('pattern_index')}"},
            "asset", row.get("sprite_id"), "Pawn badge icon", public=False,
        )
    badges = authority.json(datasets + "pawn_badges.json").get("badges") or []
    for row in badges:
        stable_id = add(
            {**row, "badge": {
                "required_count": row.get("required_count"),
                "active_master_record": row.get("active_master_record"),
            }},
            "pawn_badge", row.get("id"), f"Pawn badge {row.get('badge_index')}",
            public=bool(
                row.get("active_master_record")
                and row.get("publication_status") == "publishable"
            ),
        )
        icon_ref = (row.get("icon") or {}).get("sprite_id")
        if icon_ref and icon_ref not in {icon["sprite_id"] for icon in badge_icons}:
            raise ValueError("A Pawn badge references an unknown icon.")
        if icon_ref:
            relate(stable_id, "uses_icon", icon_ref)

    merchants_doc = authority.json(datasets + "merchants.json")
    for row in merchants_doc.get("merchants") or []:
        if row.get("publication_status") != "publishable":
            raise ValueError("The public merchant collection contains a non-public row.")
        if any(ref not in npc_ids for ref in row.get("npc_refs") or []):
            raise ValueError("A merchant references an unknown NPC.")
        for stock in row.get("inventory") or []:
            if stock.get("item_ref") not in all_item_records:
                raise ValueError("Merchant stock references an unknown item.")
            if stock.get("quest_ref") and stock["quest_ref"] not in quest_rows:
                raise ValueError("Merchant stock references an unknown quest.")
        names = row.get("merchant_names") or []
        name = next((entry.get("en") for entry in names if entry.get("en")), None)
        inventory = []
        for stock in row.get("inventory") or []:
            item = all_item_records.get(stock.get("item_ref")) or {}
            quest = quest_rows.get(stock.get("quest_ref")) or {}
            inventory.append({
                **stock,
                "item_label": _name(item, "Unavailable item"),
                "quest_label": quest.get("title"),
            })
        value = {**row, "name": name, "merchant": {
            "facility_types": row.get("facility_types") or [],
            "affinity_price_rates": row.get("affinity_price_rates") or {},
            "buyback_rate_percent": row.get("buyback_rate_percent"),
            "inventory": inventory,
            "sell_rules": row.get("sell_rules") or {},
        }}
        add(
            value, "merchant", row.get("id"), f"Merchant {row.get('shop_id')}",
            public=row.get("publication_status") == "publishable",
        )
    for row in merchants_doc.get("internal_shop_tables") or []:
        if row.get("publication_status") == "publishable":
            raise ValueError("An internal shop table is incorrectly publishable.")
        add(
            {**row, "name": f"Internal shop table {row.get('shop_id')}"},
            "internal_shop_table", row.get("id"), "Internal shop table",
            public=False,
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
    variant_ids = set()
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
        variant_ids.add(entity_id)
        add(
            enriched, "enemy_variant", entity_id, "Enemy variant",
            public=False,
        )

    variant_family_ids = {}
    for row in authority.json(datasets + "enemy_families.json").get("families") or []:
        family_id = row.get("family_id")
        if not family_id:
            raise ValueError("An enemy family is missing its stable ID.")
        family_variants = row.get("variant_ids") or []
        if not family_variants or any(value not in variant_ids for value in family_variants):
            raise ValueError(f"Enemy family variants are incomplete: {family_id}")
        readiness = row.get("readiness") or {}
        required = (
            "hp", "defenses", "element_masks", "status_scope_audited",
            "locations", "drop_scope_audited",
        )
        publication_candidate = row.get("publication_status") == "publishable"
        if publication_candidate and not all(readiness.get(key) is True for key in required):
            raise ValueError(f"Enemy family failed the R5 publication gate: {family_id}")
        publishable = bool(publication_candidate and row.get("safe_public_name"))
        add(row, "enemy", family_id, "Enemy family", public=publishable)
        for variant_id in family_variants:
            variant_family_ids[variant_id] = family_id
            relate(family_id, "has_variant", variant_id)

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
        encounter_model = str(
            ((row.get("locations") or {}).get("encounter_model") or "")
        )
        add(
            enriched, "boss", stable_id, "Boss",
            public=encounter_model != "internal_status_holder_variant",
        )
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

    progression = authority.json("formulas/player_stat_progression.json")
    for row in progression.get("level_increments") or []:
        stable_id = f"dd2:level-increment:{int(row.get('level') or 0)}"
        add(row, "level_increment", stable_id, "Level increment", public=False)

    for name in (
        "player_stat_progression", "player_stat_formula", "combat_formula",
    ):
        row = authority.json(f"formulas/{name}.json")
        add(row, "formula", f"dd2:formula:{name}", name, public=False)
    calculation_scope = authority.json("calculation_scope.json")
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

    for row in quests:
        hidden = _spoiler_hidden(row)
        for target in row.get("npc_refs") or []:
            relate(row["id"], "involves_npc", target, spoiler_hidden=hidden)
        for target in row.get("predecessor_refs") or []:
            relate(row["id"], "follows_quest", target, spoiler_hidden=hidden)
        for quest_id in row.get("relation_quest_ids") or []:
            relate(
                row["id"], "related_quest", f"dd2:quest:{quest_id}",
                spoiler_hidden=hidden,
            )
        for target in row.get("reward_refs") or []:
            relate(row["id"], "awards", target, spoiler_hidden=hidden)
    for row in rewards:
        hidden = bool((json.loads(entities[row["id"]]["payload_json"]).get("spoiler") or {}).get("hidden_by_default"))
        for target in row.get("quest_refs") or []:
            relate(row["id"], "reward_for", target, spoiler_hidden=hidden)
        for item in row.get("items") or []:
            relate(
                row["id"], "includes_item", item.get("item_ref"), item,
                spoiler_hidden=hidden,
            )
    for row in npcs:
        hidden = bool((row.get("spoiler") or {}).get("relationships_hidden_by_default"))
        for target in row.get("schedule_refs") or []:
            relate(row["id"], "has_schedule", target, spoiler_hidden=hidden)
    for row in schedules:
        npc = npc_rows.get(row.get("npc_ref")) or {}
        hidden = bool(
            (row.get("spoiler") or {}).get("hidden_by_default")
            or (npc.get("spoiler") or {}).get("relationships_hidden_by_default")
        )
        relate(
            row["id"], "schedule_for", row.get("npc_ref"),
            spoiler_hidden=hidden,
        )
    for row in merchants_doc.get("merchants") or []:
        for target in row.get("npc_refs") or []:
            relate(row["id"], "operated_by", target)
        for stock in row.get("inventory") or []:
            hidden = bool((stock.get("spoiler") or {}).get("hidden_by_default"))
            relate(
                row["id"], "stocks_item", stock.get("item_ref"), stock,
                spoiler_hidden=hidden,
            )
            if stock.get("quest_ref"):
                relate(
                    row["id"], "stock_unlocked_by", stock["quest_ref"], stock,
                    spoiler_hidden=hidden,
                )
    quest_ids_by_number = {
        int(row.get("quest_id")): row["id"]
        for row in quests if row.get("quest_id") is not None
    }
    for row in tutorials:
        hidden = _spoiler_hidden(row)
        for trigger in (row.get("trigger") or {}).get("references") or []:
            quest_ref = quest_ids_by_number.get(trigger.get("quest_id"))
            if quest_ref:
                relate(
                    row["id"], "triggered_during_quest", quest_ref, trigger,
                    spoiler_hidden=hidden,
                )
    for row in loading_tips:
        hidden = _spoiler_hidden(row)
        availability = row.get("availability") or {}
        for field, relation_type in (
            ("open_quest_id", "available_after_quest"),
            ("close_quest_id", "unavailable_after_quest"),
        ):
            quest_ref = quest_ids_by_number.get(availability.get(field))
            if quest_ref:
                relate(
                    row["id"], relation_type, quest_ref, availability,
                    spoiler_hidden=hidden,
                )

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
        target for source, relation_type, target, _hidden, _payload in relations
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
        (target, f"inverse_{relation_type}"[:64], source, hidden, payload)
        for source, relation_type, target, hidden, payload in relations
    )
    grouped_relations = defaultdict(list)
    for source, relation_type, target, hidden, payload in reciprocal:
        grouped_relations[(source, relation_type, target)].append((hidden, payload))
    reciprocal = {
        (
            source,
            relation_type,
            target,
            1 if any(hidden for hidden, _payload in values) else 0,
            _canonical(
                json.loads(values[0][1]) if len(values) == 1
                else {"edges": [
                    json.loads(payload) for _hidden, payload in sorted(values)
                ]}
            ),
        )
        for (source, relation_type, target), values in grouped_relations.items()
    }

    counts = defaultdict(int)
    public_counts = defaultdict(int)
    for value in entities.values():
        counts[value["entity_type"]] += 1
        if value["is_public"]:
            public_counts[value["entity_type"]] += 1
    for key, expected in EXPECTED_COUNTS.items():
        if counts[key] != expected:
            raise ValueError(f"Unexpected {key} count: {counts[key]} != {expected}")
    for key, expected in EXPECTED_PUBLIC_COUNTS.items():
        if public_counts[key] != expected:
            raise ValueError(
                f"Unexpected public {key} count: {public_counts[key]} != {expected}"
            )

    icons = authority.json(datasets + "icon_manifest.json").get("icons") or []
    pawn_badge_icons = {
        str(row.get("sprite_id") or ""): row
        for row in authority.json(
            datasets + "pawn_badge_icons.json"
        ).get("icons") or []
    }
    assets = []
    for icon in icons:
        relative = str(icon.get("site_asset_path") or "")
        source_path = relative
        mime = mimetypes.guess_type(relative)[0] or ""
        badge_icon = pawn_badge_icons.get(str(icon.get("sprite_id") or ""))
        usable = icon.get("asset_status") == "usable" or bool(
            badge_icon
            and badge_icon.get("site_asset_path") == icon.get("site_asset_path")
            and badge_icon.get("sha256") == icon.get("sha256")
        )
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

    map_contract = authority.json("contracts/map_platform_contract.json")
    canvas = map_contract.get("canvas") or {}
    if canvas != {
        "height": 8192, "pixel_x": "world_x + 4096",
        "pixel_y": "world_z + 4096", "width": 8192,
        "world_min_x": -4096, "world_min_z": -4096,
    }:
        raise ValueError("Unexpected DD2 full-map coordinate transform.")
    manifest_files = {
        row["path"]: row for row in authority.manifest.get("files") or []
    }
    map_layers = []
    for content_scope, archive_path in (map_contract.get("canvases") or {}).items():
        entry = manifest_files.get(archive_path)
        if not entry or archive_path not in authority.names:
            raise ValueError(f"Missing map canvas: {archive_path}")
        stable_id = f"dd2:map_asset:{content_scope}"
        assets.append({
            "stable_id": stable_id,
            "relative_path": archive_path,
            "sha256": entry["sha256"],
            "mime_type": "image/png",
            "byte_count": int(entry["bytes"]),
            "width": 8192,
            "height": 8192,
            "is_usable": 1,
            "source_archive_path": archive_path,
        })
        map_layers.append({
            "layer_id": f"{content_scope}_complete_map",
            "content_scope": content_scope,
            "asset_stable_id": stable_id,
            "width": 8192,
            "height": 8192,
            "payload_json": _canonical({
                "coordinate_space": map_contract["primary_coordinate_space"],
                "transform": canvas,
                "source_path": archive_path,
                "sha256": entry["sha256"],
            }),
        })

    map_regions = []
    region_doc = authority.json(datasets + "maps/player_facing_regions.json")
    spatial_labels = {
        str(value.get("canonical_label") or "").casefold()
        for value in entities.values()
        if value.get("entity_type") in {"area", "location"}
    }
    settlement_labels = {"lorade castletown", "norgandian settlement"}
    for row in region_doc.get("regions") or []:
        name = (row.get("name") or {}).get("en") or row.get("id")
        scopes = row.get("content_scopes") or ["base"]
        stable_id = str(row.get("id") or "")[:191]
        content_scope = str(scopes[0])[:64]
        is_public = row.get("publication_status") == "publishable"
        map_regions.append({
            "stable_id": stable_id,
            "canonical_label": str(name)[:255],
            "content_scope": content_scope,
            "is_public": 1 if is_public else 0,
            "payload_json": _canonical(row),
        })
        label_key = str(name).casefold()
        if (
            is_public and stable_id not in entities
            and label_key not in spatial_labels
        ):
            add(
                {**row, "content_scope": content_scope},
                "location" if label_key in settlement_labels else "area",
                stable_id, str(name), public=True,
            )
            spatial_labels.add(label_key)
    if len(map_regions) != int(region_doc.get("count") or -1):
        raise ValueError("Unexpected DD2 player-facing region count.")

    local_layer_doc = authority.json(datasets + "maps/local_map_layers.json")
    map_local_layers = []
    for row in local_layer_doc.get("layers") or []:
        map_local_layers.append({
            "stable_id": str(row.get("id") or "")[:191],
            "location_stable_id": str(row.get("location_ref") or "")[:191],
            "content_scope": str(row.get("content_scope") or "base")[:64],
            "floor_number": int(row.get("floor") or 0),
            "is_dungeon": 1 if row.get("is_dungeon") else 0,
            "payload_json": _canonical(row),
        })
    if len(map_local_layers) != int(local_layer_doc.get("count") or -1):
        raise ValueError("Unexpected DD2 local map layer count.")

    enemy_index = authority.json(datasets + "maps/enemy_placements.json")
    npc_index = authority.json(datasets + "maps/npc_placements.json")
    loot_index = authority.json(datasets + "maps/location_loot.json")
    enemy_refs = {
        placement["placement_ref"]
        for group in enemy_index.get("enemies") or []
        for placement in group.get("placements") or []
    }
    npc_refs = {
        placement["placement_ref"]
        for group in npc_index.get("npcs") or []
        for placement in group.get("placements") or []
    }
    loot_refs = {
        placement["placement_ref"]
        for placement in loot_index.get("placements") or []
    }
    expected_index_counts = {
        "enemy": int(authority.readiness["counts"]["global_enemy_placements"]),
        "npc": int(authority.readiness["counts"]["global_npc_placements"]),
        "loot": int(authority.readiness["counts"]["global_loot_placements"]),
    }
    if {"enemy": len(enemy_refs), "npc": len(npc_refs), "loot": len(loot_refs)} != expected_index_counts:
        raise ValueError("A DD2 map entity index count is incomplete.")

    map_placements = []
    map_placement_refs = []
    placement_entity_refs = {}
    placement_has_treasure = {}
    map_kind_counts = defaultdict(int)
    for row in authority.iter_jsonl(datasets + "maps/manual_placements.jsonl"):
        world = row.get("world") or {}
        pixel = row.get("full_map_pixel") or {}
        try:
            pixel_x, pixel_y = float(pixel["x"]), float(pixel["y"])
            world_x, world_y, world_z = (
                float(world["x"]), float(world["y"]), float(world["z"]),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"Invalid map coordinate: {row.get('id')}") from exc
        if (
            pixel.get("status") != "inside"
            or not math.isclose(pixel_x, world_x + 4096, abs_tol=1e-9)
            or not math.isclose(pixel_y, world_z + 4096, abs_tol=1e-9)
            or not (0 <= pixel_x <= 8192 and 0 <= pixel_y <= 8192)
        ):
            raise ValueError(f"Map transform mismatch: {row.get('id')}")
        identity = row.get("identity") or {}
        regions = row.get("region_refs") or []
        locations = row.get("location_refs") or []
        item_refs = sorted({
            str(reward.get("item_ref") or "")
            for reward in ((row.get("treasure") or {}).get("rewards") or [])
            if reward.get("publication_status") == "published"
            and reward.get("item_ref")
        })
        public = row.get("map_publication_status") == "publishable"
        kind = str(row.get("placement_kind") or identity.get("kind") or "other")
        map_kind_counts[kind] += 1
        map_placements.append({
            "stable_id": str(row.get("id") or "")[:191],
            "entity_stable_id": str(identity.get("entity_ref") or "")[:191] or None,
            "placement_kind": kind[:64],
            "content_scope": str(row.get("content_scope") or "base")[:64],
            "pixel_x": pixel_x, "pixel_y": pixel_y,
            "world_x": world_x, "world_y": world_y, "world_z": world_z,
            "primary_region_id": str(regions[0])[:191] if regions else None,
            "primary_location_id": str(locations[0])[:191] if locations else None,
            "has_loot": 1 if row.get("id") in loot_refs else 0,
            "has_quest_condition": 1 if row.get("quest_conditions") else 0,
            "spoiler_hidden": 1 if (row.get("spoiler") or {}).get("reveal") == "hide" else 0,
            "is_public": 1 if public else 0,
            "payload_json": _canonical(row),
        })
        placement_entity_refs[str(row.get("id") or "")] = str(
            identity.get("entity_ref") or ""
        )
        placement_has_treasure[str(row.get("id") or "")] = bool(
            (row.get("treasure") or {}).get("rewards")
        )
        map_placement_refs.extend(
            {"placement_stable_id": str(row.get("id") or "")[:191],
             "ref_type": ref_type, "ref_stable_id": str(ref)[:191]}
            for ref_type, refs in (
                ("region", regions), ("location", locations),
                ("item", item_refs),
            )
            for ref in refs
        )
    expected_map_count = int(authority.readiness["counts"]["global_manual_placements"])
    if len(map_placements) != expected_map_count:
        raise ValueError("Unexpected DD2 global placement count.")
    if sum(1 for row in map_placements if not row["is_public"]) != 1:
        raise ValueError("Unexpected DD2 internal map exclusion count.")
    placement_ids = {row["stable_id"] for row in map_placements}
    if not (enemy_refs | npc_refs | loot_refs) <= placement_ids:
        raise ValueError("A DD2 map index references a missing canonical placement.")
    for key, groups in (("enemies", enemy_index), ("npcs", npc_index)):
        for group in groups.get(key) or []:
            expected_entity = str(group.get("entity_ref") or "")
            if any(
                placement_entity_refs.get(row.get("placement_ref"))
                != expected_entity
                for row in group.get("placements") or []
            ):
                raise ValueError(f"A DD2 {key} map index has an incorrect entity join.")
    if any(not placement_has_treasure.get(stable_id) for stable_id in loot_refs):
        raise ValueError("A DD2 loot index has an incorrect treasure join.")

    # A named family referenced by a public map placement must have a public
    # canonical page. The authority's older source-record-only gate otherwise
    # leaves exact extracted map enemies with nowhere correct to link.
    public_map_enemy_ids = {
        str(row.get("entity_stable_id") or "")
        for row in map_placements
        if row["is_public"] and row["placement_kind"] == "enemy"
    }
    for variant_id in public_map_enemy_ids:
        family_id = variant_family_ids.get(variant_id)
        family = entities.get(family_id)
        if not family:
            continue
        label = str(family.get("canonical_label") or "").strip()
        if not label or label.casefold() in {"enemy", "enemy family", "enemy variant"}:
            continue
        family["is_public"] = 1
        family["spoiler_hidden"] = 0
        family["safe_label"] = label[:255]
        family["search_text"] = " ".join(
            value for value in (family.get("search_text"), label) if value
        )[:8000]

    return {
        "entities": list(entities.values()),
        "relations": sorted(reciprocal),
        "assets": assets,
        "map_layers": map_layers,
        "map_regions": map_regions,
        "map_local_layers": map_local_layers,
        "map_placements": map_placements,
        "map_placement_refs": map_placement_refs,
        "map_kind_counts": dict(map_kind_counts),
        "counts": dict(counts),
        "excluded_source_records": excluded,
    }


def _stage_assets(plan, asset_root, authority):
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
        if "content" in asset:
            target.write_bytes(asset["content"])
        else:
            source_path = asset.get("source_archive_path")
            if not source_path or source_path not in authority.names:
                raise ValueError("Map asset source is missing from the authority.")
            digest = hashlib.sha256()
            byte_count = 0
            with authority.zip.open(source_path) as source, target.open("wb") as output:
                for chunk in iter(lambda: source.read(1024 * 1024), b""):
                    output.write(chunk)
                    digest.update(chunk)
                    byte_count += len(chunk)
            if byte_count != asset["byte_count"] or digest.hexdigest() != asset["sha256"]:
                raise ValueError(f"Staged map asset failed verification: {source_path}")
    _generate_map_derivatives(plan, staging)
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


def _generate_map_derivatives(plan, staging):
    """Create deterministic delivery copies without altering authority PNGs."""
    from PIL import Image

    source_assets = [
        row for row in list(plan["assets"])
        if str(row.get("stable_id") or "").startswith("dd2:map_asset:")
        and row.get("mime_type") == "image/png"
    ]
    for asset in source_assets:
        source = staging / asset["relative_path"]
        scope = asset["stable_id"].removeprefix("dd2:map_asset:")
        with Image.open(source) as image:
            image.load()
            for suffix, mime, size, quality in (
                ("webp", "image/webp", 4096, 82),
                ("avif", "image/avif", 4096, 72),
                ("thumbnail", "image/webp", 1024, 78),
            ):
                copy = image.copy()
                copy.thumbnail((size, size), Image.Resampling.LANCZOS)
                extension = "avif" if mime == "image/avif" else "webp"
                relative = f"media/maps/optimized/{scope}_{suffix}.{extension}"
                target = staging / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                save_format = "AVIF" if mime == "image/avif" else "WEBP"
                copy.save(target, save_format, quality=quality, method=6)
                copy.close()
                plan["assets"].append({
                    "stable_id": f"dd2:map_asset:{scope}:{suffix}",
                    "relative_path": relative,
                    "sha256": _sha256_file(target),
                    "mime_type": mime,
                    "byte_count": target.stat().st_size,
                    "width": size,
                    "height": size,
                    "is_usable": 1,
                })


def _enemy_completeness(entities):
    """Summarize every imported enemy variant without treating gaps as zeroes."""
    variants = [
        value for value in entities
        if value.get("entity_type") == "enemy_variant"
    ]
    families = [
        value for value in entities
        if value.get("entity_type") == "enemy" and value.get("is_public")
    ]
    fields = {
        "hp": "hp", "defenses": "defenses", "elements": "element_masks",
    }
    missing = {key: [] for key in fields}
    for value in variants:
        payload = value.get("payload") or {}
        if not payload and value.get("payload_json"):
            try:
                payload = json.loads(value["payload_json"])
            except (TypeError, ValueError, json.JSONDecodeError):
                payload = {}
        readiness = payload.get("matchup_readiness") or {}
        for public_key, source_key in fields.items():
            ready = bool(readiness.get(source_key))
            if not ready:
                missing[public_key].append(value.get("stable_id"))
    family_fields = {
        "hp": "hp", "defenses": "defenses", "elements": "element_masks",
        "status_scope": "status_scope_audited", "locations": "locations",
        "drop_scope": "drop_scope_audited",
    }
    missing_families = {key: [] for key in family_fields}
    for value in families:
        payload = json.loads(value.get("payload_json") or "{}")
        readiness = payload.get("readiness") or {}
        for public_key, source_key in family_fields.items():
            if readiness.get(source_key) is not True:
                missing_families[public_key].append(value.get("stable_id"))
    return {
        "variant_count": len(variants),
        "public_family_count": len(families),
        "ready_variant_counts": {
            key: len(variants) - len(stable_ids)
            for key, stable_ids in missing.items()
        },
        "missing_variant_ids": {
            key: sorted(stable_id for stable_id in stable_ids if stable_id)
            for key, stable_ids in missing.items()
        },
        "ready_family_counts": {
            key: len(families) - len(stable_ids)
            for key, stable_ids in missing_families.items()
        },
        "missing_family_ids": {
            key: sorted(stable_id for stable_id in stable_ids if stable_id)
            for key, stable_ids in missing_families.items()
        },
    }


def import_authority(archive_path, asset_root, *, activate=False, dry_run=False):
    authority = DD2Authority(archive_path)
    try:
        plan = build_import_plan(authority)
        receipt = {
            "schema_version": "questlog.dd2-import-receipt.v7",
            "release_id": RELEASE_ID,
            "game_id": GAME_ID,
            "steam_build_id": STEAM_BUILD_ID,
            "manifest_sha256": MANIFEST_SHA256,
            "archive_sha256": authority.archive_sha256,
            "entity_counts": plan["counts"],
            "relation_count": len(plan["relations"]),
            "source_asset_count": len(plan["assets"]),
            "asset_count": len(plan["assets"]) + 6,
            "generated_map_derivative_count": 6,
            "map_layer_count": len(plan["map_layers"]),
            "map_region_count": len(plan["map_regions"]),
            "map_local_layer_count": len(plan["map_local_layers"]),
            "map_placement_count": len(plan["map_placements"]),
            "map_placement_ref_count": len(plan["map_placement_refs"]),
            "map_kind_counts": plan["map_kind_counts"],
            "excluded_enhancement_ids": [1014, 2008],
            "enemy_completeness": _enemy_completeness(plan["entities"]),
            "activated": bool(activate),
            "dry_run": bool(dry_run),
            "timestamp": int(time.time()),
        }
        if dry_run:
            return receipt
        release_root = _stage_assets(plan, asset_root, authority)
        receipt["asset_count"] = len(plan["assets"])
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
                # The authority is immutable, but the site's derived backlink
                # indexes may gain a new exact projection. Reconcile those
                # rows on an idempotent import so an already-active release
                # can expose new map-backed item/location relationships
                # without duplicating or replacing the authority itself.
                ref_sql = text("""
                    INSERT IGNORE INTO sl_wiki_map_placement_refs
                        (release_row_id, placement_stable_id, ref_type,
                         ref_stable_id)
                    VALUES
                        (:release_row_id, :placement_stable_id, :ref_type,
                         :ref_stable_id)
                """)
                for start in range(0, len(plan["map_placement_refs"]), 2000):
                    connection.execute(ref_sql, [
                        {**row, "release_row_id": existing["id"]}
                        for row in plan["map_placement_refs"][start:start + 2000]
                    ])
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
                receipt["map_backlinks_reconciled"] = True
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
                "release_id": RELEASE_ID, "schema_version": "7r7",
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
                "relation": relation, "target": target,
                "spoiler_hidden": spoiler_hidden, "payload": payload,
            } for source, relation, target, spoiler_hidden, payload in plan["relations"]]
            if relation_rows:
                connection.execute(text("""
                    INSERT INTO sl_wiki_relations
                        (release_row_id, source_stable_id, relation_type,
                         target_stable_id, spoiler_hidden, payload_json)
                    VALUES (:release_row_id, :source, :relation, :target,
                            :spoiler_hidden, :payload)
                """), relation_rows)
            asset_rows = [{
                **{key: value for key, value in row.items()
                   if key not in {"content", "source_archive_path"}},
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
            connection.execute(text("""
                INSERT INTO sl_wiki_map_layers
                    (release_row_id, layer_id, content_scope, asset_stable_id,
                     width, height, payload_json)
                VALUES
                    (:release_row_id, :layer_id, :content_scope,
                     :asset_stable_id, :width, :height, :payload_json)
            """), [
                {**row, "release_row_id": release_row_id}
                for row in plan["map_layers"]
            ])
            connection.execute(text("""
                INSERT INTO sl_wiki_map_regions
                    (release_row_id, stable_id, canonical_label, content_scope,
                     is_public, payload_json)
                VALUES
                    (:release_row_id, :stable_id, :canonical_label,
                     :content_scope, :is_public, :payload_json)
            """), [
                {**row, "release_row_id": release_row_id}
                for row in plan["map_regions"]
            ])
            connection.execute(text("""
                INSERT INTO sl_wiki_map_local_layers
                    (release_row_id, stable_id, location_stable_id,
                     content_scope, floor_number, is_dungeon, payload_json)
                VALUES
                    (:release_row_id, :stable_id, :location_stable_id,
                     :content_scope, :floor_number, :is_dungeon, :payload_json)
            """), [
                {**row, "release_row_id": release_row_id}
                for row in plan["map_local_layers"]
            ])
            placement_sql = text("""
                INSERT INTO sl_wiki_map_placements
                    (release_row_id, stable_id, entity_stable_id,
                     placement_kind, content_scope, pixel_x, pixel_y,
                     world_x, world_y, world_z, primary_region_id,
                     primary_location_id, has_loot, has_quest_condition,
                     spoiler_hidden, is_public,
                     payload_json)
                VALUES
                    (:release_row_id, :stable_id, :entity_stable_id,
                     :placement_kind, :content_scope, :pixel_x, :pixel_y,
                     :world_x, :world_y, :world_z, :primary_region_id,
                     :primary_location_id, :has_loot, :has_quest_condition,
                     :spoiler_hidden, :is_public,
                     :payload_json)
            """)
            for start in range(0, len(plan["map_placements"]), 1000):
                connection.execute(placement_sql, [
                    {**row, "release_row_id": release_row_id}
                    for row in plan["map_placements"][start:start + 1000]
                ])
            ref_sql = text("""
                INSERT INTO sl_wiki_map_placement_refs
                    (release_row_id, placement_stable_id, ref_type,
                     ref_stable_id)
                VALUES
                    (:release_row_id, :placement_stable_id, :ref_type,
                     :ref_stable_id)
            """)
            for start in range(0, len(plan["map_placement_refs"]), 2000):
                connection.execute(ref_sql, [
                    {**row, "release_row_id": release_row_id}
                    for row in plan["map_placement_refs"][start:start + 2000]
                ])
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
