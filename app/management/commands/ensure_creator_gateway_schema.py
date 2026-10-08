from django.core.management.base import BaseCommand

from app.db import get_db_session
from app.questlog_web.creator_gateway_schema import SCHEMA_VERSION, ensure_schema


class Command(BaseCommand):
    help = "Install or verify the QuestLog creator gateway foundation tables."

    def handle(self, *args, **options):
        with get_db_session() as db:
            ensure_schema(db)
        self.stdout.write(self.style.SUCCESS(
            f"QuestLog creator gateway schema ready: {SCHEMA_VERSION}"
        ))
