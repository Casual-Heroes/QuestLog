from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import inspect

from app.communities_social.group_access import SCHEMA
from app.db import get_db_session


class Command(BaseCommand):
    help = 'Install or check additive Community and Gamer Hub membership policy tables.'

    def add_arguments(self, parser):
        mode = parser.add_mutually_exclusive_group()
        mode.add_argument('--check', action='store_true')
        mode.add_argument('--preflight', action='store_true')

    def handle(self, *args, **options):
        with get_db_session() as db:
            connection = db.connection()
            catalog = inspect(connection)
            keys = {}
            for model in SCHEMA:
                table = model.__table__
                for fk in table.foreign_keys:
                    parent = fk.column.table.name
                    if parent not in keys:
                        keys[parent] = {column['name']: column['type'] for column in catalog.get_columns(parent)}
                    actual = keys[parent].get(fk.column.name)
                    if (actual is None or type(actual.as_generic()) is not type(fk.parent.type)
                            or getattr(actual, 'unsigned', False)):
                        raise CommandError(f'Incompatible reference: {fk.target_fullname}')
                if options['preflight'] and not catalog.has_table(table.name):
                    continue
                if not options['check'] and not options['preflight']:
                    table.create(connection, checkfirst=True)
                catalog = inspect(connection)
                if not catalog.has_table(table.name) or {
                    column['name'] for column in catalog.get_columns(table.name)
                } != set(table.columns.keys()):
                    raise CommandError(f'Group access schema unavailable or incompatible: {table.name}')
            self.stdout.write('Group access schema preflight passed.' if options['preflight']
                              else 'Community and Gamer Hub access tables verified.')
