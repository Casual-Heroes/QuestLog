"""Explicit backed-up installation, never automatically unlink a player's Journey."""
import json
from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import inspect
from app.alfador_tracker.database import engine, session
from app.alfador_tracker.operations import backup_database
from app.alfador_tracker import unlink, unlink_schema as s


class Command(BaseCommand):
    def add_arguments(self, parser):
        parser.add_argument('operation', choices=('install', 'status', 'verify-mysql'))

    def handle(self, *args, **options):
        try:
            if options['operation'] == 'verify-mysql':
                from app.alfador_tracker.mysql_gameplay_verification import verify
                self.stdout.write(json.dumps(verify(engine(), unlink_checks=True))); return
            if options['operation'] == 'install':
                target = engine(); inspector = inspect(target)
                if inspector.has_table(s.events.name) and {c['name'] for c in inspector.get_columns(s.events.name)} != set(s.events.c.keys()):
                    raise CommandError('Existing unlink schema differs; no automatic ALTER.')
                backup = backup_database(); s.metadata.create_all(target)
                self.stdout.write(json.dumps({'backup_verified': True, 'backup_directory': str(backup),
                    'schema_installed': True, 'bindings_unlinked': False, 'grants_changed': False,
                    'services_restarted': False})); return
            with session() as db:
                self.stdout.write(json.dumps({'schema_installed': unlink.ready(db), 'bindings_changed': False}))
        except CommandError:
            raise
        except Exception:
            raise CommandError('Unlink installation/check failed. No credentials displayed or activation inferred.') from None
