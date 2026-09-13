from django.core.management.base import BaseCommand

from app.db import get_engine
from app.questlog_web.legacy_history_schema import ensure_legacy_history_schema
from app.db import get_db_session
from app.questlog_web.legacy_history import (
    backfill_legacy_history,
    reconcile_legacy_history_sources,
)


class Command(BaseCommand):
    help = "Create the additive Phase 5 permanent Legacy-history table."

    def add_arguments(self, parser):
        parser.add_argument("--backfill", action="store_true")
        parser.add_argument("--reconcile", action="store_true")
        parser.add_argument("--user-id", type=int)

    def handle(self, *args, **options):
        engine = get_engine()
        with engine.begin() as connection:
            ensure_legacy_history_schema(connection)
        self.stdout.write(self.style.SUCCESS("Legacy history schema is ready."))
        if options["backfill"]:
            with get_db_session() as db:
                counts = backfill_legacy_history(db, user_id=options.get("user_id"))
            self.stdout.write(self.style.SUCCESS(
                "Legacy history backfilled: "
                + ", ".join(f"{key}={value}" for key, value in counts.items())
            ))
        if options["reconcile"]:
            if options.get("user_id"):
                self.stderr.write(
                    self.style.WARNING(
                        "--user-id limits backfill only; reconciliation validates all sources."
                    )
                )
            with get_db_session() as db:
                repaired = reconcile_legacy_history_sources(db)
            self.stdout.write(self.style.SUCCESS(
                "Legacy history reconciled: "
                + ", ".join(f"{key}={value}" for key, value in repaired.items())
            ))
