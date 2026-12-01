from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import inspect
from app.db import get_engine
from app.creator_os.recording import metadata


class Command(BaseCommand):
    help = "Create the owner-bound CreatorOS recording and idempotency tables."

    def handle(self, *args, **options):
        engine = get_engine()
        inspector = inspect(engine)
        for name, table in metadata.tables.items():
            if inspector.has_table(name):
                actual = {column['name'] for column in inspector.get_columns(name)}
                if set(table.columns.keys()) - actual:
                    raise CommandError(f'{name} has an older schema. Review an additive migration before installation.')
        metadata.create_all(engine)
        self.stdout.write(self.style.SUCCESS("CreatorOS recording schema ready."))
