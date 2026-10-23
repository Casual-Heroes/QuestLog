#!/usr/bin/env python3
"""Build the reviewable ER magic acquisition catalog from reference CSVs."""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import re


SOURCE_REPOSITORY = "https://github.com/hakkache/EldenRingDataE2Project"
SOURCE_COMMIT = "f9bcfcc8b1c2d8b12086052281b779c467d6bb0d"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    records = []
    for filename, spell_type in (
        ("sorceries.csv", "Sorcery"),
        ("incantations.csv", "Incantation"),
    ):
        with (args.source / filename).open(encoding="utf-8-sig", newline="") as handle:
            for row in csv.DictReader(handle):
                name = str(row.get("name") or "").strip()
                acquisition = str(row.get("location") or "").strip()
                if not name or not acquisition:
                    continue
                acquisition = re.sub(
                    r"\[[^\]]*map[^\]]*\]",
                    "",
                    acquisition,
                    flags=re.IGNORECASE,
                ).strip()
                records.append({
                    "name": name,
                    "spell_type": spell_type,
                    "acquisition": acquisition,
                })
    payload = {
        "schema_version": 1,
        "source_repository": SOURCE_REPOSITORY,
        "source_commit": SOURCE_COMMIT,
        "records": sorted(records, key=lambda row: row["name"].casefold()),
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"Wrote {len(records)} magic acquisition records to {args.output}")


if __name__ == "__main__":
    main()
