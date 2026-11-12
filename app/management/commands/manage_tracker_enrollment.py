"""Deliberate enrollment schema/registration operations. Never issue credentials."""
import json
import time

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import update, inspect, text

from app.alfador_tracker import service, schema as auth_schema, enrollment as core, enrollment_schema as tables
from app.alfador_tracker.database import engine, session
from app.alfador_tracker.operations import backup_database, legacy_fingerprint
from app.alfador_tracker.protocol import CLIENT, ENROLLMENT_SCOPE, scopes


class Command(BaseCommand):
    help = 'Install or register new owner-confirmed enrollment separately; no telemetry or legacy migration.'

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest='operation', required=True)
        sub.add_parser('status')
        sub.add_parser('install')
        sub.add_parser('verify-mysql')
        allow = sub.add_parser('allow')
        allow.add_argument('--confirm-log-redaction', action='store_true', required=True)
        sub.add_parser('deny')

    def handle(self, *args, **options):
        action = options['operation']
        try:
            if action=='verify-mysql':
                from app.alfador_tracker.mysql_enrollment_verification import verify
                self.stdout.write(json.dumps(verify(engine())))
                return
            if action=='install':
                target = engine()
                inspector = inspect(target)
                for table in tables.metadata.tables.values():
                    if inspector.has_table(table.name):
                        if {c['name'] for c in inspector.get_columns(table.name)}!=set(table.c.keys()):
                            raise CommandError('Existing enrollment schema differs; no automatic migration.')
                for table in (auth_schema.clients, auth_schema.grants, auth_schema.authorizations):
                    column = next((c for c in inspector.get_columns(table.name) if c['name']=='scopes'), None)
                    length = getattr(column['type'], 'length', 0) if column else 0
                    if length!=160 and (not length or length<256):
                        raise CommandError('Unexpected scope storage; no schema changes made.')
                with target.connect() as db:
                    before = legacy_fingerprint(db)
                directory = backup_database()
                self.stdout.write(json.dumps({'backup_verified': True, 'backup_directory': str(directory),
                    'installation_complete': False, 'registration_changed': False}))
                tables.metadata.create_all(target)
                # Exact, bounded additive capacity migration. Do not change
                # existing scope strings, grants, enabled state or owner lists.
                if target.dialect.name in ('mysql', 'mariadb'):
                    for table in (auth_schema.clients, auth_schema.grants, auth_schema.authorizations):
                        column = next(c for c in inspect(target).get_columns(table.name) if c['name']=='scopes')
                        length = getattr(column['type'], 'length', 0) or 0
                        if length<256:
                            if length!=160:
                                raise CommandError('Unexpected scope storage; manual migration review required.')
                            with target.begin() as connection:
                                connection.execute(text(f'ALTER TABLE `{table.name}` MODIFY COLUMN `scopes` VARCHAR(256) NOT NULL'))
                with target.connect() as db:
                    after = legacy_fingerprint(db)
                if before!=after:
                    raise CommandError('Concurrent legacy-key changes detected; investigate before activation.')
                self.stdout.write(json.dumps({'installed': True, 'backup_directory': str(directory),
                    'legacy_keys_unchanged': True, 'registration_changed': False,
                    'scope_storage_maximum': 256, 'existing_grants_elevated': False,
                    'production_services_restarted': False}))
                return
            with session() as db:
                if action=='status':
                    self.stdout.write(json.dumps(core.descriptor(db)))
                    return
                policy = service.policy(db, active=False, current=True)
                selected = set(policy['scopes'].split())
                if action=='allow':
                    if not options['confirm_log_redaction'] or not core.ready(db):
                        raise CommandError('Verify logging and install/review the enrollment schema first.')
                    selected.add(ENROLLMENT_SCOPE)
                else:
                    selected.discard(ENROLLMENT_SCOPE)
                permitted = scopes(' '.join(sorted(selected)))
                db.execute(update(auth_schema.clients).where(auth_schema.clients.c.client_id==CLIENT).values(
                    scopes=permitted, updated_at=int(time.time())))
                service.audit(db, 'operator_enrollment', 'allow', action)
                self.stdout.write(json.dumps({'enrollment_scope_registered': action=='allow',
                    'enabled_state_preserved': True, 'owner_allowlist_preserved': True,
                    'existing_grants_elevated': False, 'telemetry_authority': False}))
        except CommandError:
            raise
        except Exception:
            raise CommandError('Enrollment operation failed; inspect configuration/schema and scope capacity. No credential output.') from None
