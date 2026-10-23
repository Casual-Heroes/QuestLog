"""Verify and stage an immutable Mortal Shell II normalized-data release."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from django.core.management.base import BaseCommand, CommandError

from app.mortal_shell_2.mortal_shell_2_releases import (
    BASELINE_BUILD_ID,
    GAME_NAME,
    INTERNAL_BUILD_ID,
    STEAM_BUILD_ID,
    release_root,
)


SUPPORTED_BUILD_IDS = {STEAM_BUILD_ID, BASELINE_BUILD_ID}


def _supported_build(value):
    return str(value) in SUPPORTED_BUILD_IDS


MAX_FILE_BYTES = 256 * 1024 * 1024
MAX_RELEASE_BYTES = 2 * 1024 * 1024 * 1024
MAX_JSON_NODES = 2_000_000
REQUIRED_FILES = (
    "release_manifest.json",
    "release_readiness.csv",
    "dataset_inventory.csv",
    "data_dictionary.csv",
    "unresolved_impact.json",
    "unresolved_site_impact.csv",
    "media_inventory.json",
)


def _safe_relative_path(value):
    normalized = str(value or "").replace("\\", "/").strip()
    path = PurePosixPath(normalized)
    if not normalized or path.is_absolute() or ".." in path.parts:
        raise CommandError(f"Unsafe release path: {value}")
    return "/".join(part for part in path.parts if part not in ("", "."))


def _json_bytes(path, *, max_nodes=MAX_JSON_NODES):
    content = path.read_bytes()
    if len(content) > MAX_FILE_BYTES:
        raise CommandError(f"{path.name} exceeds the JSON size limit")
    try:
        payload = json.loads(content.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CommandError(f"{path} is not valid UTF-8 JSON: {exc}") from exc
    nodes = 0
    stack = [(payload, 0)]
    while stack:
        value, depth = stack.pop()
        nodes += 1
        if nodes > max_nodes or depth > 80:
            raise CommandError(f"{path.name} exceeds structural safety limits")
        if isinstance(value, dict):
            stack.extend((child, depth + 1) for child in value.values())
        elif isinstance(value, list):
            stack.extend((child, depth + 1) for child in value)
        elif isinstance(value, str) and len(value) > 2_000_000:
            raise CommandError(f"{path.name} contains an oversized string")
    return payload, content


def _walk_values(value):
    yield value
    if isinstance(value, dict):
        for child in value.values():
            yield from _walk_values(child)
    elif isinstance(value, list):
        for child in value:
            yield from _walk_values(child)


def _identity_values(manifest, key):
    return {
        str(value[key])
        for value in _walk_values(manifest)
        if isinstance(value, dict) and key in value and value[key] is not None
    }


def _manifest_artifacts(manifest):
    """Collect declared transfer files from common manifest envelopes.

    The handoff guarantees path, byte length, and SHA-256 evidence but does not
    prescribe whether components are represented as a list or nested mapping.
    This reader accepts either while requiring every discovered declaration to
    be internally consistent.
    """
    artifacts = {}
    for value in _walk_values(manifest):
        if not isinstance(value, dict):
            continue
        digest = value.get("sha256") or value.get("sha_256")
        if not isinstance(digest, str) or len(digest) != 64:
            continue
        try:
            int(digest, 16)
        except ValueError:
            continue
        raw_path = next(
            (value.get(key) for key in (
                "relative_path", "artifact_path", "output_path", "path",
                "filename", "file",
            ) if value.get(key)),
            None,
        )
        if not raw_path:
            continue
        relative = _safe_relative_path(raw_path)
        declared_bytes = value.get("bytes", value.get("byte_length", value.get("size")))
        if declared_bytes is None:
            raise CommandError(
                f"Manifest has no byte length for {relative}"
            )
        try:
            declared_bytes = int(declared_bytes)
        except (TypeError, ValueError) as exc:
            raise CommandError(
                f"Manifest has an invalid byte length for {relative}"
            ) from exc
        if declared_bytes < 0 or declared_bytes > MAX_FILE_BYTES:
            raise CommandError(
                f"Manifest byte length is outside the allowed range: {relative}"
            )
        existing = artifacts.get(relative)
        artifact = {"sha256": digest.lower(), "bytes": declared_bytes}
        if existing and existing != artifact:
            raise CommandError(f"Manifest declares conflicting hashes for {relative}")
        artifacts[relative] = artifact
    if not artifacts:
        raise CommandError("release_manifest.json contains no file hash declarations")
    return artifacts


def _csv_rows(path):
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))
    except (OSError, UnicodeDecodeError, csv.Error) as exc:
        raise CommandError(f"Could not read {path.name}: {exc}") from exc


def _validate_inventory(path):
    rows = _csv_rows(path)
    blocked = [
        row for row in rows
        if any(
            str(value or "").strip().casefold() == "blocked_raw_export"
            for value in row.values()
        )
    ]
    if blocked:
        raise CommandError(
            f"dataset_inventory.csv contains {len(blocked)} blocked_raw_export row(s)"
        )
    return rows


def _validate_dataset_envelopes(source):
    datasets_root = source / "datasets"
    if not datasets_root.is_dir():
        raise CommandError("The release has no datasets directory")
    files = sorted(datasets_root.rglob("*.json"))
    if not files:
        raise CommandError("The datasets directory contains no JSON datasets")
    row_count = 0
    envelope_count = 0
    catalog = []
    for path in files:
        payload, _ = _json_bytes(path)
        # The weapon-progression subdirectory contains its own purpose-built
        # package and manifest. Newer calculation contracts also carry a rows
        # array but deliberately omit the DataTable ``game`` envelope. They
        # are validated by their scoped product gate, not indexed as tables.
        if not isinstance(payload, dict) or "rows" not in payload:
            continue
        if payload.get("game") is None:
            continue
        if "dataset" not in payload:
            raise CommandError(f"{path.name} has rows but no dataset identity")
        if not _supported_build(payload.get("steam_build_id")):
            raise CommandError(f"{path.name} has an unsupported Steam build")
        if payload.get("game") != GAME_NAME:
            raise CommandError(f"{path.name} is not a Mortal Shell II dataset")
        if not isinstance(payload.get("schema_version"), int):
            raise CommandError(f"{path.name} has no supported schema version")
        rows = payload.get("rows")
        if not isinstance(rows, list):
            raise CommandError(f"{path.name} has no rows array")
        if payload.get("row_count") != len(rows):
            raise CommandError(f"{path.name} row_count does not match its rows")
        envelope_count += 1
        row_count += len(rows)
        catalog.append({
            "dataset": str(payload["dataset"]),
            "schema_version": payload["schema_version"],
            "source_table": str(payload.get("source_table") or ""),
            "source_file": str(payload.get("source_file") or ""),
            "relative_path": path.relative_to(source).as_posix(),
            "row_count": len(rows),
        })
    if row_count <= 0:
        raise CommandError("No normalized dataset rows were found")
    catalog.sort(key=lambda row: (
        row["dataset"].casefold(), row["source_table"].casefold(),
        row["relative_path"],
    ))
    return {
        "file_count": envelope_count,
        "json_file_count": len(files),
        "row_count": row_count,
    }, catalog


def _validate_weapon_progression(source):
    """Validate the purpose-built roster and its exact 0-20 long table."""
    root = source / "datasets" / "weapon_progression"
    json_path = root / "weapon_progression.json"
    levels_path = root / "weapon_progression_levels.csv"
    if not json_path.is_file() or not levels_path.is_file():
        raise CommandError("The release is missing weapon progression outputs")
    payload, _ = _json_bytes(json_path)
    if (
        not isinstance(payload, dict)
        or payload.get("dataset") != "ms2_weapon_progression"
        or payload.get("game") != GAME_NAME
        or str(payload.get("steam_build_id")) != STEAM_BUILD_ID
        or not isinstance(payload.get("schema_version"), int)
        or not isinstance(payload.get("weapons"), list)
        or payload.get("weapon_count") != len(payload["weapons"])
    ):
        raise CommandError("weapon_progression.json has an invalid envelope")
    weapons = {}
    for weapon in payload["weapons"]:
        if not isinstance(weapon, dict):
            raise CommandError("weapon_progression.json contains an invalid weapon")
        weapon_id = str(weapon.get("id") or "").strip()
        max_level = weapon.get("max_level")
        if not weapon_id or weapon_id in weapons or max_level != 20:
            raise CommandError("weapon_progression.json has an invalid weapon identity")
        weapons[weapon_id] = weapon

    levels = _csv_rows(levels_path)
    level_sets = {weapon_id: set() for weapon_id in weapons}
    for row in levels:
        weapon_id = str(row.get("weapon_id") or "").strip()
        try:
            level = int(row.get("level"))
        except (TypeError, ValueError) as exc:
            raise CommandError("Weapon progression contains an invalid level") from exc
        if weapon_id not in level_sets or level not in range(21):
            raise CommandError("Weapon progression level references an invalid weapon")
        if level in level_sets[weapon_id]:
            raise CommandError("Weapon progression contains a duplicate level")
        level_sets[weapon_id].add(level)
    expected_levels = set(range(21))
    if any(values != expected_levels for values in level_sets.values()):
        raise CommandError("Every weapon must carry exact levels 0 through 20")
    return {
        "weapon_count": len(weapons),
        "level_row_count": len(levels),
        "catalog_entry": {
            "dataset": "ms2_weapon_progression",
            "schema_version": payload["schema_version"],
            "source_table": str(payload.get("source_table") or ""),
            "source_file": "",
            "relative_path": (
                "datasets/weapon_progression/weapon_progression.json"
            ),
            "row_count": len(weapons),
        },
    }


def _validate_base_hit(source, progression_summary):
    """Validate the optional, formula-scoped neutral base-hit handoff."""
    root = source / "datasets" / "base_hit"
    if not root.exists():
        return None
    manifest_path = root / "manifest.json"
    if not manifest_path.is_file():
        raise CommandError("The base-hit package is missing manifest.json")
    manifest, _ = _json_bytes(manifest_path)
    superseded = str(manifest.get("superseded_calculator") or "").strip()
    required = ["manifest.json", "weapon_base_damage.json", "attack_damage_multipliers.json"]
    if not superseded:
        required.append("neutral_base_hit_calculator.json")
    for filename in required:
        if not (root / filename).is_file():
            raise CommandError(f"The base-hit package is missing {filename}")

    if (
        not isinstance(manifest, dict)
        or manifest.get("dataset") not in {
            "ms2_base_hit_manifest", "ms2_base_hit_evidence",
        }
        or not _supported_build(manifest.get("steam_build_id"))
    ):
        raise CommandError("The base-hit manifest has an invalid identity")
    for declaration in manifest.get("files") or []:
        relative = _safe_relative_path(declaration.get("path"))
        path = (root / relative).resolve()
        try:
            path.relative_to(root.resolve())
        except ValueError as exc:
            raise CommandError("Base-hit manifest path escapes its directory") from exc
        if not path.is_file():
            raise CommandError(f"Base-hit artifact is missing: {relative}")
        content = path.read_bytes()
        if len(content) != int(declaration.get("bytes") or -1):
            raise CommandError(f"Base-hit byte length does not match: {relative}")
        if hashlib.sha256(content).hexdigest() != declaration.get("sha256"):
            raise CommandError(f"Base-hit SHA-256 does not match: {relative}")

    calculator_path = root / "neutral_base_hit_calculator.json"
    if superseded:
        calculator_path = source / _safe_relative_path(superseded)
        try:
            calculator_path.resolve().relative_to(source.resolve())
        except ValueError as exc:
            raise CommandError("Superseded calculator path escapes the release") from exc
        if not calculator_path.is_file():
            raise CommandError("The weapon-combat calculator contract is missing")
    calculator, _ = _json_bytes(calculator_path)
    weapons = calculator.get("weapons") if isinstance(calculator, dict) else None
    final_contract = calculator.get("dataset") == "ms2_weapon_combat_contract"
    expected_formula = (
        "base_damage * damage_multipliers[level] * payload_health_multiplier"
        if final_contract else
        "base_damage_component * damage_multipliers[level] * attack_health_damage_multiplier"
    )
    actual_formula = (
        (calculator.get("formulas") or {}).get("neutral_per_hit")
        if final_contract else calculator.get("formula")
    )
    if (
        not isinstance(calculator, dict)
        or calculator.get("dataset") not in {
            "ms2_neutral_base_hit_calculator", "ms2_weapon_combat_contract",
        }
        or not _supported_build(calculator.get("steam_build_id"))
        or not isinstance(weapons, list)
        or len(weapons) > progression_summary["weapon_count"]
        or actual_formula != expected_formula
    ):
        raise CommandError("The neutral base-hit calculator has an invalid contract")
    ready = []
    for weapon in weapons:
        ready_key = (
            "neutral_per_hit_ready" if final_contract
            else "neutral_base_hit_ready"
        )
        if weapon.get(ready_key) is not True:
            continue
        levels = weapon.get("damage_multipliers")
        components = weapon.get(
            "components" if final_contract else "base_damage_components"
        )
        if (
            not isinstance(levels, list) or len(levels) != 21
            or not isinstance(components, list) or not components
            or any(float(row.get("base_damage") or 0) <= 0 for row in components)
        ):
            raise CommandError("A ready base-hit weapon has incomplete numeric data")
        ready.append(str(weapon.get("weapon_id") or ""))
    declared_ready = calculator.get(
        "neutral_ready_count" if final_contract else "ready_weapon_count"
    )
    if len(ready) != int(declared_ready if declared_ready is not None else -1):
        raise CommandError("The base-hit ready weapon count does not match")

    attacks, _ = _json_bytes(root / "attack_damage_multipliers.json")
    attack_rows = attacks.get("attacks") if isinstance(attacks, dict) else None
    if (
        not isinstance(attacks, dict)
        or attacks.get("dataset") != "ms2_attack_damage_multipliers"
        or not _supported_build(attacks.get("steam_build_id"))
        or not isinstance(attack_rows, list)
        or len(attack_rows) != int(attacks.get("attack_count") or -1)
        or any(float(row.get("health_damage_multiplier") or 0) < 0 for row in attack_rows)
    ):
        raise CommandError("The attack-multiplier dataset has an invalid contract")

    base_damage, _ = _json_bytes(root / "weapon_base_damage.json")
    base_rows = base_damage.get("weapons") if isinstance(base_damage, dict) else None
    if (
        not isinstance(base_damage, dict)
        or base_damage.get("dataset") != "ms2_weapon_base_damage"
        or not _supported_build(base_damage.get("steam_build_id"))
        or not isinstance(base_rows, list)
        or len(base_rows) != int(base_damage.get("weapon_count") or -1)
    ):
        raise CommandError("The weapon base-damage dataset has an invalid contract")
    summary = {
        "status": "neutral_pre_mitigation",
        "formula": actual_formula,
        "ready_weapon_count": len(ready),
        "total_weapon_count": len(weapons),
        "ready_weapon_ids": ready,
        "attack_multiplier_count": len(attack_rows),
        "target_adjusted_damage_ready": bool(
            calculator.get("target_adjusted_damage_ready")
            or any(row.get("target_adjusted_ready") for row in weapons)
        ),
        "attack_event_count": 0,
        "attack_total_ready_count": 0,
        "limitations": list(calculator.get("limitations") or []),
    }
    events_path = source / "datasets" / "attack_events" / "player_attack_events.json"
    if events_path.is_file():
        events, _ = _json_bytes(events_path)
        event_rows = events.get("attacks") if isinstance(events, dict) else None
        selector_rows = events.get("selectors") if isinstance(events, dict) else None
        if (
            events.get("dataset") != "ms2_player_attack_events"
            or not _supported_build(events.get("steam_build_id"))
            or not isinstance(event_rows, list)
            or not isinstance(selector_rows, list)
            or len(event_rows) != int(events.get("attack_count") or -1)
            or len(selector_rows) != int(events.get("selector_count") or -1)
        ):
            raise CommandError("The player attack-event dataset has an invalid contract")
        ready_events = [row for row in event_rows if row.get("attack_total_ready") is True]
        summary["attack_event_count"] = len(event_rows)
        summary["attack_selector_count"] = len(selector_rows)
        summary["attack_total_ready_count"] = len(ready_events)

    matchup_path = source / "datasets" / "boss_matchups" / "boss_matchup_contract.json"
    if matchup_path.is_file():
        matchups, _ = _json_bytes(matchup_path)
        boss_rows = matchups.get("bosses") if isinstance(matchups, dict) else None
        matchup_rows = matchups.get("neutral_matchups") if isinstance(matchups, dict) else None
        if (
            matchups.get("dataset") != "ms2_boss_matchup_contract"
            or not _supported_build(matchups.get("steam_build_id"))
            or not isinstance(boss_rows, list)
            or not isinstance(matchup_rows, list)
            or len(boss_rows) != int(matchups.get("boss_count") or -1)
            or len(matchup_rows) != int(matchups.get("neutral_calculation_count") or -1)
        ):
            raise CommandError("The boss-matchup dataset has an invalid contract")
        readiness = matchups.get("readiness") or {}
        summary["matchup_boss_count"] = len(boss_rows)
        summary["neutral_matchup_count"] = len(matchup_rows)
        summary["ng_plus_target_health_ready"] = bool(
            readiness.get("ng_plus_target_health")
        )
        summary["target_adjusted_damage_ready"] = bool(
            readiness.get("target_adjusted_hit")
        )
        if matchups.get("withheld_reason"):
            summary["limitations"].append(str(matchups["withheld_reason"]))
    return summary


def _validate_damage_boss_profile(source):
    """Validate the named, player-facing damage/boss recommendation release.

    The complete normalized release contains research that is intentionally
    outside the public product.  This gate makes the smaller scoped contract
    authoritative, verifies its own manifest, and confirms every required
    import before the site can advertise the calculator as ready.
    """
    root = source / "datasets" / "site_release_damage_boss_advice_v1"
    if not root.exists():
        return None

    manifest, _ = _json_bytes(root / "manifest.json")
    if (
        manifest.get("dataset") != "ms2_site_release_damage_boss_advice_v1"
        or int(manifest.get("schema_version") or 0) != 1
        or not _supported_build(manifest.get("steam_build_id"))
    ):
        raise CommandError("The scoped damage/boss manifest has an invalid identity")
    declared = set()
    for row in manifest.get("files") or []:
        relative = _safe_relative_path(row.get("path"))
        path = (root / relative).resolve()
        try:
            path.relative_to(root.resolve())
            content = path.read_bytes()
            expected_bytes = int(row["bytes"])
            expected_hash = str(row["sha256"])
        except (OSError, KeyError, TypeError, ValueError) as exc:
            raise CommandError(f"Could not verify scoped artifact {relative}") from exc
        if len(content) != expected_bytes or hashlib.sha256(content).hexdigest() != expected_hash:
            raise CommandError(f"Scoped artifact checksum failed: {relative}")
        declared.add(relative)
    expected_scoped = {
        "audit.json", "calculation_contract.json", "release_profile.json",
        "scoped_release_readiness.csv", "SITE_IMPLEMENTATION_HANDOFF.md",
        "site_import_map.csv",
    }
    if declared != expected_scoped:
        raise CommandError("The scoped damage/boss manifest is incomplete")

    profile, _ = _json_bytes(root / "release_profile.json")
    contract, _ = _json_bytes(root / "calculation_contract.json")
    audit, _ = _json_bytes(root / "audit.json")
    import_rows = _csv_rows(root / "site_import_map.csv")
    if (
        profile.get("dataset") != "ms2_site_release_damage_boss_advice"
        or profile.get("profile_id") != "build-damage-boss-recommendations"
        or profile.get("release_status") != "ready"
        or not _supported_build(profile.get("steam_build_id"))
        or contract.get("dataset") != "ms2_build_damage_boss_advice_calculation_contract"
        or not _supported_build(contract.get("steam_build_id"))
        or audit.get("dataset") != "ms2_site_release_damage_boss_advice_audit"
        or audit.get("passed") is not True
        or audit.get("package_allowed") is not True
    ):
        raise CommandError("The scoped damage/boss release did not pass its release gate")

    expected_formulas = {
        "weapon_damage_per_contact": (
            "base_component_damage * weapon_level_multiplier * selected_attack_multiplier"
        ),
        "boss_adjusted_damage": (
            "pre_target_damage * (1 + incoming_damage_multiplier) * (1 - base_damage_reduction)"
        ),
    }
    formulas = contract.get("formulas") or {}
    if any(formulas.get(key) != value for key, value in expected_formulas.items()):
        raise CommandError("The scoped damage calculation formulas changed unexpectedly")

    required_paths = []
    expected_order = 1
    for row in import_rows:
        try:
            order = int(row.get("order") or 0)
        except (TypeError, ValueError) as exc:
            raise CommandError("The scoped import map has an invalid order") from exc
        if order != expected_order:
            raise CommandError("The scoped import map order is not contiguous")
        expected_order += 1
        if str(row.get("required") or "").strip().casefold() != "true":
            continue
        relative = _safe_relative_path(row.get("path"))
        if not (source / relative).is_file():
            raise CommandError(f"The scoped release is missing {relative}")
        required_paths.append(relative)

    actions, _ = _json_bytes(
        source / "datasets/attack_contacts_v6/player_attack_actions_v3.json"
    )
    contacts, _ = _json_bytes(
        source / "datasets/attack_contacts_v6/player_attack_contacts_v3.json"
    )
    sidearms, _ = _json_bytes(
        source / "datasets/sidearm_execution_v3/sidearm_primary_execution.json"
    )
    shells, _ = _json_bytes(
        source / "datasets/shell_target_matchups_v3/shell_target_matchups_v3.json"
    )
    matchups, _ = _json_bytes(
        source / "datasets/boss_matchups/boss_matchup_contract.json"
    )
    checks = audit.get("checks") or {}
    if not all((
        actions.get("site_action_count") == 71,
        len([row for row in actions.get("actions") or [] if row.get("include_in_site_attack_roster")]) == 71,
        contacts.get("contact_count") == 131,
        len(contacts.get("contacts") or []) == 131,
        len(sidearms.get("rows") or []) == 8,
        sidearms.get("global_rules", {}).get("unknown_policy"),
        shells.get("row_count") == 1612,
        len(shells.get("rows") or []) == 1612,
        int(matchups.get("neutral_calculation_count") or 0) >= 5187,
        len(matchups.get("neutral_matchups") or [])
        == int(matchups.get("neutral_calculation_count") or -1),
        all(checks.values()),
    )):
        raise CommandError("The scoped damage/boss coverage totals failed validation")

    return {
        "profile_id": profile["profile_id"],
        "product_name": profile["product_name"],
        "runtime_required": profile.get("runtime_requirement") != "none",
        "required_imports": required_paths,
        "coverage": dict(audit.get("coverage") or {}),
        "calculation_contract_path": (
            "datasets/site_release_damage_boss_advice_v1/calculation_contract.json"
        ),
        "release_profile_path": (
            "datasets/site_release_damage_boss_advice_v1/release_profile.json"
        ),
    }


def _copy_release(source, destination):
    total = 0
    for path in source.rglob("*"):
        if path.is_symlink():
            raise CommandError(f"Release packages may not contain symlinks: {path}")
        if not path.is_file():
            continue
        size = path.stat().st_size
        if size > MAX_FILE_BYTES:
            raise CommandError(f"Release file exceeds size limit: {path.name}")
        total += size
        if total > MAX_RELEASE_BYTES:
            raise CommandError("Mortal Shell II release exceeds total size limit")
        relative = path.relative_to(source)
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(path, target)
    return total


def _make_release_web_readable(directory):
    """Give the read-only Gunicorn account traversal/read access.

    Runtime releases contain public game-reference data, not credentials. The
    importer is commonly run by a deployment user while Gunicorn runs as
    ``www-data``; tempfile's default 0700 root would otherwise make a valid
    activation look absent to the website.
    """
    directory.chmod(0o755)
    for path in directory.rglob("*"):
        if path.is_dir():
            path.chmod(0o755)
        elif path.is_file():
            path.chmod(0o644)


class Command(BaseCommand):
    help = "Verify and stage a Mortal Shell II normalized_tables directory"

    def add_arguments(self, parser):
        parser.add_argument("source", type=Path)
        parser.add_argument(
            "--activate", action="store_true",
            help="Point active.json at the verified import (features remain gated)",
        )

    def handle(self, *args, **options):
        source = options["source"].expanduser().resolve()
        if not source.is_dir():
            raise CommandError(f"Source directory does not exist: {source}")
        for filename in REQUIRED_FILES:
            if not (source / filename).is_file():
                raise CommandError(f"Release is missing required file: {filename}")

        manifest, manifest_bytes = _json_bytes(source / "release_manifest.json")
        steam_ids = _identity_values(manifest, "steam_build_id")
        internal_ids = (
            _identity_values(manifest, "internal_build_id")
            | _identity_values(manifest, "engine_build")
        )
        if STEAM_BUILD_ID not in steam_ids:
            raise CommandError("Release manifest has the wrong Steam build identity")
        if INTERNAL_BUILD_ID not in internal_ids:
            raise CommandError("Release manifest has the wrong internal build identity")
        if str(manifest.get("baseline_build_id") or "") != BASELINE_BUILD_ID:
            raise CommandError("Release manifest has the wrong baseline build identity")

        artifacts = _manifest_artifacts(manifest)
        for relative, declaration in artifacts.items():
            path = (source / relative).resolve()
            try:
                path.relative_to(source)
            except ValueError as exc:
                raise CommandError(f"Manifest path escapes the release: {relative}") from exc
            if not path.is_file():
                raise CommandError(f"Manifest artifact is missing: {relative}")
            content = path.read_bytes()
            if declaration["bytes"] is not None and len(content) != declaration["bytes"]:
                raise CommandError(f"Manifest byte length does not match: {relative}")
            if hashlib.sha256(content).hexdigest() != declaration["sha256"]:
                raise CommandError(f"Manifest SHA-256 does not match: {relative}")

        inventory = _validate_inventory(source / "dataset_inventory.csv")
        readiness = _csv_rows(source / "release_readiness.csv")
        dataset_summary, reference_catalog = _validate_dataset_envelopes(source)
        weapon_summary = _validate_weapon_progression(source)
        base_hit_summary = _validate_base_hit(source, weapon_summary)
        damage_boss_profile = _validate_damage_boss_profile(source)
        dataset_summary["file_count"] += 1
        dataset_summary["row_count"] += weapon_summary["weapon_count"]
        reference_catalog.append(weapon_summary["catalog_entry"])
        reference_catalog.sort(key=lambda row: (
            row["dataset"].casefold(), row["source_table"].casefold(),
            row["relative_path"],
        ))
        declared_datasets = manifest.get("ready_datasets")
        declared_rows = manifest.get("ready_rows")
        if declared_datasets is not None or declared_rows is not None:
            try:
                declared_datasets = int(declared_datasets)
                declared_rows = int(declared_rows)
            except (TypeError, ValueError) as exc:
                raise CommandError(
                    "Release manifest has invalid ready dataset totals"
                ) from exc
            if (
                dataset_summary["file_count"] != declared_datasets
                or dataset_summary["row_count"] != declared_rows
            ):
                raise CommandError(
                    "Normalized dataset totals do not match release_manifest.json"
                )
        manifest_sha256 = hashlib.sha256(manifest_bytes).hexdigest()
        release_id = f"{STEAM_BUILD_ID}-{manifest_sha256[:12]}"
        final_combat_ready = bool(
            damage_boss_profile
            or (
                base_hit_summary
                and base_hit_summary.get("ready_weapon_count") == 16
                and base_hit_summary.get("attack_event_count") == 95
                and base_hit_summary.get("neutral_matchup_count") == 5187
            )
        )
        media_ready = any(
            str(row.get("domain") or "").strip() in {"ui_media", "media"}
            and str(row.get("site_ready") or "").strip().casefold() == "true"
            for row in readiness
        )
        root = release_root().resolve()
        releases = (root / "releases").resolve()
        releases.mkdir(parents=True, exist_ok=True)
        destination = (releases / release_id).resolve()
        destination.relative_to(releases)
        if destination.exists():
            if not options["activate"]:
                raise CommandError(f"Release is already installed: {release_id}")
            try:
                installed = json.loads(
                    (destination / "release.json").read_text(encoding="utf-8")
                )
            except (OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
                raise CommandError(
                    f"Installed release metadata is invalid: {release_id}"
                ) from exc
            if (
                installed.get("release_id") != release_id
                or installed.get("manifest_sha256") != manifest_sha256
                or str(installed.get("steam_build_id")) != STEAM_BUILD_ID
                or installed.get("internal_build_id") != INTERNAL_BUILD_ID
                or installed.get("manifest_verified") is not True
            ):
                raise CommandError(
                    f"Installed release does not match the verified source: {release_id}"
                )
            root.mkdir(parents=True, exist_ok=True)
            pointer_tmp = root / ".active.json.tmp"
            pointer_tmp.write_text(
                json.dumps({"release_id": release_id}, indent=2),
                encoding="utf-8",
            )
            os.replace(pointer_tmp, root / "active.json")
            self.stdout.write(self.style.SUCCESS(
                f"Activated installed Mortal Shell II release {release_id}"
            ))
            return

        temporary = Path(tempfile.mkdtemp(prefix=".ms2-import-", dir=releases))
        try:
            total_bytes = _copy_release(source, temporary)
            derived_directory = temporary / "derived"
            derived_directory.mkdir(parents=True, exist_ok=True)
            catalog_content = json.dumps({
                "schema_version": 1,
                "game": GAME_NAME,
                "steam_build_id": STEAM_BUILD_ID,
                "baseline_build_id": BASELINE_BUILD_ID,
                "dataset_count": len(reference_catalog),
                "row_count": dataset_summary["row_count"],
                "datasets": reference_catalog,
            }, indent=2, sort_keys=True).encode("utf-8")
            catalog_path = derived_directory / "reference_catalog.json"
            catalog_path.write_bytes(catalog_content)
            total_bytes += len(catalog_content)
            metadata = {
                "release_id": release_id,
                "steam_build_id": STEAM_BUILD_ID,
                "baseline_build_id": BASELINE_BUILD_ID,
                "internal_build_id": INTERNAL_BUILD_ID,
                "manifest_verified": True,
                "manifest_sha256": manifest_sha256,
                "imported_at": datetime.now(timezone.utc).isoformat(),
                "reference_status": "ready" if final_combat_ready else "staged",
                "formula_validation_status": (
                    "neutral_combat_validated"
                    if final_combat_ready
                    else "neutral_base_hit_partial"
                    if base_hit_summary else "unvalidated"
                ),
                "base_hit_summary": base_hit_summary,
                "damage_boss_profile": damage_boss_profile,
                "media_derivative_status": "ready" if media_ready else "pending",
                "reference_index_status": "ready",
                "artifact_count": len(artifacts),
                "artifacts": artifacts,
                "dataset_inventory_rows": len(inventory),
                "readiness": readiness,
                "dataset_summary": dataset_summary,
                "weapon_progression_summary": {
                    "weapon_count": weapon_summary["weapon_count"],
                    "level_row_count": weapon_summary["level_row_count"],
                },
                "derived": {
                    "reference_catalog": {
                        "filename": "reference_catalog.json",
                        "bytes": len(catalog_content),
                        "sha256": hashlib.sha256(catalog_content).hexdigest(),
                    },
                },
                "total_bytes": total_bytes,
            }
            (temporary / "release.json").write_text(
                json.dumps(metadata, indent=2, sort_keys=True),
                encoding="utf-8",
            )
            _make_release_web_readable(temporary)
            os.replace(temporary, destination)
        except Exception:
            shutil.rmtree(temporary, ignore_errors=True)
            raise

        if options["activate"]:
            root.mkdir(parents=True, exist_ok=True)
            pointer_tmp = root / ".active.json.tmp"
            pointer_tmp.write_text(
                json.dumps({"release_id": release_id}, indent=2),
                encoding="utf-8",
            )
            os.replace(pointer_tmp, root / "active.json")

        verb = "Imported and activated" if options["activate"] else "Imported"
        self.stdout.write(self.style.SUCCESS(
            f"{verb} Mortal Shell II release {release_id}: "
            f"{dataset_summary['file_count']} dataset files, "
            f"{dataset_summary['row_count']} normalized rows"
        ))
