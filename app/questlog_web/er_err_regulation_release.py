"""Validated, regulation-only ER/ERR release access.

This release is deliberately independent from ``er_err_site_release``.  The
regulation handoff does not contain maps, icons, events, or localization and
must never replace those verified assets.
"""

from __future__ import annotations

from functools import lru_cache
import hashlib
import io
import json
from pathlib import Path
from copy import deepcopy
import zipfile


ARCHIVE_SHA256 = "cb551e3db0c0170bbea530f1b9483f9a1c4a20ad689f283f17cd503c3e3e025f"
RELEASE_ID = "er-1.17.3-err-2.3.7.1-regulation-v1"
BASELINE_VERSIONS = {"er": "1.17.3", "err": "2.3.7.1"}
VERSIONS = {"er": "1.17.3", "err": "2.3.10.1"}
CATEGORIES = frozenset({
    "armor", "ash_of_war", "atk_npc", "atk_pc",
    "attack_element_correct", "behavior", "behavior_pc", "bullet",
    "bullet_create_limit", "calc_correct_graph", "class",
    "enemy_item_lot", "final_damage_rate", "goods", "magic",
    "map_default_info", "npc", "play_region", "player_common",
    "reinforce_protector", "reinforce_weapon", "shop", "sp_effect",
    "sp_effect_vfx", "sword_arts", "talisman", "toughness", "weapon",
})

_ROOT = Path(__file__).resolve().parents[1] / "runtime_data" / "er_err_regulation"
_BOSS_HANDOFF_PATH = (
    Path(__file__).resolve().parent / "data" / "er_err_boss_handoff_v1.json"
)
_BOSS_HANDOFF_SHA256 = (
    "0d7dade8d7aff080e399ef387230746777a00948f4d55157c04fbd1a517a208f"
)
_BOSS_MISSING_V2_RECEIPT_PATH = (
    Path(__file__).resolve().parent
    / "data"
    / "er_err_boss_missing_v2_receipt.json"
)
_BOSS_MISSING_V2_RECEIPT_SHA256 = (
    "25303a62e5748c1e8653fbaa778218f6e97d396200a0fd0e1df501c5b905d389"
)
_BOSS_MISSING_V2_ARCHIVE_PATH = (
    Path(__file__).resolve().parent
    / "data"
    / "questlog_er_err_boss_missing_v2.zip"
)
_BOSS_MISSING_V2_ARCHIVE_SHA256 = (
    "4b1528bee7d61ee5d315618f1e0ab449927961626e477b3d01c0722ba42dbb37"
)
_BOSS_MISSING_V2_PREFIX = "questlog_er_err_boss_missing_v2/"
_ITEM_RECORD_PATCHES_PATH = (
    Path(__file__).resolve().parent
    / "data"
    / "er_err_item_record_patches_v1.json"
)
_ITEM_RECORD_PATCHES_SHA256 = (
    "07effc71452405169de38f09fd5de6a1aa462270e30fcbe26b6fd1b8d08907d7"
)


def release_root() -> Path:
    return _ROOT / "releases" / RELEASE_ID


@lru_cache(maxsize=1)
def release_manifest() -> dict:
    active = json.loads((_ROOT / "active.json").read_text(encoding="utf-8"))
    if active.get("release_id") != RELEASE_ID:
        raise RuntimeError("Unexpected active ER/ERR regulation release")
    payload = json.loads((release_root() / "release.json").read_text(encoding="utf-8"))
    if (
        payload.get("release_id") != RELEASE_ID
        or payload.get("archive_sha256") != ARCHIVE_SHA256
        or payload.get("versions") != BASELINE_VERSIONS
    ):
        raise RuntimeError("Invalid active ER/ERR regulation release receipt")
    from . import err_combat_release as current
    promoted = current.receipt()
    return {**payload, "versions": dict(VERSIONS),
            "baseline_versions": dict(BASELINE_VERSIONS),
            "game_releases": {"err": {"release_id": current.RELEASE_ID,
                "archive_sha256": current.ARCHIVE_SHA256, "category_count": len(promoted['categories'])},
                "er": {"release_id": RELEASE_ID, "archive_sha256": ARCHIVE_SHA256}}}


