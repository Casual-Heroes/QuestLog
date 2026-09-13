from django.core.management.base import BaseCommand, CommandError
from django.conf import settings
from sqlalchemy import text

from app.db import get_db_session
from app.questlog_web.soulslike_route_studio import (
    SCHEMA_VERSION,
    ensure_schema,
    seed_paired_pilot,
)


class Command(BaseCommand):
    help = "Install the private ER/ERR Route Studio tables; no agents are enabled."

    def add_arguments(self, parser):
        parser.add_argument("--seed-pilot", action="store_true")
        parser.add_argument("--owner-id", type=int)
        parser.add_argument("--expected-database", default="warden_staging")
        parser.add_argument("--confirm", required=True)

    def handle(self, *args, **options):
        expected_confirmation = "INSTALL-ER-ERR-ROUTE-STUDIO-STAGING"
        if getattr(settings, "QUESTLOG_ENVIRONMENT", "") != "staging":
            raise CommandError("This installer is staging-only.")
        if options["confirm"] != expected_confirmation:
            raise CommandError(
                f"--confirm must be exactly {expected_confirmation}"
            )
        expected_database = str(options["expected_database"] or "").strip()
        if expected_database != "warden_staging":
            raise CommandError("The initial Route Studio target must be warden_staging.")
        if options["seed_pilot"] and not options.get("owner_id"):
            raise CommandError("--owner-id is required with --seed-pilot")
        with get_db_session() as db:
            actual_database = str(db.execute(text("SELECT DATABASE()")).scalar() or "")
            if actual_database != expected_database:
                raise CommandError(
                    f"Refusing database {actual_database!r}; expected {expected_database!r}."
                )
            ensure_schema(db)
            created = seed_paired_pilot(
                db, owner_id=options["owner_id"]
            ) if options["seed_pilot"] else ()
        self.stdout.write(self.style.SUCCESS(
            f"Route Studio schema ready: {SCHEMA_VERSION}"
        ))
        self.stdout.write(f"Verified database: {expected_database}")
        if options["seed_pilot"]:
            self.stdout.write(
                f"Paired ER/ERR pilot ready; {len(created)} draft assignment(s) created."
            )
        self.stdout.write(
            "External access, model access, publishing, and automated actions remain disabled."
        )
