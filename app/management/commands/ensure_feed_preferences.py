"""Add durable feed composition preferences to QuestLog web users."""

from django.core.management.base import BaseCommand
from sqlalchemy import inspect, text

from app.db import get_engine


_COLUMNS = {
    'feed_show_posts': 'BOOLEAN NOT NULL DEFAULT 1',
    'feed_show_lfg': 'BOOLEAN NOT NULL DEFAULT 1',
    'feed_show_community': 'BOOLEAN NOT NULL DEFAULT 1',
}


class Command(BaseCommand):
    help = 'Add the idempotent saved feed-preference columns.'

    def handle(self, *args, **options):
        engine = get_engine()
        existing = {
            column['name']
            for column in inspect(engine).get_columns('web_users')
        }
        with engine.begin() as db:
            for column, definition in _COLUMNS.items():
                if column in existing:
                    self.stdout.write(f'{column}: already present')
                    continue
                db.execute(text(
                    f'ALTER TABLE web_users ADD COLUMN {column} {definition}'
                ))
                self.stdout.write(self.style.SUCCESS(f'{column}: added'))
