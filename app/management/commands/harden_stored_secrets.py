"""Migrate reusable credentials from plaintext to one-way/encrypted storage."""

import re

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_db_session
from app.questlog_web.lfg_delivery import store_webhook_secret
from app.questlog_web.listener_credentials import hash_listener_secret


_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class Command(BaseCommand):
    help = "Harden listener keys, auth codes, and administrative webhook URLs"

    def add_arguments(self, parser):
        parser.add_argument("--apply", action="store_true")

    def handle(self, *args, **options):
        apply_changes = bool(options["apply"])
        counts = {"listener_keys": 0, "auth_codes": 0, "webhooks": 0}
        with get_db_session() as db:
            users = db.execute(text(
                "SELECT id, listener_api_key, listener_auth_code FROM web_users "
                "WHERE listener_api_key IS NOT NULL OR listener_auth_code IS NOT NULL"
            )).mappings().all()
            for user in users:
                updates = {}
                key = str(user["listener_api_key"] or "")
                code = str(user["listener_auth_code"] or "")
                if key and not _SHA256_RE.fullmatch(key):
                    updates["key"] = hash_listener_secret(key)
                    counts["listener_keys"] += 1
                if code and not _SHA256_RE.fullmatch(code):
                    updates["code"] = hash_listener_secret(code)
                    counts["auth_codes"] += 1
                if apply_changes and updates:
                    db.execute(text(
                        "UPDATE web_users SET "
                        "listener_api_key=COALESCE(:key, listener_api_key), "
                        "listener_auth_code=COALESCE(:code, listener_auth_code) "
                        "WHERE id=:id"
                    ), {"key": updates.get("key"), "code": updates.get("code"), "id": user["id"]})

            configs = db.execute(text(
                "SELECT id, discord_webhook_url FROM web_fluxer_webhook_configs "
                "WHERE discord_webhook_url IS NOT NULL AND discord_webhook_url <> ''"
            )).mappings().all()
            for config in configs:
                value = str(config["discord_webhook_url"] or "")
                if not value.startswith("fernet:"):
                    counts["webhooks"] += 1
                    if apply_changes:
                        db.execute(text(
                            "UPDATE web_fluxer_webhook_configs "
                            "SET discord_webhook_url=:value WHERE id=:id"
                        ), {"value": store_webhook_secret(value), "id": config["id"]})

            feedback = db.execute(text(
                "SELECT id, value FROM web_site_config "
                "WHERE `key`='feedback_discord_webhook_url' AND value IS NOT NULL AND value <> ''"
            )).mappings().all()
            for config in feedback:
                value = str(config["value"] or "")
                if not value.startswith("fernet:"):
                    counts["webhooks"] += 1
                    if apply_changes:
                        db.execute(text(
                            "UPDATE web_site_config SET value=:value WHERE id=:id"
                        ), {"value": store_webhook_secret(value), "id": config["id"]})

            webhook_columns = (
                ("web_communities", "discord_webhook_url"),
                ("web_communities", "fluxer_webhook_url"),
                ("web_community_bot_configs", "webhook_url"),
            )
            for table_name, column_name in webhook_columns:
                rows = db.execute(text(
                    f"SELECT id, `{column_name}` AS value FROM `{table_name}` "
                    f"WHERE `{column_name}` IS NOT NULL AND `{column_name}` <> ''"
                )).mappings().all()
                for row in rows:
                    value = str(row["value"] or "")
                    if value.startswith("fernet:"):
                        continue
                    counts["webhooks"] += 1
                    if apply_changes:
                        db.execute(text(
                            f"UPDATE `{table_name}` SET `{column_name}`=:value WHERE id=:id"
                        ), {"value": store_webhook_secret(value), "id": row["id"]})

            if apply_changes:
                db.commit()
            else:
                db.rollback()

        mode = "applied" if apply_changes else "dry-run"
        self.stdout.write(self.style.SUCCESS(f"{mode}: {counts}"))
