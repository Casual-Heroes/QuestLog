"""Install the original signup method column before activating QuestLog source."""

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import String, inspect, text

from app.db import get_engine


class Command(BaseCommand):
    help = 'Add or check the nullable web_users.signup_method column.'

    def add_arguments(self, parser):
        parser.add_argument('--check', action='store_true', help='Verify schema without changing it.')

    def handle(self, *args, **options):
        with get_engine().begin() as db:
            column = self.get_signup_column(db)
            if column is None:
                if options['check']:
                    raise CommandError('web_users.signup_method is missing.')
                ddl = 'ALTER TABLE web_users ADD COLUMN signup_method VARCHAR(16) NULL'
                if getattr(db.dialect, 'is_mariadb', False):
                    ddl = ddl.replace('ALTER TABLE web_users', 'ALTER TABLE web_users WAIT 5', 1)
                if db.dialect.name in {'mysql', 'mariadb'}:
                    # Refuse a table rebuild on the account table.
                    ddl += ', ALGORITHM=INSTANT, LOCK=NONE'
                db.execute(text(ddl))
                column = self.get_signup_column(db)

            if (column is None or not column['nullable']
                    or not isinstance(column['type'], String)
                    or column['type'].length != 16
                    or column['default'] is not None):
                raise CommandError('web_users.signup_method must be a nullable VARCHAR(16) without a default.')

        self.stdout.write(self.style.SUCCESS('web_users.signup_method verified.'))

    @staticmethod
    def get_signup_column(db):
        columns = inspect(db).get_columns('web_users')
        return next((column for column in columns if column['name'] == 'signup_method'), None)
