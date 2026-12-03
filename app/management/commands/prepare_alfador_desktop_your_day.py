"""Add the empty Desktop Your Day permission table as an explicit operation."""
from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import inspect
from sqlalchemy.exc import SQLAlchemyError

from app.alfador_ai.desktop_your_day import approvals
from app.alfador_ai.schema import grants
from app.alfador_tracker.database import engine


class Command(BaseCommand):
    help = 'Verify the Your Day permission schema, or create its empty table with --apply.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **options):
        try:
            with engine().begin() as connection:
                if not inspect(connection).has_table(grants.name):
                    raise CommandError('Alfador AI grants table is missing.')
                if options['apply']:
                    approvals.create(connection, checkfirst=True)
                schema = inspect(connection)
                if not schema.has_table(approvals.name):
                    raise CommandError('Your Day approvals table is missing.')
                fk = schema.get_foreign_keys(approvals.name)
                if (set(column['name'] for column in schema.get_columns(approvals.name))
                        != set(approvals.c.keys())
                        or schema.get_pk_constraint(approvals.name)['constrained_columns'] != ['grant_id']
                        or len(fk) != 1 or fk[0]['referred_table'] != grants.name
                        or fk[0]['constrained_columns'] != ['grant_id'] or fk[0]['referred_columns'] != ['id']
                        or fk[0].get('options', {}).get('ondelete', '').upper() != 'CASCADE'):
                    raise CommandError('Your Day approvals table does not match the reviewed schema.')
        except SQLAlchemyError:
            raise CommandError('Could not prepare the Your Day schema.') from None
        self.stdout.write('Your Day approvals table verified.')