@lru_cache(maxsize=56)
def category_payload(game: str, category: str) -> dict:
    if game == 'err':
        from .err_combat_release import category_payload as current_category
        return current_category(category)
    if game not in VERSIONS or category not in CATEGORIES:
        raise ValueError("Unsupported ER/ERR regulation category")
    release_manifest()
    payload = json.loads(
        (release_root() / "data" / game / f"{category}.json").read_text(
            encoding="utf-8"
        )
    )
    if (
        payload.get("game") != game
        or payload.get("category") != category
        or payload.get("row_count") != len(payload.get("rows") or ())
    ):
        raise RuntimeError(f"Invalid regulation payload: {game}/{category}")
    return payload


@lru_cache(maxsize=1)
def boss_handoff_receipt() -> dict:
    raw = _BOSS_HANDOFF_PATH.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _BOSS_HANDOFF_SHA256:
        raise RuntimeError("Invalid ER/ERR boss handoff receipt checksum")
    payload = json.loads(raw)
    if (
        payload.get("schema") != "questlog.er-err.boss-handoff-receipt.v1"
        or payload.get("versions") != {
            "elden_ring": BASELINE_VERSIONS["er"], "err": BASELINE_VERSIONS["err"],
        }
        or not payload.get("boss_diffs", {}).get(
            "elden_ring", {}
        ).get("safe_to_carry_forward")
    ):
        raise RuntimeError("Invalid ER/ERR boss handoff receipt")
    return payload


@lru_cache(maxsize=1)
def boss_missing_v2_receipt() -> dict:
    """Load the sanitized receipt for the complete second boss handoff."""
    raw = _BOSS_MISSING_V2_RECEIPT_PATH.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _BOSS_MISSING_V2_RECEIPT_SHA256:
        raise RuntimeError("Invalid ER/ERR boss missing-v2 receipt checksum")
    payload = json.loads(raw)
    if (
        payload.get("schema") != "questlog.er-err.boss-missing-receipt.v2"
        or payload.get("versions") != {
            "elden_ring": BASELINE_VERSIONS["er"], "err": BASELINE_VERSIONS["err"],
        }
        or payload.get("archive", {}).get("sha256")
        != _BOSS_MISSING_V2_ARCHIVE_SHA256
        or payload.get("complete") is not True
        or payload.get("active_final_hp_records") != 485
        or payload.get("catalog_tombstones") != 3
        or payload.get("unresolved") != 0
        or not (payload.get("validation") or {}).get("success")
        or (payload.get("validation") or {}).get(
            "independent_contradiction_errors"
        ) != 0
    ):
        raise RuntimeError("Invalid ER/ERR boss missing-v2 receipt")
    return payload


def _boss_archive_json(archive: zipfile.ZipFile, relative_path: str):
    member = f"{_BOSS_MISSING_V2_PREFIX}{relative_path}"
    return json.loads(archive.read(member))


