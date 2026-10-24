"""Install additive, import-ready storage for the Helldivers 2 hub."""

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine


TABLES = (
    "web_hd2_characters",
    "web_hd2_loadout_templates",
    "web_hd2_destroyers",
    "web_hd2_war_records",
)


class Command(BaseCommand):
    help = "Install or verify Helldivers 2 player storage."

    def handle(self, *args, **options):
        # Importing registers the four narrowly scoped tables on shared metadata.
        from app.models import Base
        import app.questlog_web.models  # noqa: F401
        import app.helldivers_2.models  # noqa: F401

        with get_engine().begin() as db:
            Base.metadata.create_all(
                bind=db,
                tables=[Base.metadata.tables[name] for name in TABLES],
                checkfirst=True,
            )
            for table_name in TABLES:
                present = db.execute(text(
                    "SELECT 1 FROM information_schema.tables "
                    "WHERE table_schema=DATABASE() AND table_name=:table LIMIT 1"
                ), {"table": table_name}).scalar()
                if not present:
                    raise RuntimeError(f"Storage table was not created: {table_name}")
        self.stdout.write(self.style.SUCCESS(
            "Helldivers 2 player storage is ready."
        ))
