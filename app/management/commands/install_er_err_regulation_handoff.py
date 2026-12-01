"""Validate and atomically install the ER/ERR regulation-only handoff."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path, PurePosixPath
import shutil
import tempfile
import zipfile

from django.core.management.base import BaseCommand, CommandError

from app.questlog_web.er_err_regulation_release import (
    ARCHIVE_SHA256, CATEGORIES, RELEASE_ID, BASELINE_VERSIONS as VERSIONS, clear_release_cache,
    release_root,
)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _safe_member(info: zipfile.ZipInfo) -> bool:
    path = PurePosixPath(info.filename)
    mode = info.external_attr >> 16
    return (
        bool(info.filename)
        and not path.is_absolute()
        and ".." not in path.parts
        and "\\" not in info.filename
        and mode & 0o170000 != 0o120000
    )


class Command(BaseCommand):
    help = "Validate and install ER 1.17.3 / ERR 2.3.7.1 regulation exports."

    def add_arguments(self, parser):
        parser.add_argument("archive")
        parser.add_argument("--activate", action="store_true")

    def handle(self, *args, **options):
        archive = Path(options["archive"]).resolve()
        if not archive.is_file() or _sha256_file(archive) != ARCHIVE_SHA256:
            raise CommandError("The regulation handoff archive hash is not approved.")

        target = release_root()
        target.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(prefix=f".{RELEASE_ID}-", dir=target.parent))
        try:
            receipt = self._stage(archive, staging)
            (staging / "release.json").write_text(
                json.dumps(receipt, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
                encoding="utf-8",
            )
            staging.chmod(0o755)
            for path in staging.rglob("*"):
                path.chmod(0o755 if path.is_dir() else 0o644)

            if not options["activate"]:
                self.stdout.write(self.style.SUCCESS(
                    f"Validated {RELEASE_ID}; pass --activate to install it."
                ))
                return
            if target.exists():
                raise CommandError("The immutable regulation release already exists.")
            staging.rename(target)
            staging = None
            active = target.parents[1] / "active.json"
            temporary = active.with_suffix(".tmp")
            temporary.write_text(
                json.dumps({"release_id": RELEASE_ID}, separators=(",", ":")),
                encoding="utf-8",
            )
            temporary.replace(active)
            clear_release_cache()
            self.stdout.write(self.style.SUCCESS(f"Activated {RELEASE_ID}"))
        finally:
            if staging and staging.exists():
                shutil.rmtree(staging)

    def _stage(self, archive: Path, staging: Path) -> dict:
        with zipfile.ZipFile(archive) as bundle:
            infos = bundle.infolist()
            names = [info.filename for info in infos]
            if len(names) != len(set(names)) or any(not _safe_member(info) for info in infos):
                raise CommandError("The handoff contains duplicate or unsafe paths.")

            manifest = json.loads(bundle.read("manifest.json"))
            entries = manifest.get("files") or []
            if manifest.get("schema") != "questlog.site_handoff_manifest.v2":
                raise CommandError("Unexpected handoff manifest schema.")
            if {row.get("path") for row in entries} | {"manifest.json"} != set(names):
                raise CommandError("The handoff manifest does not cover every archive member.")
            for row in entries:
                content = bundle.read(row["path"])
                if (
                    len(content) != row.get("bytes")
                    or hashlib.sha256(content).hexdigest() != row.get("sha256")
                ):
                    raise CommandError(f"Handoff receipt mismatch: {row['path']}")

            handoff = json.loads(bundle.read("handoff.json"))
            validation = json.loads(bundle.read("validation.json"))
            if (
                handoff.get("schema") != "questlog.er_err.regulation_site_handoff.v2"
                or handoff.get("release_status") != "site_ready"
                or handoff.get("scope") != "regulation_only"
                or validation.get("pass") is not True
            ):
                raise CommandError("The regulation handoff did not pass its release gate.")
            games = {row.get("game"): row for row in handoff.get("games") or []}
            for game, version in VERSIONS.items():
                exports = games.get(game, {}).get("exports") or []
                if games.get(game, {}).get("version") != version:
                    raise CommandError(f"Unexpected {game} regulation version.")
                if {row.get("category") for row in exports} != CATEGORIES:
                    raise CommandError(f"Incomplete {game} regulation categories.")

            for name in names:
                destination = staging / name
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(bundle.read(name))

        return {
            "schema_version": 1,
            "release_id": RELEASE_ID,
            "archive_sha256": ARCHIVE_SHA256,
            "versions": VERSIONS,
            "category_count": len(CATEGORIES),
            "source_scope": "regulation_only",
            "preserved_assets": ["maps", "icons", "events", "localization"],
        }
