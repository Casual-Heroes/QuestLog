import json
import time
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import inspect, text

from app.db import get_engine
from app.questlog_web.lfg_portability_schema import ensure_lfg_portability_schema
from app.questlog_web.lfg_schema import (
    BUILTIN_SCHEMAS,
    canonical_json,
    legacy_warden_schema,
    normalize_game_key,
    schema_checksum,
    validate_schema,
)


class Command(BaseCommand):
    help = "Stage canonical LFG schemas. Dry-run is the default and legacy rows are never overwritten."

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true", help="Write missing schemas after showing the plan.")
        parser.add_argument("--warden-export", type=Path, help="JSON export of Warden LFGGame rows.")
        parser.add_argument("--json", action="store_true", dest="as_json")

    def _load_warden(self, path):
        if not path:
            return []
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as error:
            raise CommandError(f"Could not read Warden export: {error}")
        rows = payload.get("games", payload) if isinstance(payload, dict) else payload
        if not isinstance(rows, list):
            raise CommandError("Warden export must be a list or an object containing a games list")
        return rows

    def handle(self, *args, **options):
        apply_changes = options["apply"]
        warden_rows = self._load_warden(options.get("warden_export"))
        engine = get_engine()
        existing_tables = set(inspect(engine).get_table_names())
        plan = {"mode": "apply" if apply_changes else "dry-run", "globals": [], "community_overrides": [], "conflicts": []}

        with engine.begin() as connection:
            if apply_changes:
                ensure_lfg_portability_schema(connection)
                existing_tables.update({"web_lfg_game_schemas", "web_lfg_community_game_schemas", "web_lfg_group_schema_snapshots"})

            for key, raw_schema in BUILTIN_SCHEMAS.items():
                schema = validate_schema(raw_schema)
                existing = None
                if "web_lfg_game_schemas" in existing_tables:
                    existing = connection.execute(text(
                        "SELECT id,source_type,schema_version,schema_json,schema_checksum "
                        "FROM web_lfg_game_schemas WHERE game_key=:key LIMIT 1"
                    ), {"key": key}).fetchone()
                if not existing:
                    action = "insert"
                elif existing[1] == "questlog_builtin" and existing[4] != schema_checksum(schema):
                    action = "update-owned-builtin"
                else:
                    action = "keep-existing"
                plan["globals"].append({"game_key": key, "game_name": schema["game_name"], "action": action, "checksum": schema_checksum(schema)})
                if apply_changes and not existing:
                    now = int(time.time())
                    connection.execute(text(
                        "INSERT INTO web_lfg_game_schemas "
                        "(game_key,game_name,schema_version,schema_json,schema_checksum,source_type,source_ref,is_active,created_at,updated_at) "
                        "VALUES (:key,:name,:version,:schema,:checksum,'questlog_builtin',:source,1,:now,:now)"
                    ), {"key": key, "name": schema["game_name"], "version": schema["version"],
                        "schema": canonical_json(schema), "checksum": schema_checksum(schema),
                        "source": "app.questlog_web.lfg_schema", "now": now})
                elif apply_changes and action == "update-owned-builtin":
                    now = int(time.time())
                    connection.execute(text(
                        "INSERT INTO web_lfg_schema_revisions "
                        "(schema_scope,source_schema_id,schema_version,schema_json,schema_checksum,change_reason,archived_at) "
                        "VALUES ('global',:id,:version,:schema,:checksum,:reason,:now)"
                    ), {"id": int(existing[0]), "version": int(existing[2]), "schema": existing[3],
                        "checksum": existing[4], "reason": "Updated QuestLog-owned built-in catalog", "now": now})
                    connection.execute(text(
                        "UPDATE web_lfg_game_schemas SET game_name=:name,schema_version=:version,"
                        "schema_json=:schema,schema_checksum=:checksum,updated_at=:now WHERE id=:id"
                    ), {"id": int(existing[0]), "name": schema["game_name"], "version": schema["version"],
                        "schema": canonical_json(schema), "checksum": schema_checksum(schema), "now": now})

            for row in warden_rows:
                if not isinstance(row, dict):
                    plan["conflicts"].append({"reason": "non-object Warden row preserved but not imported"})
                    continue
                game_name = row.get("game_name") or row.get("name")
                guild_id = str(row.get("guild_id") or "")
                if not game_name or not guild_id:
                    plan["conflicts"].append({"game_name": game_name, "guild_id": guild_id, "reason": "missing game_name or guild_id"})
                    continue
                communities = connection.execute(text(
                    "SELECT id FROM web_communities WHERE platform_id=:guild_id AND is_active=1 ORDER BY id"
                ), {"guild_id": guild_id}).fetchall()
                if not communities:
                    plan["conflicts"].append({"game_name": game_name, "guild_id": guild_id, "reason": "no matching QuestLog community; row not discarded"})
                    continue
                schema = legacy_warden_schema(game_name, row)
                for community in communities:
                    community_id = int(community[0])
                    key = normalize_game_key(game_name)
                    existing = None
                    if "web_lfg_community_game_schemas" in existing_tables:
                        existing = connection.execute(text(
                            "SELECT id,source_type,schema_version,schema_json,schema_checksum "
                            "FROM web_lfg_community_game_schemas WHERE community_id=:community AND game_key=:key LIMIT 1"
                        ), {"community": community_id, "key": key}).fetchone()
                    if not existing:
                        action = "insert"
                    elif existing[1] == "warden_import" and existing[4] != schema_checksum(schema):
                        action = "update-warden-import"
                    else:
                        action = "keep-existing"
                    plan["community_overrides"].append({"community_id": community_id, "guild_id": guild_id, "game_key": key, "game_name": game_name, "action": action, "checksum": schema_checksum(schema)})
                    if apply_changes and not existing:
                        now = int(time.time())
                        connection.execute(text(
                            "INSERT INTO web_lfg_community_game_schemas "
                            "(community_id,game_key,game_name,schema_version,schema_json,schema_checksum,source_type,source_ref,legacy_payload,migration_notes,is_active,created_at,updated_at) "
                            "VALUES (:community,:key,:name,:version,:schema,:checksum,'warden_import',:source,:legacy,:notes,1,:now,:now)"
                        ), {"community": community_id, "key": key, "name": str(game_name)[:200],
                            "version": schema["version"], "schema": canonical_json(schema), "checksum": schema_checksum(schema),
                            "source": f"warden:lfg_games:{row.get('id', 'unknown')}",
                            "legacy": json.dumps(row, sort_keys=True, default=str),
                            "notes": "Imported without changing or deleting the Warden source row.", "now": now})
                    elif apply_changes and action == "update-warden-import":
                        now = int(time.time())
                        connection.execute(text(
                            "INSERT INTO web_lfg_schema_revisions "
                            "(schema_scope,source_schema_id,schema_version,schema_json,schema_checksum,change_reason,archived_at) "
                            "VALUES ('community',:id,:version,:schema,:checksum,'Refreshed non-destructive Warden import',:now)"
                        ), {"id": existing[0], "version": existing[2], "schema": existing[3],
                            "checksum": existing[4], "now": now})
                        connection.execute(text(
                            "UPDATE web_lfg_community_game_schemas SET game_name=:name,schema_version=:version,"
                            "schema_json=:schema,schema_checksum=:checksum,source_ref=:source,legacy_payload=:legacy,"
                            "migration_notes=:notes,is_active=1,updated_at=:now WHERE id=:id"
                        ), {"id": existing[0], "name": str(game_name)[:200], "version": schema["version"],
                            "schema": canonical_json(schema), "checksum": schema_checksum(schema),
                            "source": f"warden:lfg_games:{row.get('id', 'unknown')}",
                            "legacy": json.dumps(row, sort_keys=True, default=str),
                            "notes": "Refreshed from Warden without changing or deleting the source row.", "now": now})

        if options["as_json"]:
            self.stdout.write(json.dumps(plan, indent=2, sort_keys=True))
            return
        self.stdout.write(self.style.SUCCESS("LFG schema migration plan"))
        self.stdout.write(f"Mode: {plan['mode']}")
        self.stdout.write(f"Global schemas: {len(plan['globals'])}")
        self.stdout.write(f"Community overrides: {len(plan['community_overrides'])}")
        self.stdout.write(f"Conflicts requiring review: {len(plan['conflicts'])}")
        if not apply_changes:
            self.stdout.write(self.style.WARNING("No data was written. Re-run with --apply after reviewing the JSON report."))
