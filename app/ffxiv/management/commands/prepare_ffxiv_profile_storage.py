"""Add durable storage for owner-bound Lodestone profile snapshots."""

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import inspect, text

from app.db import get_engine


class Command(BaseCommand):
    help = 'Check or add the FFXIV character profile snapshot column.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Apply the additive schema change.')

    def handle(self, *args, **options):
        with get_engine().begin() as conn:
            if any(column['name'] == 'lodestone_profile_json'
                   for column in inspect(conn).get_columns('web_ffxiv_characters')):
                self.stdout.write('FFXIV profile storage is ready.')
                return
            if not options['apply']:
                raise CommandError('FFXIV profile storage has not been added.')
            conn.execute(text('ALTER TABLE web_ffxiv_characters ADD COLUMN lodestone_profile_json TEXT NULL'))
        self.stdout.write('FFXIV profile storage added.')
