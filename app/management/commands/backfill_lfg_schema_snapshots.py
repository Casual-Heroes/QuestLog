import json
from copy import deepcopy

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_db_session
from app.questlog_web.lfg_schema import (
    LFGSchemaError,
    ResolvedLFGSchema,
    resolve_lfg_schema,
    save_group_schema_snapshot,
    schema_checksum,
    normalize_game_key,
    validate_field_values,
    validate_schema,
)


def _preserve_historical_choices(schema, selections):
    """Expand only this group's snapshot when an old answer is no longer listed."""
    notes = []
    all_fields = schema.get("member_fields", []) + schema.get("group_fields", [])
    by_key = {field["key"]: field for field in all_fields}
    by_legacy = {str(field.get("legacy_key") or "").casefold(): field for field in all_fields}
    normalized = {normalize_game_key(key): value for key, value in selections.items()}
    for raw_key, raw_value in selections.items():
        field = by_key.get(normalize_game_key(raw_key)) or by_legacy.get(str(raw_key).casefold())
        if not field or not field.get("choices"):
            continue
        if isinstance(raw_value, list) and field.get("input") != "multi_select":
            field["input"] = "multi_select"
            field["max_selections"] = max(len(raw_value), int(field.get("max_selections") or 1))
            notes.append(f"Preserved historical multi-select behavior for {field['label']}")
        choices = field["choices"]
        if isinstance(choices, dict):
            parent = normalized.get(field.get("depends_on"))
            choices = choices.setdefault(str(parent), [])
        values = raw_value if isinstance(raw_value, list) else [raw_value]
        existing = {str(choice.get("value")) for choice in choices if isinstance(choice, dict)}
        for value in values:
            value = str(value)
            if value and value not in existing:
                choices.append({"value": value, "label": value, "legacy": True})
                notes.append(f"Preserved historical {field['label']} choice: {value}")
    if notes:
        schema.setdefault("migration_notes", []).extend(notes)
    return notes


class Command(BaseCommand):
    help = "Freeze a canonical schema onto older LFGs. Dry-run is the default."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--json", action="store_true", dest="as_json")

    def handle(self, *args, **options):
        report = {"mode": "apply" if options["apply"] else "dry-run", "groups": [], "conflicts": []}
        with get_db_session() as db:
            rows = db.execute(text(
                "SELECT g.id,g.game_name,g.community_id,g.role_schema,g.tanks_needed,"
                "g.healers_needed,g.dps_needed,g.support_needed,m.selections "
                "FROM web_lfg_groups g "
                "LEFT JOIN web_lfg_group_schema_snapshots s ON s.group_id=g.id "
                "LEFT JOIN web_lfg_members m ON m.group_id=g.id AND m.is_creator=1 "
                "WHERE s.group_id IS NULL ORDER BY g.id"
            )).fetchall()
            for row in rows:
                group_id, game_name, community_id = int(row[0]), row[1], row[2]
                resolved = resolve_lfg_schema(db, game_name, community_id)
                schema = deepcopy(resolved.schema)
                try:
                    legacy_roles = json.loads(row[3] or "[]")
                except (TypeError, ValueError):
                    legacy_roles = []
                if isinstance(legacy_roles, list) and legacy_roles:
                    capacities = {
                        "tank": int(row[4] or 0), "healer": int(row[5] or 0),
                        "dps": int(row[6] or 0), "support": int(row[7] or 0),
                    }
                    schema["roster_slots"] = [dict(slot, capacity=capacities.get(slot.get("slot"), 0)) for slot in legacy_roles if isinstance(slot, dict)]
                try:
                    schema = validate_schema(schema)
                    selections = json.loads(row[8] or "{}")
                    preserved = _preserve_historical_choices(schema, selections)
                    _, group_values = validate_field_values(schema, selections)
                except (TypeError, ValueError, LFGSchemaError) as error:
                    report["conflicts"].append({"group_id": group_id, "game_name": game_name, "reason": str(error)})
                    continue
                frozen = ResolvedLFGSchema(
                    resolved.game_key, schema, schema_checksum(schema),
                    "historical_backfill:" + resolved.resolved_from,
                    resolved.source_schema_id,
                )
                item = {
                    "group_id": group_id, "game_name": game_name,
                    "resolved_from": frozen.resolved_from,
                    "checksum": frozen.checksum,
                    "group_values": group_values,
                    "preserved_legacy_choices": preserved,
                }
                if options["apply"]:
                    item["saved"] = save_group_schema_snapshot(db, group_id, frozen, group_values)
                report["groups"].append(item)
            if options["apply"]:
                db.commit()
        if options["as_json"]:
            self.stdout.write(json.dumps(report, indent=2, sort_keys=True))
            return
        self.stdout.write(f"Mode: {report['mode']}")
        self.stdout.write(f"Groups ready: {len(report['groups'])}")
        self.stdout.write(f"Conflicts: {len(report['conflicts'])}")
        if not options["apply"]:
            self.stdout.write(self.style.WARNING("No snapshots were written. Re-run with --apply after review."))
