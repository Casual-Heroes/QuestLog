from django.core.management.base import BaseCommand
from sqlalchemy import inspect, text

from app.db import get_engine


class Command(BaseCommand):
    help = 'Add community activity type and Discord scheduled-event sync fields.'

    COLUMNS = {
        'activity_type': "VARCHAR(30) NOT NULL DEFAULT 'game_night'",
        'location': 'VARCHAR(100) NULL',
        'create_discord_event': 'TINYINT(1) NOT NULL DEFAULT 0',
        'discord_guild_id': 'VARCHAR(32) NULL',
        'discord_scheduled_event_id': 'VARCHAR(32) NULL',
        'discord_sync_status': 'VARCHAR(20) NULL',
        'discord_sync_error': 'VARCHAR(500) NULL',
    }

    def handle(self, *args, **options):
        engine = get_engine()
        existing = {
            column['name']
            for column in inspect(engine).get_columns('web_community_events')
        }
        with engine.begin() as connection:
            for name, definition in self.COLUMNS.items():
                if name not in existing:
                    connection.execute(text(
                        f'ALTER TABLE web_community_events ADD COLUMN {name} {definition}'
                    ))

        self.stdout.write(self.style.SUCCESS(
            'Community scheduled-event delivery schema is ready.'
        ))
