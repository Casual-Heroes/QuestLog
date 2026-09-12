import json
import re
from collections import Counter
from pathlib import Path

from django.core.management.base import BaseCommand
from sqlalchemy import inspect, text

from app.db import get_engine
from app.questlog_web.lfg_schema import BUILTIN_SCHEMAS, schema_checksum, validate_schema


class Command(BaseCommand):
    help = "Inventory LFG template sources and report conflicts without writing data."

    def add_arguments(self, parser):
        parser.add_argument("--json", action="store_true", dest="as_json")

    def handle(self, *args, **options):
        root = Path(__file__).resolve().parents[2]
        create_template = root / "questlog_web" / "templates" / "questlog_web" / "lfg_create.html"
        detail_template = root / "questlog_web" / "templates" / "questlog_web" / "lfg_detail.html"
        browse_template = root / "questlog_web" / "templates" / "questlog_web" / "lfg_browse.html"
        dashboard_template = root / "questlog_web" / "templates" / "questlog_web" / "fluxer_guild_lfg.html"
        legacy_templates = {
            "create": create_template,
            "detail": detail_template,
            "browse": browse_template,
        }
        keys_by_surface = {}
        duplicate_keys_by_surface = {}
        for surface, template in legacy_templates.items():
            source = template.read_text(encoding="utf-8")
            template_block = source.split("const GAME_TEMPLATES = {", 1)[-1].split("\n};", 1)[0]
            keys = re.findall(r"^\s{2}([a-z][a-z0-9_]*):\s*\[", template_block, re.MULTILINE)
            keys_by_surface[surface] = keys
            duplicate_keys_by_surface[surface] = sorted(
                key for key, count in Counter(keys).items() if count > 1
            )
        duplicated_keys = sorted({
            key for keys in duplicate_keys_by_surface.values() for key in keys
        })

        builtin = {}
        validation_errors = {}
        for key, value in BUILTIN_SCHEMAS.items():
            try:
                clean = validate_schema(value)
                builtin[key] = {
                    "checksum": schema_checksum(clean),
                    "member_fields": len(clean["member_fields"]),
                    "group_fields": len(clean["group_fields"]),
                    "roster_slots": len(clean["roster_slots"]),
                }
            except Exception as error:
                validation_errors[key] = str(error)

        engine = get_engine()
        inspector = inspect(engine)
        table_names = set(inspector.get_table_names())
        canonical_tables = {
            name: name in table_names for name in (
                "web_lfg_game_schemas", "web_lfg_community_game_schemas",
                "web_lfg_group_schema_snapshots", "web_lfg_schema_revisions",
            )
        }
        counts = {}
        with engine.connect() as connection:
            for name, present in canonical_tables.items():
                counts[name] = int(connection.execute(text(f"SELECT COUNT(*) FROM {name}")).scalar() or 0) if present else 0
            if canonical_tables["web_lfg_group_schema_snapshots"] and "web_lfg_groups" in table_names:
                counts["groups_without_snapshot"] = int(connection.execute(text(
                    "SELECT COUNT(*) FROM web_lfg_groups g LEFT JOIN web_lfg_group_schema_snapshots s "
                    "ON s.group_id=g.id WHERE s.group_id IS NULL"
                )).scalar() or 0)

        report = {
            "writes_performed": False,
            "sources": {
                "questlog_create_template": str(create_template),
                "questlog_detail_template": str(detail_template),
                "questlog_browse_template": str(browse_template),
                "questlog_dashboard_template": str(dashboard_template),
                "canonical_builtin_catalog": "app.questlog_web.lfg_schema.BUILTIN_SCHEMAS",
                "warden": "Per-guild LFGGame.custom_options (import separately; never overwritten)",
            },
            "legacy_template_keys": keys_by_surface["create"],
            "legacy_template_keys_by_surface": keys_by_surface,
            "duplicate_legacy_template_keys": duplicated_keys,
            "duplicate_legacy_template_keys_by_surface": duplicate_keys_by_surface,
            "known_conflicts": ([] if not duplicated_keys else [
                "A repeated legacy GAME_TEMPLATES key can silently replace the earlier fallback definition.",
            ]),
            "builtin_schemas": builtin,
            "validation_errors": validation_errors,
            "canonical_tables": canonical_tables,
            "database_counts": counts,
        }
        if options["as_json"]:
            self.stdout.write(json.dumps(report, indent=2, sort_keys=True))
            return
        self.stdout.write("LFG template audit (read only)")
        self.stdout.write(f"Canonical built-ins: {len(builtin)}")
        self.stdout.write(f"Duplicate legacy keys: {', '.join(duplicated_keys) or 'none'}")
        for conflict in report["known_conflicts"]:
            self.stdout.write(self.style.WARNING("- " + conflict))
        if validation_errors:
            for key, error in validation_errors.items():
                self.stdout.write(self.style.ERROR(f"{key}: {error}"))
