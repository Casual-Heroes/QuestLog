from django.core.management.base import BaseCommand, CommandError

from app.db import get_engine
from app.questlog_web.lfg_portability_schema import (
    ensure_lfg_portability_schema,
    portability_table_status,
)


class Command(BaseCommand):
    help = "Create or verify the additive QuestLog Phase 4 LFG portability tables."

    def add_arguments(self, parser):
        parser.add_argument(
            "--check",
            action="store_true",
            help="Check required tables without changing the database.",
        )

    def handle(self, *args, **options):
        engine = get_engine()
        with engine.begin() as connection:
            if not options["check"]:
                ensure_lfg_portability_schema(connection)
            status = portability_table_status(connection)
        missing = [name for name, exists in status.items() if not exists]
        if missing:
            raise CommandError("Missing tables: " + ", ".join(missing))
        self.stdout.write(self.style.SUCCESS(
            "LFG portability schema is ready: " + ", ".join(status)
        ))
