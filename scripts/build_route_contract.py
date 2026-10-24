#!/usr/bin/env python3
"""Snapshot matching Django routes before a structural app extraction."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "casualsite.settings")

import django  # noqa: E402

django.setup()

from django.urls import URLPattern, URLResolver, get_resolver  # noqa: E402


def route_rows(keyword: str | None = None):
    """Return stable public route identity, optionally filtered by a term."""
    keyword = (keyword or "").casefold()
    include_all = keyword in {"", "*"}
    rows = []

    def walk(patterns, prefix=""):
        for entry in patterns:
            route = f"{prefix}{entry.pattern}"
            if isinstance(entry, URLResolver):
                walk(entry.url_patterns, route)
                continue
            if not isinstance(entry, URLPattern):
                continue
            callback = getattr(entry.callback, "__module__", "")
            callback_name = getattr(entry.callback, "__name__", "")
            callback_path = f"{callback}.{callback_name}".strip(".")
            searchable = " ".join((route, entry.name or "", callback_path)).casefold()
            if include_all or keyword in searchable:
                rows.append({
                    "route": route,
                    "name": entry.name,
                })

    walk(get_resolver().url_patterns)
    return sorted(rows, key=lambda row: (row["route"], row["name"] or ""))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("keyword")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    rows = route_rows(args.keyword)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(rows, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {len(rows)} routes to {args.output}")


if __name__ == "__main__":
    main()
