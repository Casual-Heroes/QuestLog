"""Verify and install the build-scoped MS2 shell-health supplement."""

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
    STEAM_BUILD_ID, active_release, release_root,
)


EXPECTED_FILES = {
    "audit.json",
    "shell_health_by_level.csv",
    "shell_health_progression.json",
    "stacking_rules.json",
}


def _safe_name(value):
    path = PurePosixPath(str(value or "").replace("\\", "/"))
    if path.is_absolute() or ".." in path.parts or len(path.parts) != 1:
        raise CommandError(f"Unsafe supplement path: {value}")
    return path.name


def _json(path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CommandError(f"Invalid JSON in {path.name}: {exc}") from exc


class Command(BaseCommand):
    help = "Verify and activate an MS2 shell-health progression supplement"

    def add_arguments(self, parser):
        parser.add_argument("source", type=Path)

    def handle(self, *args, **options):
        active = active_release()
        if not active or str(active.get("steam_build_id")) != STEAM_BUILD_ID:
            raise CommandError(
                "Activate the matching full Mortal Shell II release first"
            )
        source = options["source"].resolve()
        package = source / "datasets" / "shell_health_progression"
        manifest_path = package / "manifest.json"
        handoff_path = source / "handoff.json"
        if not manifest_path.is_file() or not handoff_path.is_file():
            raise CommandError("Source is not the shell-health site handoff")
        manifest = _json(manifest_path)
        handoff = _json(handoff_path)
        if (
            manifest.get("dataset") != "shell_health_progression"
            or int(manifest.get("schema_version") or 0) != 1
            or str(manifest.get("steam_build_id")) != STEAM_BUILD_ID
            or str(handoff.get("steam_build_id")) != STEAM_BUILD_ID
        ):
            raise CommandError("Shell-health handoff identity does not match the active build")

        artifacts = {}
        for row in manifest.get("files") or []:
            if not isinstance(row, dict):
                raise CommandError("Invalid shell-health manifest entry")
            name = _safe_name(row.get("path"))
            path = package / name
            try:
                content = path.read_bytes()
                declared_bytes = int(row.get("bytes"))
            except (OSError, TypeError, ValueError) as exc:
                raise CommandError(f"Could not verify {name}") from exc
            digest = hashlib.sha256(content).hexdigest()
            if len(content) != declared_bytes or digest != str(row.get("sha256")):
                raise CommandError(f"Checksum or size mismatch for {name}")
            artifacts[name] = {"bytes": len(content), "sha256": digest}
        if set(artifacts) != EXPECTED_FILES:
            raise CommandError("Shell-health manifest does not declare the expected file set")

        progression = _json(package / "shell_health_progression.json")
        stacking = _json(package / "stacking_rules.json")
        audit = _json(package / "audit.json")
        shells = progression.get("shells") or []
        if (
            progression.get("dataset") != "ms2_shell_health_progression"
            or str(progression.get("steam_build_id")) != STEAM_BUILD_ID
            or progression.get("maximum_gloom_level") != 21
            or progression.get("playable_shell_count") != 8
            or len(shells) != 8
            or str(stacking.get("steam_build_id")) != STEAM_BUILD_ID
            or (stacking.get("leech") or {}).get("stack_cap") != 200
            or (stacking.get("executioner") or {}).get("stack_cap") != 100
            or audit != {
                "passed": True, "shells": 8, "level_rows": 168,
                "max_level": 21, "leech_cap": 200,
                "executioner_cap": 100,
            }
        ):
            raise CommandError("Shell-health formulas or stack caps failed validation")
        identities = set()
        for shell in shells:
            identity = str(shell.get("shell_id") or "")
            levels = shell.get("health_by_gloom_level") or []
            if (
                not identity or identity in identities or len(levels) != 21
                or [row.get("gloom_level") for row in levels] != list(range(1, 22))
                or float(levels[0].get("max_shell_health")) != float(shell.get("base_shell_health"))
            ):
                raise CommandError("A shell has invalid level progression")
            identities.add(identity)

        manifest_digest = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
        supplement_id = f"{STEAM_BUILD_ID}-{manifest_digest[:12]}"
        root = release_root().resolve()
        supplements = (root / "supplements" / "shell_health").resolve()
        target = supplements / supplement_id
        supplements.mkdir(parents=True, exist_ok=True)
        if target.exists():
            metadata = _json(target / "supplement.json")
            if metadata.get("manifest_sha256") != manifest_digest:
                raise CommandError("Installed supplement ID has conflicting content")
        else:
            temporary = Path(tempfile.mkdtemp(prefix=".shell-health-", dir=supplements))
            try:
                for name in EXPECTED_FILES:
                    shutil.copy2(package / name, temporary / name)
                metadata = {
                    "supplement_id": supplement_id,
                    "steam_build_id": STEAM_BUILD_ID,
                    "manifest_verified": True,
                    "manifest_sha256": manifest_digest,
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
        pointer = root / "shell_health.json"
        staged = root / ".shell_health.json.tmp"
        staged.write_text(json.dumps({
            "supplement_id": supplement_id,
            "steam_build_id": STEAM_BUILD_ID,
        }, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(staged, pointer)
        self.stdout.write(self.style.SUCCESS(
            f"Activated MS2 shell health {supplement_id}: 8 shells, 168 level rows; "
            "Leech cap 200; Slaughterer cap 100"
        ))
