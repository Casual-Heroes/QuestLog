"""Install additive QuestLog profile-customization storage."""

import json

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine


class Command(BaseCommand):
    help = "Install or verify free profile customization storage."

    def handle(self, *args, **options):
        with get_engine().begin() as db:
            db.execute(text("""
                CREATE TABLE IF NOT EXISTS web_profile_customizations (
                    user_id INT NOT NULL PRIMARY KEY,
                    schema_version INT NOT NULL DEFAULT 1,
                    config_json TEXT NOT NULL,
                    updated_at BIGINT NOT NULL,
                    CONSTRAINT fk_profile_customization_user
                        FOREIGN KEY (user_id) REFERENCES web_users(id)
                        ON DELETE CASCADE
                ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4
            """))
            avatar_columns = {
                "profile_avatar_border": "VARCHAR(7) NULL",
                "profile_avatar_glow": "VARCHAR(7) NULL",
                "profile_avatar_border_width": "SMALLINT NULL",
                "profile_avatar_glow_strength": "SMALLINT NULL",
            }
            existing = {
                row[0] for row in db.execute(text(
                    "SELECT COLUMN_NAME FROM information_schema.COLUMNS "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='web_users'"
                ))
            }
            for name, definition in avatar_columns.items():
                if name not in existing:
                    db.execute(text(
                        f"ALTER TABLE web_users ADD COLUMN {name} {definition}"
                    ))

            # Preserve any Profile Studio choices saved before these fast-path
            # columns existed.
            for user_id, raw_config in db.execute(text(
                "SELECT user_id, config_json FROM web_profile_customizations"
            )):
                try:
                    config = json.loads(raw_config or "{}")
                except (TypeError, ValueError, json.JSONDecodeError):
                    continue
                db.execute(text(
                    "UPDATE web_users SET profile_avatar_border=:border, "
                    "profile_avatar_glow=:glow, "
                    "profile_avatar_border_width=:border_width, "
                    "profile_avatar_glow_strength=:glow_strength "
                    "WHERE id=:user_id"
                ), {
                    "border": config.get("avatar_border"),
                    "glow": config.get("avatar_glow"),
                    "border_width": config.get("avatar_border_width"),
                    "glow_strength": config.get("avatar_glow_strength"),
                    "user_id": user_id,
                })
        self.stdout.write(self.style.SUCCESS(
            "Profile customization storage is ready."
        ))
