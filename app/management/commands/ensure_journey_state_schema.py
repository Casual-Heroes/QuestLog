from django.core.management.base import BaseCommand

from app.db import get_engine
from app.questlog_web.journey_state import SCHEMA_VERSION, ensure_schema


class Command(BaseCommand):
    help = "Install or verify the additive generic Journey-state table."

    def handle(self, *args, **options):
        with get_engine().begin() as connection:
            ensure_schema(connection)
        self.stdout.write(self.style.SUCCESS(
            f"QuestLog Journey-state schema ready: {SCHEMA_VERSION}"
        ))