@lru_cache(maxsize=1)
def boss_missing_v2_release() -> dict:
    """Validate and load the complete, checksum-pinned boss data archive."""
    raw = _BOSS_MISSING_V2_ARCHIVE_PATH.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _BOSS_MISSING_V2_ARCHIVE_SHA256:
        raise RuntimeError("Invalid ER/ERR boss missing-v2 archive checksum")
    with zipfile.ZipFile(io.BytesIO(raw)) as archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        if (
            len(names) != len(set(names))
            or any(
                not name.startswith(_BOSS_MISSING_V2_PREFIX)
                or ".." in Path(name).parts
                or "\\" in name
                for name in names
            )
            or sum(info.file_size for info in infos) > 25_000_000
        ):
            raise RuntimeError("Unsafe ER/ERR boss missing-v2 archive")
        manifest = _boss_archive_json(archive, "manifest.json")
        outputs = manifest.get("outputs") or {}
        for relative_path, expected_hash in outputs.items():
            member = f"{_BOSS_MISSING_V2_PREFIX}{relative_path}"
            if (
                member not in names
                or hashlib.sha256(archive.read(member)).hexdigest()
                != expected_hash
            ):
                raise RuntimeError(
                    f"Invalid boss archive member: {relative_path}"
                )
        loaded = {
            name: _boss_archive_json(archive, name)
            for name in (
                "boss_key_aliases.json",
                "catalog_tombstones.json",
                "conditional_hp_scenarios.json",
                "dynamic_copy_contracts.json",
                "final_encounter_hp.json",
                "identity_resolutions.json",
                "multi_component_profiles.json",
                "phase_combat_profiles.json",
                "player_style_scaling.json",
                "unresolved.json",
                "validation_summary.json",
            )
        }
    expected_versions = {
        "elden_ring": BASELINE_VERSIONS["er"], "err": BASELINE_VERSIONS["err"],
    }
    final_hp = loaded["final_encounter_hp.json"]
    unique_keys = {(row.get("game"), row.get("boss_key")) for row in final_hp}
    validation = loaded["validation_summary.json"]
    if (
        manifest.get("schema_version") != 2
        or manifest.get("game_versions") != expected_versions
        or manifest.get("complete") is not True
        or not manifest.get("validation", {}).get("success")
        or not validation.get("success")
        or validation.get("failures")
        or loaded["unresolved.json"] != []
        or len(final_hp) != 485
        or len(unique_keys) != 485
        or any(
            row.get("game_version") != expected_versions.get(row.get("game"))
            or row.get("final_encounter_hp_verified") is not True
            or not isinstance(row.get("final_encounter_hp"), int)
            or row["final_encounter_hp"] <= 0
            for row in final_hp
        )
        or len(loaded["catalog_tombstones.json"]) != 3
        or len(loaded["player_style_scaling.json"]) != 13
        or len(loaded["identity_resolutions.json"]) != 3
        or len(loaded["dynamic_copy_contracts.json"]) != 2
        or len(loaded["multi_component_profiles.json"]) != 6
        or len(loaded["phase_combat_profiles.json"]) != 14
        or len(loaded["boss_key_aliases.json"]) != 3
    ):
        raise RuntimeError("Invalid complete ER/ERR boss missing-v2 release")
    return {"manifest": manifest, **loaded}


def boss_missing_v2_receipt_digest() -> str:
    """Return the validated receipt digest used by matchup cache keys."""
    boss_missing_v2_receipt()
    boss_missing_v2_release()
    return _BOSS_MISSING_V2_ARCHIVE_SHA256


@lru_cache(maxsize=1)
def item_record_patches() -> dict:
    """Load reviewed current-version item patches keyed by game and stable ID."""
    raw = _ITEM_RECORD_PATCHES_PATH.read_bytes()
    if hashlib.sha256(raw).hexdigest() != _ITEM_RECORD_PATCHES_SHA256:
        raise RuntimeError("Invalid ER/ERR item-record patch checksum")
    payload = json.loads(raw)
    records = payload.get("records") or []
    if (
        payload.get("schema") != "questlog.item-record-patch.v1"
        or len(records) != 2
        or not all(payload.get("validation", {}).values())
    ):
        raise RuntimeError("Invalid ER/ERR item-record patch")
    indexed = {}
    for record in records:
        game = record.get("game")
        stable_id = record.get("stable_id")
        expected_version = {
            "elden_ring": BASELINE_VERSIONS["er"], "err": BASELINE_VERSIONS["err"],
        }.get(game)
        if (
            expected_version is None
            or record.get("game_version") != expected_version
            or record.get("item_type") != "goods"
            or record.get("id") != 2150
            or record.get("name") != "Mohg's Shackle"
            or stable_id != (
                "er:goods:2150" if game == "elden_ring" else "err:goods:2150"
            )
            or stable_id in indexed
        ):
            raise RuntimeError("Invalid Mohg's Shackle item-record patch")
        indexed[stable_id] = deepcopy(record)
    er = indexed["er:goods:2150"]
    err = indexed["err:goods:2150"]
    if err.get("inherits_record") != er["stable_id"]:
        raise RuntimeError("Invalid ERR Mohg's Shackle inheritance")
    indexed[err["stable_id"]] = {**deepcopy(er), **err}
    return indexed


