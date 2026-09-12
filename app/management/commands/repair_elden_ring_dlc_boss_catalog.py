"""Replace internal DLC actor rows with the player-facing encounter catalog."""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_engine


CATALOG_PATH = (
    Path(__file__).resolve().parents[2]
    / "questlog_web" / "data" / "elden_ring_dlc_bosses_v1.json"
)
MODE_LAYOUT = {
    "vanilla": {"base_count": 190},
    "err": {"base_count": 184},
}
REGION = "Shadow of the Erdtree"


def _load_catalog():
    payload = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    rows = []
    for name, location, tier in payload.get("bosses") or []:
        rows.append({
            "key": f"{name} ({location})",
            "name": name,
            "location": location,
            "region": REGION,
            "tier": tier,
        })
    if len(rows) != 46 or len({row["key"] for row in rows}) != len(rows):
        raise CommandError("The DLC encounter catalog must contain 46 unique keys.")
    return rows


class Command(BaseCommand):
    help = (
        "Audit or replace ER/ERR DLC registry and unstarted journey rows with "
        "the player-facing encounter catalog. Refuses to overwrite progress."
    )

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--json", action="store_true", dest="as_json")

    def handle(self, *args, **options):
        catalog = _load_catalog()
        result = {
            "catalog_rows": len(catalog),
            "modes": {},
            "blocked_selected_runs": 0,
            "blocked_death_keys": 0,
            "applied": False,
        }

        with get_engine().begin() as db:
            old_keys = set()
            for mode, layout in MODE_LAYOUT.items():
                start = layout["base_count"]
                end = start + len(catalog) - 1
                registry = db.execute(text("""
                    SELECT boss_key FROM sl_boss_registry
                    WHERE game='elden_ring' AND game_mode=:mode
                      AND sort_order BETWEEN :start AND :end
                """), {"mode": mode, "start": start, "end": end}).fetchall()
                old_keys.update(row[0] for row in registry)
                session_progress = db.execute(text("""
                    SELECT COUNT(*) FROM sl_session_bosses
                    WHERE game='elden_ring' AND game_mode=:mode
                      AND display_order BETWEEN :display_start AND :display_end
                      AND is_defeated=1
                """), {
                    "mode": mode,
                    "display_start": start + 1,
                    "display_end": end + 1,
                }).scalar() or 0
                result["modes"][mode] = {
                    "existing_registry_rows": len(registry),
                    "defeated_session_rows": int(session_progress),
                }

            selected = db.execute(text("""
                SELECT last_attempted_boss_key FROM sl_collection_sessions
                WHERE last_attempted_boss_key IS NOT NULL
            """)).fetchall()
            death_keys = db.execute(text("""
                SELECT DISTINCT boss_key FROM sl_death_events
                WHERE boss_key IS NOT NULL
            """)).fetchall()
            result["blocked_selected_runs"] = sum(
                row[0] in old_keys for row in selected
            )
            result["blocked_death_keys"] = sum(
                row[0] in old_keys for row in death_keys
            )
            defeated = sum(
                mode["defeated_session_rows"] for mode in result["modes"].values()
            )
            if options["apply"] and (
                defeated or result["blocked_selected_runs"]
                or result["blocked_death_keys"]
            ):
                raise CommandError(
                    "Refusing catalog replacement because DLC progress, an active "
                    "selection, or attributed death history would be overwritten."
                )

            if options["apply"]:
                for mode, layout in MODE_LAYOUT.items():
                    start = layout["base_count"]
                    end = start + len(catalog) - 1
                    db.execute(text("""
                        DELETE FROM sl_boss_registry
                        WHERE game='elden_ring' AND game_mode=:mode
                          AND sort_order BETWEEN :start AND :end
                    """), {"mode": mode, "start": start, "end": end})
                    for offset, row in enumerate(catalog):
                        db.execute(text("""
                            INSERT INTO sl_boss_registry
                                (game, game_mode, boss_key, boss_name, location,
                                 region, tier, sort_order)
                            VALUES
                                ('elden_ring', :mode, :key, :name, :location,
                                 :region, :tier, :sort_order)
                        """), {
                            "mode": mode,
                            **row,
                            "sort_order": start + offset,
                        })
                    db.execute(text("""
                        DELETE FROM sl_session_bosses
                        WHERE game='elden_ring' AND game_mode=:mode
                          AND display_order BETWEEN :display_start AND :display_end
                          AND is_defeated=0
                    """), {
                        "mode": mode,
                        "display_start": start + 1,
                        "display_end": end + 1,
                    })
                    db.execute(text("""
                        INSERT IGNORE INTO sl_session_bosses
                            (session_id, boss_key, boss_name, location, region,
                             tier, game, game_mode, is_defeated, display_order)
                        SELECT s.id, r.boss_key, r.boss_name, r.location, r.region,
                               r.tier, r.game, r.game_mode, 0, r.sort_order + 1
                        FROM sl_collection_sessions s
                        JOIN sl_boss_registry r
                          ON r.game='elden_ring' AND r.game_mode=:mode
                         AND r.sort_order BETWEEN :start AND :end
                        WHERE s.game='elden_ring' AND s.game_mode=:mode
                          AND COALESCE(s.is_archived,0) != 2
                    """), {"mode": mode, "start": start, "end": end})
                result["applied"] = True

        if options["as_json"]:
            self.stdout.write(json.dumps(result, indent=2, sort_keys=True))
            return
        action = "Applied" if result["applied"] else "Dry run"
        self.stdout.write(
            f"{action}: {len(catalog)} player-facing DLC encounters; "
            f"selected blockers={result['blocked_selected_runs']}; "
            f"death-history blockers={result['blocked_death_keys']}."
        )
