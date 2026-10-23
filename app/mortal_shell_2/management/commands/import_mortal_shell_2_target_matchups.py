"""Verify and install the MS2 target-adjusted matchup handoff."""

from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import shutil
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from django.core.management.base import BaseCommand, CommandError

from app.mortal_shell_2.mortal_shell_2_releases import (
    GAME_NAME, INTERNAL_BUILD_ID, STEAM_BUILD_ID, active_release, release_root,
)


ALLOWED_DATASETS = {
    "attack_events", "miniboss_profiles", "native_damage",
    "target_adjustments", "target_profiles", "target_weakness_profiles",
    "weapon_combat",
}


def _json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CommandError(f"Invalid JSON in {path}") from exc


def _safe_relative(value):
    path = PurePosixPath(str(value or "").replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts:
        raise CommandError(f"Unsafe handoff path: {value}")
    relative = "/".join(part for part in path.parts if part not in ("", "."))
    parts = relative.split("/")
    if (
        len(parts) < 3 or parts[0] != "datasets"
        or parts[1] not in ALLOWED_DATASETS
    ):
        raise CommandError(f"Unexpected handoff dataset: {value}")
    return relative


class Command(BaseCommand):
    help = "Verify and activate the MS2 target-adjusted matchup supplement"

    def add_arguments(self, parser):
        parser.add_argument("source", type=Path)

    def handle(self, *args, **options):
        active = active_release()
        if not active or str(active.get("steam_build_id")) != STEAM_BUILD_ID:
            raise CommandError("Activate the matching full Mortal Shell II release first")

        source = options["source"].resolve()
        manifest_path = source / "release_manifest.json"
        manifest = _json(manifest_path)
        if (
            manifest.get("dataset") != "ms2_site_handoff"
            or int(manifest.get("schema_version") or 0) != 5
            or manifest.get("game") != GAME_NAME
            or str(manifest.get("steam_build_id")) != STEAM_BUILD_ID
            or manifest.get("engine_build") != INTERNAL_BUILD_ID
            or manifest.get("forbidden_archive_count") != 0
        ):
            raise CommandError("Target-adjustment handoff identity failed validation")

        artifacts = {}
        for row in manifest.get("files") or []:
            if not isinstance(row, dict):
                continue
            raw_path = str(row.get("path") or "").replace("\\", "/")
            if not any(
                raw_path.startswith(f"datasets/{name}/")
                for name in ALLOWED_DATASETS
            ):
                continue
            relative = _safe_relative(raw_path)
            path = (source / relative).resolve()
            try:
                path.relative_to(source)
                content = path.read_bytes()
                expected_bytes = int(row["bytes"])
                expected_hash = str(row["sha256"])
            except (OSError, KeyError, TypeError, ValueError) as exc:
                raise CommandError(f"Could not verify {relative}") from exc
            digest = hashlib.sha256(content).hexdigest()
            if len(content) != expected_bytes or digest != expected_hash:
                raise CommandError(f"Checksum or size mismatch for {relative}")
            artifacts[relative] = {"bytes": len(content), "sha256": digest}

        disk_files = {
            path.relative_to(source).as_posix()
            for name in ALLOWED_DATASETS
            for path in (source / "datasets" / name).rglob("*") if path.is_file()
        }
        if not artifacts or set(artifacts) != disk_files:
            raise CommandError("Manifest does not exactly cover the supplied datasets")

        contract = _json(
            source / "datasets/target_adjustments/target_adjustment_contract.json"
        )
        bosses = _json(
            source / "datasets/target_profiles/published_target_profiles.json"
        )
        minibosses = _json(
            source / "datasets/miniboss_profiles/published_miniboss_profiles.json"
        )
        native_formula = _json(
            source / "datasets/native_damage/native_damage_formula.json"
        )
        matrix_summary = _json(
            source / "datasets/native_damage/boss_adjusted_matchups.json"
        )
        if (
            contract.get("dataset") != "ms2_target_adjustment_contract"
            or contract.get("native_damage_order_verified") is not True
            or int(contract.get("profile_count") or 0) != 53
            or int(contract.get("published_profile_count") or 0) != 52
            or native_formula.get("dataset") != "ms2_native_damage_formula"
            or native_formula.get("status") != "native-order-verified"
            or matrix_summary.get("dataset") != "ms2_boss_adjusted_matchups"
            or int(matrix_summary.get("row_count") or 0) != 5985
            or matrix_summary.get("remaining_calculation_gates") != []
        ):
            raise CommandError("Target-adjustment calculation contract failed validation")

        profiles = []
        for payload, dataset in (
            (bosses, "ms2_published_target_profiles"),
            (minibosses, "ms2_published_miniboss_profiles"),
        ):
            rows = payload.get("profiles")
            if (
                payload.get("dataset") != dataset
                or not isinstance(rows, list)
                or payload.get("target_count") != len(rows)
            ):
                raise CommandError("Published target profile envelope is invalid")
            published = [row for row in rows if row.get("published") is True]
            if payload.get("published_target_count") != len(published):
                raise CommandError("Published target count does not match its profiles")
            profiles.extend(published)
        if len(profiles) != 52:
            raise CommandError("The handoff must contain 52 published target profiles")
        for profile in profiles:
            adjustment = profile.get("target_adjustment") or {}
            baseline = next((
                row for row in profile.get("damage_contexts") or []
                if row.get("context_id") == "baseline"
            ), None)
            if (
                profile.get("target_adjusted_damage_ready") is not True
                or adjustment.get("ready") is not True
                or adjustment.get("native_order_verified") is not True
                or not isinstance(baseline, dict)
                or baseline.get("final_multiplier") is None
            ):
                raise CommandError("A published target is not adjustment-ready")

        matrix_path = source / "datasets/native_damage/boss_adjusted_matchups.csv"
        try:
            with matrix_path.open("r", encoding="utf-8-sig", newline="") as handle:
                matrix = list(csv.DictReader(handle))
        except (OSError, UnicodeDecodeError, csv.Error) as exc:
            raise CommandError("Could not read the target-adjusted matrix") from exc
        if len(matrix) != int(matrix_summary["row_count"]):
            raise CommandError("Target-adjusted matrix row count does not match")
        for row in matrix:
            try:
                expected = (
                    float(row["neutral_damage"])
                    * (1 + float(row["incoming_damage_multiplayer"]))
                    * (1 - float(row["damage_reduction"]))
                )
                actual = float(row["final_damage"])
            except (KeyError, TypeError, ValueError) as exc:
                raise CommandError("Target-adjusted matrix has an invalid row") from exc
            if not math.isclose(actual, expected, rel_tol=1e-6, abs_tol=1e-6):
                raise CommandError("Target-adjusted matrix violates the native formula")

        manifest_hash = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        supplement_id = f"{STEAM_BUILD_ID}-{manifest_hash[:12]}"
        root = release_root().resolve()
        supplements = (root / "supplements" / "target_matchups").resolve()
        target = supplements / supplement_id
        supplements.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            temporary = Path(tempfile.mkdtemp(prefix=".target-matchups-", dir=supplements))
            try:
                for relative in artifacts:
                    destination = temporary / relative
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source / relative, destination)
                metadata = {
                    "supplement_id": supplement_id,
                    "steam_build_id": STEAM_BUILD_ID,
                    "manifest_verified": True,
                    "manifest_sha256": manifest_hash,
                    "artifacts": artifacts,
                    "imported_at": datetime.now(timezone.utc).isoformat(),
                }
                (temporary / "supplement.json").write_text(
                    json.dumps(metadata, indent=2, sort_keys=True) + "\n",
                    encoding="utf-8",
                )
                os.replace(temporary, target)
            finally:
                if temporary.exists():
                    shutil.rmtree(temporary)
        else:
            metadata = _json(target / "supplement.json")
            if metadata.get("manifest_sha256") != manifest_hash:
                raise CommandError("Installed supplement ID has conflicting content")

        staged = root / ".target_matchups.json.tmp"
        staged.write_text(json.dumps({
            "supplement_id": supplement_id,
            "steam_build_id": STEAM_BUILD_ID,
        }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(staged, root / "target_matchups.json")
        self.stdout.write(self.style.SUCCESS(
            f"Activated MS2 target matchups {supplement_id}: "
            "52 target profiles and 5,985 verified matrix rows"
        ))
