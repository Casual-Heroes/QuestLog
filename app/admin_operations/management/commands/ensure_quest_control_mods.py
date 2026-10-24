from django.core.management.base import BaseCommand, CommandError

from app.db import get_engine
from app.admin_operations.quest_control_mod_schema import (
    ensure_quest_control_mod_schema,
    quest_control_mod_table_status,
)


class Command(BaseCommand):
    help = "Create or verify the additive Quest Control mod-manager tables."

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
                ensure_quest_control_mod_schema(connection)
            status = quest_control_mod_table_status(connection)
        missing = [name for name, exists in status.items() if not exists]
        if missing:
            raise CommandError("Missing tables: " + ", ".join(missing))
        self.stdout.write(self.style.SUCCESS(
            "Quest Control mod schema is ready: " + ", ".join(status)
        ))
