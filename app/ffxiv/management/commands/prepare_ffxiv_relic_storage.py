"""Prepare the additive FFXIV relic progress table."""

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import inspect

from app.db import get_engine
from app.ffxiv.models import WebFfxivRelicProgress


class Command(BaseCommand):
    help = 'Check or create storage for FFXIV Relic Tracker progress.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true', help='Create the table if needed.')

    def handle(self, *args, **options):
        engine = get_engine()
        table = WebFfxivRelicProgress.__table__
        if options['apply']:
            table.create(engine, checkfirst=True)
        if not inspect(engine).has_table(table.name):
            raise CommandError('FFXIV relic progress storage has not been added.')
        self.stdout.write('FFXIV relic progress storage is ready.')
