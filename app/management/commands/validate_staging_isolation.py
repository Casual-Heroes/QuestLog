"""Validate staging identity, paths, flags, and database connections."""

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from app.staging_validation import validate_staging_environment


class Command(BaseCommand):
    help = "Fail unless the current process is safely isolated staging."

    def add_arguments(self, parser):
        parser.add_argument(
            "--skip-database", action="store_true",
            help="Validate configuration without opening database connections.",
        )

    def handle(self, *args, **options):
        try:
            report = validate_staging_environment(settings)
        except ImproperlyConfigured as error:
            raise CommandError(str(error)) from error
        self.stdout.write(self.style.SUCCESS("Staging configuration is isolated."))
        for key, value in report.items():
            self.stdout.write(f"{key}: {value}")
        if options["skip_database"]:
            self.stdout.write("database verification: skipped")
            return
        for alias in ("default", "warden"):
            expected = str(settings.DATABASES[alias]["NAME"])
            try:
                with connections[alias].cursor() as cursor:
                    cursor.execute("SELECT DATABASE()")
                    actual = str(cursor.fetchone()[0] or "")
            except Exception as error:
                raise CommandError(
                    f"{alias} staging database connection failed"
                ) from error
            if actual != expected or "staging" not in actual.lower():
                raise CommandError(
                    f"{alias} connected to unexpected database {actual!r}"
                )
            self.stdout.write(self.style.SUCCESS(
                f"{alias} database verified: {actual}"
            ))
