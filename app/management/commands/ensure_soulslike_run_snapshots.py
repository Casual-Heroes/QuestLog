from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine
from app.questlog_web.soulslike_run_snapshots import (
    DDL,
    SEGMENT_DDL,
    backfill_proven_run_snapshots,
    seed_active_rollout_segments,
)


class Command(BaseCommand):
    help = "Create immutable run-start build snapshots for ER/ERR Intelligence."

    def add_arguments(self, parser):
        parser.add_argument(
            "--backfill", action="store_true",
            help="Backfill only snapshots proven by build history at run start.",
        )
        parser.add_argument(
            "--seed-active-current", action="store_true",
            help=(
                "Seed missing active-run segments when the linked current "
                "build name exactly matches the active run name."
            ),
        )

    def handle(self, *args, **options):
        with get_engine().begin() as connection:
            connection.execute(text(DDL))
            connection.execute(text(SEGMENT_DDL))
        inserted = 0
        if options["backfill"]:
            from app.db import get_db_session
            with get_db_session() as db:
                inserted = backfill_proven_run_snapshots(db)
                db.commit()
        seeded = 0
        if options["seed_active_current"]:
            from app.db import get_db_session
            with get_db_session() as db:
                seeded = seed_active_rollout_segments(db)
                db.commit()
        self.stdout.write(self.style.SUCCESS(
            "ER/ERR run build snapshots and revision segments are ready; "
            f"backfilled {inserted}; seeded {seeded} active rollout baselines."
        ))