def clear_release_cache() -> None:
    from .err_combat_release import receipt, artifact
    receipt.cache_clear()
    artifact.cache_clear()
    release_manifest.cache_clear()
    category_payload.cache_clear()
    boss_handoff_receipt.cache_clear()
    boss_missing_v2_receipt.cache_clear()
    boss_missing_v2_release.cache_clear()
    item_record_patches.cache_clear()


def apply_builder_release(payload: dict, game: str) -> dict:
    """Overlay only fields proven changed and represented by the compact builder."""
    release_manifest()
    if game == 'err':
        from . import err_combat_release as current
        payload.clear()
        payload.update(deepcopy(current.artifact('builder')))
        payload.update({'regulation_release_id': current.RELEASE_ID,
                        'regulation_archive_sha256': current.ARCHIVE_SHA256,
                        'combat_promotion_receipt_sha256': current.RECEIPT_SHA256})
        payload['coverage'].update({
            'raw_parameter_tables': current.receipt()['coverage']['current_table_count'],
            'armor': len(payload['armor']), 'talismans': len(payload['talismans']),
            'named_magic_rows': sum(bool(name) for name in payload['magic']),
            'named_weapon_calculations': len(payload['weapons']),
            'weapon_variants': sum(len(variants) for variants in payload['weapons'].values()),
            'name_source': 'Prior audited names joined to current regulation rows by stable ID.',
        })
        from .err_site_2391 import apply_builder_spells
        return apply_builder_spells(payload)
    payload["regulation_version"] = VERSIONS[game]
    payload["source_release"] = (
        "Elden Ring 1.17.3 regulation handoff"
        if game == "er"
        else f"Elden Ring Reforged {VERSIONS[game]} regulation handoff"
    )
    payload["regulation_release_id"] = RELEASE_ID
    payload["regulation_archive_sha256"] = ARCHIVE_SHA256
    if game == "err":
        for weapon in (payload.get("weapons") or {}).values():
            variants = weapon.get("variants") if isinstance(weapon, dict) else None
            if not isinstance(variants, dict):
                variants = weapon
            for variant in variants.values():
                if not isinstance(variant, dict):
                    continue
                if variant.get("regulation_id") == 44500000:
                    variant["stamina_consumption_rate"] = 1.125
    return payload


def _boss_status_resistance(thresholds: dict, existing: dict | None = None) -> dict:
    """Convert archive threshold names into the public combat schema."""
    existing = existing or {}
    aliases = {
        "poison": "poison",
        "rot": "scarlet_rot",
        "bleed": "bleed",
        "frost": "frost",
        "sleep": "sleep",
        "madness": "madness",
        "death_blight": "death_blight",
    }
    result = {}
    for source_name, public_name in aliases.items():
        value = thresholds.get(source_name)
        if value is None:
            continue
        prior = existing.get(public_name) or {}
        result[public_name] = {
            "base_threshold": value,
            "correction_param_id": prior.get("correction_param_id", -1),
            "immune": value >= 999,
        }
    return result


def _boss_damage_percent(values: dict, *, multipliers: bool = False) -> dict:
    """Normalize Standard to Physical and optionally convert rates to percent."""
    result = {}
    for source_name, value in (values or {}).items():
        public_name = "physical" if source_name == "standard" else source_name
        result[public_name] = (
            round((1 - float(value)) * 100, 6)
            if multipliers else value
        )
    return result


