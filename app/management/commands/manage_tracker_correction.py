"""Explicit, backed-up correction installation and owner pilot; no binding edits."""
import hashlib
import json
from pathlib import Path
import time

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import inspect, select, insert, update

from app.alfador_tracker import correction as core, correction_schema as s, service
from app.alfador_tracker.database import engine, session
from app.alfador_tracker.operations import backup_database, legacy_fingerprint


def candidate_digest():
    root = Path(__file__).resolve().parents[2]
    files = [*(root/'alfador_tracker').glob('*.py'), Path(__file__).resolve(),
        root/'questlog_web/templates/alfador_tracker/binding_correction.html']
    value = hashlib.sha256()
    for path in sorted(files):
        value.update(str(path.relative_to(root)).encode()+b'\0'+path.read_bytes()+b'\0')
    return value.hexdigest()


class Command(BaseCommand):
    help = 'Install/verify/enable exact browser-approved corrections; never correct a binding from CLI.'

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest='operation', required=True)
        for operation in ('status', 'install', 'verify-mysql', 'deny'):
            sub.add_parser(operation)
        allow = sub.add_parser('allow')
        allow.add_argument('--owner-id', required=True, action='append', type=int)
        allow.add_argument('--confirm-log-redaction', required=True, action='store_true')

    def handle(self, *args, **options):
        try:
            action = options['operation']; target = engine()
            if action == 'install':
                inspector = inspect(target)
                for table in s.metadata.tables.values():
                    if inspector.has_table(table.name) and {c['name'] for c in inspector.get_columns(table.name)} != set(table.c.keys()):
                        raise CommandError('Existing correction schema differs; no automatic ALTER.')
                with target.connect() as db:
                    before = legacy_fingerprint(db)
                directory = backup_database()
                self.stdout.write(json.dumps({'backup_verified': True, 'backup_directory': str(directory)}))
                s.metadata.create_all(target)
                with session() as db:
                    if not core.ready(db):
                        raise CommandError('Correction schema verification failed.')
                    if db.execute(select(s.policy.c.id).where(s.policy.c.id == 'correction')).first() is None:
                        db.execute(insert(s.policy).values(id='correction', enabled=False, owner_ids='[]'))
                    if legacy_fingerprint(db) != before:
                        raise CommandError('Concurrent legacy-key change; investigate before activation.')
                    service.audit(db, 'operator_binding_correction', 'allow', 'installed_disabled')
                self.stdout.write(json.dumps({'schema_installed': True, 'registration_changed': False,
                    'bindings_changed': False, 'services_restarted': False}))
                return
            if action == 'verify-mysql':
                with session() as db:
                    if not core.ready(db):
                        raise CommandError('Install correction schema first.')
                from app.alfador_tracker.mysql_gameplay_verification import verify
                digest = candidate_digest()
                receipt = verify(target, correction_checks=True)
                if candidate_digest() != digest:
                    raise CommandError('Candidate changed during verification; rerun before enabling.')
                with session() as db:
                    db.execute(update(s.policy).where(s.policy.c.id == 'correction').values(
                        mysql_verified_at=int(time.time()), verified_digest=digest))
                self.stdout.write(json.dumps(receipt)); return
            with session() as db:
                if action == 'status':
                    self.stdout.write(json.dumps(core.descriptor(db))); return
                if not core.ready(db):
                    raise CommandError('Install correction schema first.')
                if action == 'allow':
                    policy = service.policy(db, active=False, current=True)
                    owners = sorted(set(options['owner_id']))
                    if not owners or any(owner <= 0 or owner not in policy['owners'] for owner in owners):
                        raise CommandError('Every correction owner must already be in the Tracker pilot.')
                    evidence = db.execute(select(s.policy).where(s.policy.c.id == 'correction')).mappings().one()
                    if not evidence['mysql_verified_at'] or evidence['verified_digest'] != candidate_digest():
                        raise CommandError('Current-candidate InnoDB verification required before enabling.')
                    if not core.recovery.descriptor(db)['enabled']:
                        raise CommandError('Existing separately approved recovery authority must be enabled.')
                    db.execute(update(s.policy).where(s.policy.c.id == 'correction').values(
                        enabled=True, owner_ids=json.dumps(owners)))
                else:
                    db.execute(update(s.policy).where(s.policy.c.id == 'correction').values(enabled=False))
                service.audit(db, 'operator_binding_correction', 'allow', action)
                self.stdout.write(json.dumps({'operation': action, 'capability': core.descriptor(db),
                    'existing_grants_elevated': False, 'bindings_changed': False, 'services_restarted': False}))
        except CommandError:
            raise
        except Exception:
            raise CommandError('Correction operation failed. No credentials emitted; inspect schema and verification evidence.') from None
