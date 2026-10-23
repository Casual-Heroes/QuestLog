"""Audit or apply ERR boss regions proven by GameAreaParam."""

import hashlib
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_engine
from app.elden_ring_reforged.regulation_regions import (
    corrected_registry_location,
    load_game_area_evidence,
    match_boss_evidence,
    normalized_boss_name,
    registry_key_location,
)


class Command(BaseCommand):
    help = (
        "Audit ERR boss locations/regions against a regulation-derived "
        "GameAreaParam XML export and optionally apply proven corrections."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--param-dir", required=True,
            help="Directory containing GameAreaParam.param.xml.",
        )
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--json", action="store_true", dest="as_json")

    def handle(self, *args, **options):
        source_path = Path(options["param_dir"]) / "GameAreaParam.param.xml"
        if not source_path.is_file():
            raise CommandError(f"Missing {source_path}")
        source_sha256 = hashlib.sha256(source_path.read_bytes()).hexdigest()
        evidence = load_game_area_evidence(source_path)

        result = {
            "source": str(source_path),
            "source_sha256": source_sha256,
            "named_regulation_encounters": len(evidence),
            "registry_rows": 0,
            "matched": 0,
            "unchanged": 0,
            "corrections": [],
            "unresolved": [],
            "applied_registry_rows": 0,
            "applied_session_rows": 0,
        }

        engine = get_engine()
        with engine.begin() as db:
            rows = db.execute(text("""
                SELECT id, boss_key, boss_name, location, region
                FROM sl_boss_registry
                WHERE game='elden_ring' AND game_mode='err'
                ORDER BY sort_order, boss_key
            """)).mappings().all()
            result["registry_rows"] = len(rows)
            name_counts = {}
            for registry_row in rows:
                name_key = normalized_boss_name(registry_row["boss_name"])
                name_counts[name_key] = name_counts.get(name_key, 0) + 1

            for row in rows:
                name_key = normalized_boss_name(row["boss_name"])
                matched = match_boss_evidence(
                    row["boss_name"], row["location"], evidence,
                    allow_unlocated_unique=name_counts[name_key] == 1,
                )
                if matched is None and name_counts[name_key] > 1:
                    # A corrected display location such as "Minor Erdtree" can
                    # be shared by several encounters. The immutable boss key
                    # retains the original regional location and keeps repeat
                    # audits deterministic without weakening duplicate-name
                    # matching.
                    key_location = registry_key_location(
                        row["boss_key"], row["boss_name"]
                    )
                    matched = match_boss_evidence(
                        row["boss_name"], key_location, evidence,
                        allow_unlocated_unique=False,
                    )
                if matched is None:
                    result["unresolved"].append({
                        "id": row["id"],
                        "key": row["boss_key"],
                        "name": row["boss_name"],
                        "location": row["location"],
                        "region": row["region"],
                    })
                    continue

                result["matched"] += 1
                corrected_location = corrected_registry_location(
                    row["boss_name"],
                    row["location"],
                    row["region"],
                    matched,
                )
                if (
                    corrected_location == (row["location"] or "")
                    and matched.region == (row["region"] or "")
                ):
                    result["unchanged"] += 1
                    continue

                correction = {
                    "id": row["id"],
                    "key": row["boss_key"],
                    "name": row["boss_name"],
                    "old_location": row["location"] or "",
                    "new_location": corrected_location,
                    "old_region": row["region"] or "",
                    "new_region": matched.region,
                    "game_area_param_id": matched.param_id,
                    "game_area_label": matched.area,
                }
                result["corrections"].append(correction)

                if options["apply"]:
                    updated = db.execute(text("""
                        UPDATE sl_boss_registry
                        SET location=:location, region=:region
                        WHERE id=:id
                          AND game='elden_ring' AND game_mode='err'
                    """), {
                        "id": row["id"],
                        "location": corrected_location,
                        "region": matched.region,
                    })
                    result["applied_registry_rows"] += updated.rowcount
                    session_updated = db.execute(text("""
                        UPDATE sl_session_bosses
                        SET location=:location, region=:region
                        WHERE boss_key=:boss_key
                          AND game='elden_ring' AND game_mode='err'
                    """), {
                        "boss_key": row["boss_key"],
                        "location": corrected_location,
                        "region": matched.region,
                    })
                    result["applied_session_rows"] += session_updated.rowcount

        if options["as_json"]:
            self.stdout.write(json.dumps(result, indent=2, sort_keys=True))
            return

        mode = "applied" if options["apply"] else "dry run"
        self.stdout.write(
            f"ERR boss region audit ({mode}): {result['matched']}/"
            f"{result['registry_rows']} registry rows matched to "
            f"{result['named_regulation_encounters']} named encounters."
        )
        self.stdout.write(
            f"Corrections={len(result['corrections'])}, "
            f"unchanged={result['unchanged']}, "
            f"unresolved={len(result['unresolved'])}."
        )
        if options["apply"]:
            self.stdout.write(
                f"Updated registry rows={result['applied_registry_rows']}, "
                f"existing run rows={result['applied_session_rows']}."
            )