def _apply_player_style_record(profile: dict, record: dict) -> None:
    stance_values = record.get("actual_stance") or []
    source = profile.setdefault("player_style_source", {})
    source.update({
        "chara_init_id": record.get("chara_init_param_id"),
        "stats": deepcopy(record.get("stats") or {}),
        "equipment": deepcopy(record.get("equipment") or {}),
        "resolution": "verified_current_encounter_profile",
    })
    profile.update({
        "profile_type": "static_player_style",
        "npc_param_id": (record.get("npc_param_ids") or [None])[0],
        "source_archive_sha256": _BOSS_MISSING_V2_ARCHIVE_SHA256,
        "base_defense": deepcopy(record.get("flat_defense") or {}),
        "damage_negation": _boss_damage_percent(
            record.get("damage_negation_percent") or {},
        ),
        "stance_recovery": (record.get("stance_recovery") or [None])[0],
        "flat_defense_verified": True,
        "damage_negation_verified": True,
        "status_resistance_verified": True,
        "player_style_release_verification": {
            "game_version": BASELINE_VERSIONS["err"],
            "source_table": "CharaInitParam",
            "source_row_id": record.get("chara_init_param_id"),
            "handoff_archive_sha256": _BOSS_MISSING_V2_ARCHIVE_SHA256,
        },
    })
    if stance_values:
        profile["stance"] = stance_values[0]
        profile["stance_verified"] = True
    thresholds = record.get("status_thresholds_final") or {}
    if thresholds:
        profile["status_resistance"] = _boss_status_resistance(
            thresholds, profile.get("status_resistance"),
        )


