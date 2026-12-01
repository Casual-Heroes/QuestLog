from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import inspect

from app.db import get_db_session
from questlog_ffxiv_journeys.progress import collection_shares, preferences
from questlog_ffxiv_journeys.sharing import shares


class Command(BaseCommand):
    help = 'Install or check the additive FFXIV Journey sharing and progress tables.'

    def add_arguments(self, parser):
        modes = parser.add_mutually_exclusive_group()
        modes.add_argument('--preflight', action='store_true')
        modes.add_argument('--check', action='store_true')

    def handle(self, *args, **options):
        with get_db_session() as db:
            connection = db.connection()
            catalog = inspect(connection)
            canonical = {column['name'] for column in catalog.get_columns('sl_collection_sessions')}
            if not {'id', 'user_id', 'session_token', 'build_name', 'game', 'is_archived', 'is_public'} <= canonical:
                raise CommandError('The canonical Journey table is incompatible.')
            if not catalog.has_table(shares.name):
                if options['preflight']:
                    self.stdout.write('Canonical Journey schema verified. Additive sharing and progress setup is pending.')
                    return
                if options['check']:
                    raise CommandError('The share table has not been installed.')
                shares.create(connection, checkfirst=True)
                catalog = inspect(connection)
            columns = {column['name']: column for column in catalog.get_columns(shares.name)}
            if (set(columns) != set(shares.c.keys())
                    or not columns['share_id']['nullable']
                    or catalog.get_pk_constraint(shares.name).get('constrained_columns') != ['source_id']
                    or not any(key.get('column_names') == ['share_id'] for key in catalog.get_unique_constraints(shares.name))
                    and not any(key.get('unique') and key.get('column_names') == ['share_id']
                                for key in catalog.get_indexes(shares.name))):
                raise CommandError('The installed share table is incompatible.')
            if not catalog.has_table(preferences.name):
                if options['preflight']:
                    self.stdout.write('Canonical Journey and share table verified. The additive progress table is pending.')
                    return
                if options['check']:
                    raise CommandError('The Journey progress table has not been installed.')
                preferences.create(connection, checkfirst=True)
                catalog = inspect(connection)
            progress_columns = {column['name']: column for column in catalog.get_columns(preferences.name)}
            if (set(progress_columns) != set(preferences.c.keys())
                    or catalog.get_pk_constraint(preferences.name).get('constrained_columns') != ['source_id']
                    or any(progress_columns[column.name]['nullable'] != column.nullable
                           for column in preferences.columns)):
                raise CommandError('The installed Journey progress table is incompatible.')
            if not catalog.has_table(collection_shares.name):
                if options['preflight']:
                    self.stdout.write('Journey sharing and progress verified. Expanded collection sharing setup is pending.')
                    return
                if options['check']:
                    raise CommandError('The expanded collection sharing table has not been installed.')
                collection_shares.create(connection, checkfirst=True)
                catalog = inspect(connection)
            expanded_columns = {column['name']: column for column in catalog.get_columns(collection_shares.name)}
            if (set(expanded_columns) != set(collection_shares.c.keys())
                    or catalog.get_pk_constraint(collection_shares.name).get('constrained_columns') != ['source_id']
                    or any(column['nullable'] for column in expanded_columns.values())):
                raise CommandError('The expanded collection sharing table is incompatible.')
            self.stdout.write('Canonical Journey, sharing, and progress tables verified.')
