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

from app.questlog_web.mortal_shell_2_releases import (
    GAME_NAME,
    INTERNAL_BUILD_ID,
    STEAM_BUILD_ID,
    release_root,
)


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
        # package and manifest. Normalized DataTable envelopes are the JSON
        # objects that carry an explicit rows array.
        if not isinstance(payload, dict) or "rows" not in payload:
            continue
        if "dataset" not in payload:
            raise CommandError(f"{path.name} has rows but no dataset identity")
        if str(payload.get("steam_build_id")) != STEAM_BUILD_ID:
            raise CommandError(f"{path.name} has the wrong Steam build")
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
        dataset_summary["file_count"] += 1
        dataset_summary["row_count"] += weapon_summary["weapon_count"]
        reference_catalog.append(weapon_summary["catalog_entry"])
        reference_catalog.sort(key=lambda row: (
            row["dataset"].casefold(), row["source_table"].casefold(),
            row["relative_path"],
        ))
        try:
            declared_datasets = int(manifest["ready_datasets"])
            declared_rows = int(manifest["ready_rows"])
        except (KeyError, TypeError, ValueError) as exc:
            raise CommandError(
                "Release manifest does not declare ready dataset totals"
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
        root = release_root().resolve()
        releases = (root / "releases").resolve()
        releases.mkdir(parents=True, exist_ok=True)
        destination = (releases / release_id).resolve()
        destination.relative_to(releases)
        if destination.exists():
            raise CommandError(f"Release is already installed: {release_id}")

        temporary = Path(tempfile.mkdtemp(prefix=".ms2-import-", dir=releases))
        try:
            total_bytes = _copy_release(source, temporary)
            derived_directory = temporary / "derived"
            derived_directory.mkdir(parents=True, exist_ok=True)
            catalog_content = json.dumps({
                "schema_version": 1,
                "game": GAME_NAME,
                "steam_build_id": STEAM_BUILD_ID,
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
                "internal_build_id": INTERNAL_BUILD_ID,
                "manifest_verified": True,
                "manifest_sha256": manifest_sha256,
                "imported_at": datetime.now(timezone.utc).isoformat(),
                "reference_status": "staged",
                "formula_validation_status": "unvalidated",
                "media_derivative_status": "pending",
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