def _apply_complete_boss_release(games: dict, release: dict) -> None:
    """Promote only reviewed, player-facing fields from the complete archive."""
    aliases = release["boss_key_aliases.json"]
    alias_pairs = {
        row["archive_key"]: row["questlog_key"] for row in aliases
    }
    for game_key, game in games.items():
        profiles = game.get("bosses") or {}
        for old_key, new_key in alias_pairs.items():
            if old_key in profiles and new_key not in profiles:
                profiles[new_key] = profiles.pop(old_key)

    final_rows = release["final_encounter_hp.json"]
    for row in final_rows:
        game_key = row["game"]
        profile_key = alias_pairs.get(row["boss_key"], row["boss_key"])
        profiles = (games.get(game_key) or {}).get("bosses") or {}
        profile = profiles.get(profile_key)
        if not isinstance(profile, dict):
            raise RuntimeError(
                f"Missing active boss profile: {game_key}/{profile_key}"
            )
        profile["hp"] = row["base_npc_hp"]
        profile["base_npc_hp"] = row["base_npc_hp"]
        profile["encounter_effective_hp"] = row["final_encounter_hp"]
        scaling = profile.setdefault("area_scaling", {})
        scaling["area_scaled_hp"] = row["area_scaled_hp"]
        profile["encounter_health_pool_model"] = row["health_pool_model"]
        profile["encounter_hp_verification"] = {
            "game_version": row["game_version"],
            "formula": row["formula"],
            "archive_sha256": _BOSS_MISSING_V2_ARCHIVE_SHA256,
        }

    tombstones = {
        (row["game"], row["boss_key"])
        for row in release["catalog_tombstones.json"]
    }
    replaced = {("err", "Astel, Stars of Darkness (Yelough Anix Tunnel)")}
    for game_key, profile_key in tombstones | replaced:
        (games.get(game_key) or {}).get("bosses", {}).pop(profile_key, None)

    for record in release["player_style_scaling.json"]:
        profile = games[record["game"]]["bosses"][record["boss_key"]]
        _apply_player_style_record(profile, record)

    for record in release["identity_resolutions.json"]:
        profile = games[record["game"]]["bosses"][record["boss_key"]]
        combat = record["combat_profile"]
        profile["npc_param_id"] = record["active_npc_param_id"]
        profile["stance"] = combat["stance"]
        profile["stance_recovery"] = combat.get("stance_recovery")
        profile["base_defense"] = deepcopy(combat.get("flat_defense") or {})
        if combat["profile_type"] == "player_style":
            profile["profile_type"] = "static_player_style"
            profile["damage_negation"] = _boss_damage_percent(
                combat.get("damage_negation_percent") or {},
            )
            source = profile.setdefault("player_style_source", {})
            source.update({
                "chara_init_id": record["chara_init_param_id"],
                "stats": deepcopy(combat.get("stats") or {}),
                "equipment": deepcopy(combat.get("equipment") or {}),
                "resolution": "verified_current_encounter_profile",
            })
            for field in (
                "flat_defense_verified", "damage_negation_verified",
                "stance_verified",
            ):
                profile[field] = True
        else:
            profile["profile_type"] = "npc"
            profile.pop("player_style_source", None)
            profile["hp"] = combat["base_hp"]
            profile["base_npc_hp"] = combat["base_hp"]
            profile["damage_negation"] = _boss_damage_percent(
                combat.get("damage_negation") or {}, multipliers=True,
            )
            profile["status_resistance"] = _boss_status_resistance(
                combat.get("status_thresholds") or {},
                profile.get("status_resistance"),
            )
        profile["identity_verification"] = {
            "game_version": BASELINE_VERSIONS["err"],
            "archive_sha256": _BOSS_MISSING_V2_ARCHIVE_SHA256,
        }

    for record in release["dynamic_copy_contracts.json"]:
        profile = games[record["game"]]["bosses"][record["boss_key"]]
        profile["profile_type"] = "dynamic_player_copy"
        profile["encounter_effective_hp"] = record["fixed_boss_hp"]
        profile["stance"] = record["fixed_stance"][0]
        profile["dynamic_copy_contract"] = {
            "copied_attributes": deepcopy(record["copied_attributes"]),
            "not_copied": deepcopy(record["not_copied"]),
            "equipment_timing": record["equipment_timing"],
            "initialization_timing": record["initialization_timing"],
        }

    for record in release["multi_component_profiles.json"]:
        profile = games[record["game"]]["bosses"][record["boss_key"]]
        components = []
        for component in record["components"]:
            public_component = {
                key: deepcopy(component.get(key))
                for key in (
                    "component_name", "role", "npc_param_id",
                    "chara_init_param_id", "hp", "flat_defense",
                    "damage_negation", "stance", "status_thresholds",
                    "equipment", "optional_or_required",
                    "independent_or_shared_pool",
                )
            }
            public_component["name"] = component.get("component_name")
            public_component["base_defense"] = deepcopy(
                component.get("flat_defense") or {}
            )
            thresholds = component.get("status_thresholds") or {}
            public_component["status_resistance"] = _boss_status_resistance(
                thresholds,
            )
            public_component["status_resistance_verified"] = bool(thresholds)
            public_component["flat_defense_verified"] = bool(
                component.get("flat_defense")
            )
            public_component["damage_negation_verified"] = bool(
                component.get("damage_negation")
            )
            public_component["stance_verified"] = (
                component.get("stance") is not None
            )
            components.append(public_component)
        profile["profile_type"] = "multi_component_player_style"
        profile["player_style_components"] = components
        profile["encounter_effective_hp"] = record["final_encounter_hp"]

    for record in release["phase_combat_profiles.json"]:
        profile = games[record["game"]]["bosses"][record["boss_key"]]
        profile["phase_health_model"] = record["health_pool_model"]


