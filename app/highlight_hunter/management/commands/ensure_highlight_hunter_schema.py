from django.core.management.base import BaseCommand

from app.db import get_db_session
from app.highlight_hunter.schema import SCHEMA_VERSION, ensure_schema


class Command(BaseCommand):
    help = "Install or update the additive Highlight Hunter schema."

    def handle(self, *args, **options):
        with get_db_session() as db:
            ensure_schema(db)
        self.stdout.write(self.style.SUCCESS(f"Highlight Hunter schema ready: {SCHEMA_VERSION}"))
