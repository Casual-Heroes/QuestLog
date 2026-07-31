"""
Migration: QuestControl platform-specific join/leave notification channels.

Adds independent Discord and Fluxer destinations while retaining the legacy
notif_channel_id column for rollback compatibility.

Run once:
    python app/questlog_web/scripts/add_quest_control_join_leave_channels.py
"""
import os
import sys

import django

sys.path.insert(
    0,
    os.path.normpath(
        os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', '..')
    ),
)
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'casualsite.settings')
django.setup()

from sqlalchemy import text

from app.db import get_engine


engine = get_engine()
columns = (
    ('join_leave_discord_channel_id', 'VARCHAR(32) NULL'),
    ('join_leave_fluxer_channel_id', 'VARCHAR(32) NULL'),
)

with engine.begin() as conn:
    for column, definition in columns:
        try:
            conn.execute(text(
                f'ALTER TABLE gamebot_configs ADD COLUMN {column} {definition}'
            ))
            print(f'  + gamebot_configs.{column}')
        except Exception as exc:
            if (
                'duplicate column' in str(exc).lower()
                or 'already exists' in str(exc).lower()
            ):
                print(f'  ~ gamebot_configs.{column} already exists, skipping')
            else:
                raise

    # A legacy channel can be migrated without guessing when the instance is
    # linked to exactly one platform. Rows linked to both platforms remain
    # unchanged so an admin can choose each destination explicitly.
    conn.execute(text("""
        UPDATE gamebot_configs
        SET join_leave_discord_channel_id = notif_channel_id
        WHERE notif_channel_id IS NOT NULL
          AND discord_guild_id IS NOT NULL
          AND fluxer_guild_id IS NULL
          AND join_leave_discord_channel_id IS NULL
    """))
    conn.execute(text("""
        UPDATE gamebot_configs
        SET join_leave_fluxer_channel_id = notif_channel_id
        WHERE notif_channel_id IS NOT NULL
          AND fluxer_guild_id IS NOT NULL
          AND discord_guild_id IS NULL
          AND join_leave_fluxer_channel_id IS NULL
    """))

print('Done.')
