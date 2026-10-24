#!/usr/bin/env python3
"""Snapshot first-party Django template loader names before app extraction."""

from __future__ import annotations

import argparse
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def template_roots() -> list[Path]:
    """Return each first-party template root once, in stable path order."""
    candidates = [ROOT / "app" / "templates"]
    candidates.extend((ROOT / "app").glob("*/templates"))
    return sorted(
        {path.resolve() for path in candidates if path.is_dir()},
        key=lambda path: path.as_posix(),
    )


def template_locations() -> dict[str, list[str]]:
    """Map loader-visible names to their repository-relative source files."""
    locations: dict[str, list[str]] = defaultdict(list)
    for template_root in template_roots():
        for path in sorted(template_root.rglob("*")):
            if not path.is_file():
                continue
            name = path.relative_to(template_root).as_posix()
            locations[name].append(path.relative_to(ROOT).as_posix())
    return dict(sorted(locations.items()))


def template_names() -> list[str]:
    return sorted(template_locations())


def duplicate_template_names() -> dict[str, list[str]]:
    return {
        name: paths
        for name, paths in template_locations().items()
        if len(paths) > 1
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    names = template_names()
    duplicates = duplicate_template_names()
    if duplicates:
        details = "\n".join(
            f"{name}: {', '.join(paths)}"
            for name, paths in duplicates.items()
        )
        raise SystemExit(f"Duplicate template loader names found:\n{details}")
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(names, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {len(names)} templates to {args.output}")


if __name__ == "__main__":
    main()
