from django.core.management.base import BaseCommand

from app.db import get_engine
from app.questlog_web.soulslike_read_access import ensure_overlay_schema


class Command(BaseCommand):
    help = 'Install the additive Soulslike overlay credential table.'

    def handle(self, *args, **options):
        with get_engine().begin() as connection:
            ensure_overlay_schema(connection)
        self.stdout.write(self.style.SUCCESS('Soulslike overlay credential table ready.'))
