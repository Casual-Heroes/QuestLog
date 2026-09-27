from django.core.management.base import BaseCommand

from app.db import get_db_session
from app.questlog_web.questlink_schema import SCHEMA_VERSION, ensure_schema


class Command(BaseCommand):
    help = "Install or verify the QuestLink authentication and delivery tables."

    def handle(self, *args, **options):
        with get_db_session() as db:
            ensure_schema(db)
        self.stdout.write(self.style.SUCCESS(
            f"QuestLink schema ready: {SCHEMA_VERSION}"
        ))