def apply_boss_release(payload: dict) -> dict:
    """Carry verified boss rows forward and apply exact changed ERR HP rows."""
    release_manifest()
    receipt = boss_handoff_receipt()
    boss_missing_v2_receipt()
    missing_v2 = boss_missing_v2_release()
    hp_by_id = {46200062: 6766, 46200063: 6766, 46200952: 6766}
    result = deepcopy(payload)
    games = result.get("games") or {}

    er_game = games.get("elden_ring") or {}
    er_diff = receipt["boss_diffs"]["elden_ring"]
    er_game["regulation_version"] = VERSIONS["er"]
    er_game["verification"] = {
        "status": "carried_forward_after_exact_source_row_audit",
        "from_version": er_diff["baseline_version"],
        "to_version": er_diff["current_version"],
        "referenced_npc_rows_checked": er_diff["referenced_npc_rows"],
        "changed_referenced_npc_rows": len(er_diff["changed_rows"]),
        "handoff_archive_sha256": receipt["handoff_archive"]["sha256"],
        "limitations": list(receipt["limitations"]),
    }

    err_game = games.get("err") or {}
    err_diff = receipt["boss_diffs"]["err"]
    err_game["regulation_version"] = VERSIONS["err"]
    err_game["verification"] = {
        "status": "carried_forward_with_explicit_row_updates",
        "from_version": err_diff["baseline_version"],
        "to_version": err_diff["current_version"],
        "referenced_npc_rows_checked": err_diff["referenced_npc_rows"],
        "changed_referenced_npc_rows": len(err_diff["changed_rows"]),
        "handoff_archive_sha256": receipt["handoff_archive"]["sha256"],
        "limitations": list(receipt["limitations"]),
    }
    for profile in (err_game.get("bosses") or {}).values():
        hp = hp_by_id.get(profile.get("npc_param_id"))
        if hp is None:
            continue
        profile["hp"] = hp
        profile["base_npc_hp"] = hp
        scaling = profile.get("area_scaling") or {}
        multiplier = scaling.get("hp_multiplier")
        if multiplier is not None:
            scaling["area_scaled_hp"] = round(hp * float(multiplier))
        profile["regulation_verification"] = {
            "game_version": VERSIONS["err"],
            "source_table": "NpcParam",
            "source_row_id": profile.get("npc_param_id"),
            "release_id": RELEASE_ID,
        }
    err_profiles = err_game.get("bosses") or {}
    for profile_key, chara_init_id in receipt[
        "verified_player_style_chara_init"
    ].items():
        profile = err_profiles.get(profile_key)
        source = (profile or {}).get("player_style_source") or {}
        if source.get("chara_init_id") != chara_init_id:
            raise RuntimeError(
                f"ERR player-style handoff mismatch: {profile_key}"
            )
        profile["player_style_release_verification"] = {
            "game_version": VERSIONS["err"],
            "source_table": "CharaInitParam",
            "source_row_id": chara_init_id,
            "handoff_archive_sha256": receipt["handoff_archive"]["sha256"],
        }
    _apply_complete_boss_release(games, missing_v2)
    from .err_combat_release import apply_bosses
    apply_bosses(games, missing_v2)
    return result


def apply_goods_release(rows: list[dict], game: str) -> list[dict]:
    """Overlay reviewed item records and exact changed ERR shop rows."""
    release_manifest()
    expected_prefix = "err:" if game == "err" else "er:"
    patches = item_record_patches()
    for row in rows:
        stable_id = str(row.get("stable_id") or "")
        patch = patches.get(stable_id)
        if not patch or not stable_id.startswith(expected_prefix):
            continue
        row.update({
            "kind": "Reusable tool",
            "category": patch["category"],
            "caption": patch["caption"],
            "description": patch["description"],
            "summary": patch["summary"],
            "max_quantity": patch["maximum_carried"],
            "key_item": patch["key_item"],
            "importance": patch["importance"],
            "consumed_on_use": patch["consumed_on_use"],
            "discardable": patch["discardable"],
            "depositable": patch["depositable"],
            "usable_in_multiplayer": patch["usable_in_multiplayer"],
            "rarity": patch["rarity"],
            "icon_id": patch["icon_id"],
            "behavior": deepcopy(patch["behavior"]),
            "acquisition": deepcopy(patch["acquisition"]),
            "data_status": patch.get("data_status") or "",
            "record_patch_version": patch["game_version"],
        })
    if game != "err":
        return rows
    shop_changes = {
        100010: {"price": 800},
        100011: {"price": 400, "quantity": 12},
    }
    for row in rows:
        acquisitions = []
        for acquisition in row.get("acquisitions") or []:
            updated = dict(acquisition)
            change = shop_changes.get(updated.get("source_id"))
            if change:
                updated.update(change)
                updated["regulation_version"] = VERSIONS["err"]
            acquisitions.append(updated)
        row["acquisitions"] = acquisitions
    from .err_combat_release import apply_goods
    from .err_site_2391 import apply_goods as apply_site_goods
    return apply_site_goods(apply_goods(rows))
