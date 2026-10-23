"""Verify and install the MS2 status-mitigation/weakness site handoff."""

from __future__ import annotations

import hashlib
import json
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
    "status_mitigation", "target_weakness_profiles", "target_profiles",
    "miniboss_profiles", "native_damage",
}


def _safe_relative(value):
    path = PurePosixPath(str(value or "").replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts:
        raise CommandError(f"Unsafe handoff path: {value}")
    relative = "/".join(part for part in path.parts if part not in ("", "."))
    if not relative.startswith("datasets/"):
        raise CommandError(f"Unexpected handoff path: {value}")
    parts = relative.split("/")
    if len(parts) < 3 or parts[1] not in ALLOWED_DATASETS:
        raise CommandError(f"Unexpected handoff dataset: {value}")
    return relative


def _json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CommandError(f"Invalid JSON in {path}: {exc}") from exc


class Command(BaseCommand):
    help = "Verify and activate the MS2 status/weakness supplement"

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
            raise CommandError("Status/weakness handoff identity failed validation")

        artifacts = {}
        for row in manifest.get("files") or []:
            if not isinstance(row, dict):
                continue
            raw_path = str(row.get("path") or "").replace("\\", "/")
            if not any(raw_path.startswith(f"datasets/{name}/") for name in ALLOWED_DATASETS):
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

        contract = _json(source / "datasets/status_mitigation/status_mitigation_contract.json")
        weaknesses = _json(source / "datasets/target_weakness_profiles/target_weakness_profiles.json")
        targets = _json(source / "datasets/target_profiles/published_target_profiles.json")
        minibosses = _json(source / "datasets/miniboss_profiles/published_miniboss_profiles.json")
        weakness_audit = _json(source / "datasets/target_weakness_profiles/target_weakness_audit.json")
        audit_public_count = int(weakness_audit.get("public_profile_count") or 0)
        audit_immune_count = int(
            weakness_audit.get("status_immune_profile_count") or 0
        )
        if (
            contract.get("dataset") != "ms2_status_mitigation_contract"
            or contract.get("verified_formula", {}).get("immunity_threshold") != "mitigation >= 1.0"
            or weaknesses.get("dataset") != "ms2_target_weakness_profiles"
            or weaknesses.get("published_target_count") != 52
            or targets.get("dataset") != "ms2_published_target_profiles"
            or minibosses.get("dataset") != "ms2_published_miniboss_profiles"
            or weakness_audit.get("passed") is not True
            or audit_public_count != 52
            or int(weakness_audit.get(
                "raw_status_mitigation_mislabeled_as_direct_damage_count"
            ) or 0) != 0
        ):
            raise CommandError("Status mitigation or weakness contract failed validation")
        published = [
            row for row in weaknesses.get("profiles") or []
            if isinstance(row, dict) and row.get("published") is True
        ]
        if len(published) != audit_public_count:
            raise CommandError("Published profile count does not match the audit")
        immune_profile_count = 0
        for row in published:
            declared = {
                str(status).strip()
                for status in row.get("immune_statuses") or []
                if str(status).strip()
            }
            resistance_immunities = {
                str(status.get("status") or "").strip()
                for status in row.get("status_resistances") or []
                if status.get("immune") is True
                and float(status.get("mitigation") or 0) >= 1.0
            }
            condition_immunities = {
                str(status.get("status_or_condition") or "").strip()
                for status in row.get("status_mitigations") or []
                if status.get("immune") is True
                and float(status.get("mitigation_value") or 0) >= 1.0
            }
            verified = (resistance_immunities | condition_immunities) - {""}
            if declared != verified:
                raise CommandError(
                    "Published immunity declarations do not match verified "
                    f"mitigation rows for {row.get('display_name') or 'a target'}"
                )
            immune_profile_count += bool(declared)
        if immune_profile_count != audit_immune_count:
            raise CommandError(
                "Published immunity profile count does not match the audit"
            )

        manifest_hash = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        supplement_id = f"{STEAM_BUILD_ID}-{manifest_hash[:12]}"
        root = release_root().resolve()
        supplements = (root / "supplements" / "status_weakness").resolve()
        target = supplements / supplement_id
        supplements.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            temporary = Path(tempfile.mkdtemp(prefix=".status-weakness-", dir=supplements))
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
        staged = root / ".status_weakness.json.tmp"
        staged.write_text(json.dumps({
            "supplement_id": supplement_id, "steam_build_id": STEAM_BUILD_ID,
        }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(staged, root / "status_weakness.json")
        self.stdout.write(self.style.SUCCESS(
            f"Activated MS2 status/weakness {supplement_id}: 52 public profiles, "
            f"{immune_profile_count} profiles with verified status immunities"
        ))
