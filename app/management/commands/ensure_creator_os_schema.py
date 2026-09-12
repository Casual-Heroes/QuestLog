from django.core.management.base import BaseCommand

from app.db import get_db_session
from app.questlog_web.creator_os import SCHEMA_VERSION, ensure_schema


class Command(BaseCommand):
    help = "Install or verify the private TEST CreatorOS foundation tables."

    def handle(self, *args, **options):
        with get_db_session() as db:
            ensure_schema(db)
        self.stdout.write(self.style.SUCCESS(f"CreatorOS schema ready: {SCHEMA_VERSION}"))
