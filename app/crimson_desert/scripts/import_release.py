#!/usr/bin/env python3
"""Promote a verified Crimson Desert handoff into QuestLog's site feed.

The source handoff deliberately preserves many opaque and raw engine fields.
QuestLog preserves the richer structured equipment schema but only presents
fields approved by the handoff's ingest/calculation contracts. Unknown values
are never turned into zero.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sys
import zipfile


ARCHIVE_PREFIX = "./"
REQUIRED_BUILD = "1.0.0.2976"
REPORT_FILES = (
    "site/release-readiness.json",
    "site/ingest-contract.json",
    "site/verified-builder-calculation-contract.json",
    "site/catalog-audit.json",
    "site/remaining-gates.json",
    "site/site-manifest.json",
    "build-delta-2760-to-2976.json",
    "normalized/calculator-config.json",
    "normalized/domain-extraction-report.json",
)
ITEM_FEEDS = ("consumables", "materials", "tools")


def digest_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def digest_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def archive_name(path: str) -> str:
    return f"{ARCHIVE_PREFIX}{path}"


def read_json(archive: zipfile.ZipFile, path: str):
    return json.loads(archive.read(archive_name(path)))


def iter_jsonl(archive: zipfile.ZipFile, path: str):
    with archive.open(archive_name(path)) as handle:
        for raw in handle:
            if raw.strip():
                yield json.loads(raw)


def write_json(path: Path, value) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def write_jsonl(path: Path, rows) -> tuple[int, str]:
    path.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row, separators=(",", ":"), ensure_ascii=False))
            handle.write("\n")
            count += 1
    return count, digest_file(path)


def validate_manifest(archive: zipfile.ZipFile) -> dict:
    manifest = read_json(archive, "site/site-manifest.json")
    if manifest.get("build") != REQUIRED_BUILD:
        raise ValueError(
            f"Expected Crimson Desert {REQUIRED_BUILD}, got {manifest.get('build')}"
        )
    artifacts = {row["path"]: row for row in manifest.get("artifacts") or ()}
    required = {
        "site/builder-candidates.jsonl",
        "media/item-icon-manifest.jsonl",
        *(f"normalized/{name}.jsonl" for name in ITEM_FEEDS),
        *REPORT_FILES,
    }
    archive_paths = {
        name[len(ARCHIVE_PREFIX):] if name.startswith(ARCHIVE_PREFIX) else name
        for name in archive.namelist()
    }
    missing_from_archive = sorted(required - archive_paths)
    if missing_from_archive:
        raise ValueError(
            f"Archive is missing required artifacts: {', '.join(missing_from_archive)}"
        )
    # A manifest does not checksum itself, and this handoff intentionally omits
    # the policy-only ingest contract from its artifact inventory.
    checksummed = required - {"site/site-manifest.json", "site/ingest-contract.json"}
    missing = sorted(checksummed - artifacts.keys())
    if missing:
        raise ValueError(f"Manifest is missing required artifacts: {', '.join(missing)}")
    for path in sorted(checksummed):
        payload = archive.read(archive_name(path))
        actual = digest_bytes(payload)
        expected = artifacts[path].get("sha256")
        if actual != expected:
            raise ValueError(f"Checksum mismatch for {path}: {actual} != {expected}")
    return manifest


def compact_item(row: dict) -> dict:
    return {
        key: row.get(key)
        for key in (
            "key", "string_key", "item_name", "item_desc", "item_desc2",
            "max_stack_count", "item_tier", "price_list", "is_blocked",
            "is_editor_usable",
        )
    }


def compact_icon(row: dict) -> dict:
    export = row.get("export") or {}
    return {
        "export": {
            "webp": export.get("webp"),
            "webp_sha256": export.get("webp_sha256"),
        },
        "referencing_item_keys": list(row.get("referencing_item_keys") or ()),
    }


def validate_reused_icons(
    archive: zipfile.ZipFile,
    static_root: Path,
) -> tuple[int, int]:
    checked_paths = set()
    reference_count = 0
    for row in iter_jsonl(archive, "media/item-icon-manifest.jsonl"):
        export = row.get("export") or {}
        relative = str(export.get("webp") or "")
        expected = export.get("webp_sha256")
        if not relative.startswith("webp/") or not expected:
            continue
        reference_count += 1
        relative = relative[5:]
        if relative in checked_paths:
            continue
        checked_paths.add(relative)
        local = static_root / relative
        if not local.is_file():
            raise ValueError(f"Reusable icon is missing: {local}")
        if digest_file(local) != expected:
            raise ValueError(f"Reusable icon checksum mismatch: {local}")
    return len(checked_paths), reference_count


def promote(source: Path, output: Path, static_root: Path) -> dict:
    if output.exists():
        raise FileExistsError(f"Refusing to overwrite existing release directory: {output}")
    temporary = output.with_name(f".{output.name}.tmp")
    if temporary.exists():
        shutil.rmtree(temporary)
    temporary.mkdir(parents=True)
    try:
        with zipfile.ZipFile(source) as archive:
            manifest = validate_manifest(archive)
            unique_icons, icon_references = validate_reused_icons(archive, static_root)

            outputs = {}
            count, checksum = write_jsonl(
                temporary / "builder-candidates.jsonl",
                iter_jsonl(archive, "site/builder-candidates.jsonl"),
            )
            outputs["builder-candidates.jsonl"] = {"records": count, "sha256": checksum}

            for feed in ITEM_FEEDS:
                relative = f"normalized/{feed}.jsonl"
                count, checksum = write_jsonl(
                    temporary / relative,
                    (compact_item(row) for row in iter_jsonl(archive, relative)),
                )
                outputs[relative] = {"records": count, "sha256": checksum}

            count, checksum = write_jsonl(
                temporary / "item-icon-manifest.jsonl",
                (compact_icon(row) for row in iter_jsonl(
                    archive, "media/item-icon-manifest.jsonl"
                )),
            )
            outputs["item-icon-manifest.jsonl"] = {"records": count, "sha256": checksum}

            for source_path in REPORT_FILES:
                destination = temporary / Path(source_path).name
                destination.write_bytes(archive.read(archive_name(source_path)))
                outputs[destination.name] = {"sha256": digest_file(destination)}

            report = {
                "schema_version": 1,
                "product": "Crimson Desert",
                "build": REQUIRED_BUILD,
                "source_archive": source.name,
                "source_manifest_status": manifest.get("status"),
                "publication_profile": "verified_totals_only_no_community_estimates",
                "equipment_schema": "source structured records preserved",
                "outputs": outputs,
                "reused_icons": {
                    "unique_files": unique_icons,
                    "manifest_references": icon_references,
                    "static_root": str(static_root),
                    "validation": "all SHA-256 checks passed",
                },
            }
            write_json(temporary / "questlog-promotion-report.json", report)
        temporary.rename(output)
        return report
    except Exception:
        if temporary.exists():
            shutil.rmtree(temporary)
        raise


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("static_root", type=Path)
    args = parser.parse_args()
    report = promote(args.source.resolve(), args.output.resolve(), args.static_root.resolve())
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
