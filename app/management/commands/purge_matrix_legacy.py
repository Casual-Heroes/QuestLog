"""Irreversibly remove the retired Matrix and QuestChat schema/data."""

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import text

from app.db import get_db_session


TABLES = (
    "web_matrix_audit_log", "web_matrix_xp_boosts", "web_matrix_level_roles",
    "web_matrix_ban_list_entries", "web_matrix_ban_lists",
    "web_matrix_pending_dms", "web_matrix_guild_actions",
    "web_matrix_rss_articles", "web_matrix_rss_feeds",
    "web_matrix_welcome_config", "web_matrix_mod_warnings",
    "web_matrix_xp_events", "web_matrix_members", "web_matrix_rooms",
    "web_matrix_space_settings", "qc_reactions", "qc_dm_reports",
    "qc_dm_reputation", "qc_channel_reads", "qc_messages", "qc_dms",
    "qc_friends", "qc_blocks", "qc_ignores", "qc_guild_bans",
    "qc_server_members", "qc_server_settings", "qc_channels", "qc_servers",
    "qc_bad_actors",
)

PLATFORM_ENUM_SQL = (
    "ENUM('fluxer','kloak','stoat','teamspeak','root','discord',"
    "'mumble','guilded','other')"
)

COLUMNS = {
    "web_users": ("matrix_id", "matrix_username"),
    "web_creator_profiles": ("matrix_url",),
    "web_bridge_configs": (
        "matrix_space_id", "matrix_room_id",
        "relay_matrix_outbound", "relay_matrix_inbound",
    ),
    "web_bridge_thread_map": ("matrix_thread_event_id",),
}


class Command(BaseCommand):
    help = "Purge retired Matrix/QuestChat data and schema (irreversible)"

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")
        parser.add_argument("--confirm", default="")

    def handle(self, *args, **options):
        apply_changes = bool(options["apply"])
        if apply_changes and options["confirm"] != "PURGE-MATRIX":
            raise CommandError("--apply requires --confirm PURGE-MATRIX")

        with get_db_session() as db:
            database = db.execute(text("SELECT DATABASE()")).scalar()
            existing_tables = {
                row[0] for row in db.execute(text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema=:schema"
                ), {"schema": database}).fetchall()
            }
            present_tables = [name for name in TABLES if name in existing_tables]
            present_columns = []
            for table_name, column_names in COLUMNS.items():
                if table_name not in existing_tables:
                    continue
                existing = {
                    row[0] for row in db.execute(text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema=:schema AND table_name=:table"
                    ), {"schema": database, "table": table_name}).fetchall()
                }
                present_columns.extend(
                    (table_name, column) for column in column_names if column in existing
                )

            counts = {}
            for table_name in present_tables:
                counts[table_name] = int(db.execute(
                    text(f"SELECT COUNT(*) FROM `{table_name}`")
                ).scalar() or 0)
            if "web_communities" in existing_tables:
                counts["web_communities.matrix"] = int(db.execute(text(
                    "SELECT COUNT(*) FROM web_communities WHERE platform='matrix'"
                )).scalar() or 0)

            self.stdout.write(str({
                "database": database,
                "tables": counts,
                "columns": present_columns,
                "mode": "apply" if apply_changes else "dry-run",
            }))
            if not apply_changes:
                return

            db.execute(text("SET FOREIGN_KEY_CHECKS=0"))
            try:
                for table_name in (
                    "web_bridge_relay_queue",
                    "web_bridge_pending_reactions",
                    "web_bridge_pending_deletions",
                    "web_bridge_pending_edits",
                    "web_bridge_message_map",
                ):
                    if table_name in existing_tables:
                        if table_name == "web_bridge_message_map":
                            condition = "platform='matrix'"
                        else:
                            condition = "source_platform='matrix' OR target_platform='matrix'"
                        db.execute(text(f"DELETE FROM `{table_name}` WHERE {condition}"))
                if "web_bridge_configs" in existing_tables and {
                    "matrix_space_id", "matrix_room_id"
                }.issubset({column for table, column in present_columns if table == "web_bridge_configs"}):
                    db.execute(text(
                        "DELETE FROM web_bridge_configs "
                        "WHERE discord_channel_id IS NULL AND fluxer_channel_id IS NULL "
                        "AND (matrix_space_id IS NOT NULL OR matrix_room_id IS NOT NULL)"
                    ))
                if "web_communities" in existing_tables:
                    db.execute(text("DELETE FROM web_communities WHERE platform='matrix'"))
                if "web_site_config" in existing_tables:
                    db.execute(text("DELETE FROM web_site_config WHERE `key` LIKE 'matrix_%'"))
                for table_name in present_tables:
                    db.execute(text(f"DROP TABLE `{table_name}`"))
                for table_name, column_name in present_columns:
                    db.execute(text(
                        f"ALTER TABLE `{table_name}` DROP COLUMN `{column_name}`"
                    ))
                if "web_communities" in existing_tables:
                    db.execute(text(
                        f"ALTER TABLE web_communities MODIFY platform {PLATFORM_ENUM_SQL} "
                        "NULL DEFAULT 'discord'"
                    ))
            finally:
                db.execute(text("SET FOREIGN_KEY_CHECKS=1"))
            db.commit()
            self.stdout.write(self.style.SUCCESS("Matrix and QuestChat schema purged"))
