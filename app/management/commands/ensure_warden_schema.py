"""Explicitly install the additive Warden control-plane schema."""

import getpass
import time

from django.core.management.base import BaseCommand
from sqlalchemy import text

from app.db import get_engine
from app.warden.schema import SCHEMA_VERSION, ensure_schema


class Command(BaseCommand):
    help = "Install or verify the disabled-by-default Warden control-plane tables."

    def handle(self, *args, **options):
        engine = get_engine()
        installed_by = f"human:{getpass.getuser()}"
        with engine.begin() as connection:
            ensure_schema(connection)
            connection.execute(text(
                "INSERT IGNORE INTO warden_schema_versions "
                "(version, installed_at, installed_by) "
                "VALUES (:version, :installed_at, :installed_by)"
            ), {
                "version": SCHEMA_VERSION,
                "installed_at": int(time.time()),
                "installed_by": installed_by,
            })
        self.stdout.write(self.style.SUCCESS(
            f"Warden schema ready but no agents enabled: {SCHEMA_VERSION}"
        ))
