"""Explicit native gameplay installation, verification, consent and kill switch."""
import hashlib
import json
from pathlib import Path
import time

from django.core.management.base import BaseCommand,CommandError
from sqlalchemy import inspect,select,insert,update
from app.alfador_tracker import gameplay as core,gameplay_schema as s,recovery_schema as r,service,schema as a
from app.alfador_tracker.database import engine,session
from app.alfador_tracker.operations import backup_database,legacy_fingerprint
from app.alfador_tracker.protocol import CLIENT,GAMEPLAY_SCOPES,RECOVERY_SCOPE,scopes


def candidate_digest():
    root=Path(__file__).resolve().parents[2]
    paths=[*(root/'alfador_tracker').glob('*.py'),
        root/'questlog_web/views_soulslike.py',
        root/'questlog_web/templates/alfador_tracker/consent.html',
        root/'questlog_web/templates/alfador_tracker/recovery.html',Path(__file__).resolve()]
    value=hashlib.sha256()
    for path in sorted(paths):
        value.update(str(path.relative_to(root)).encode()+b'\0'+path.read_bytes()+b'\0')
    return value.hexdigest()


class Command(BaseCommand):
    help='Manage independently consented native gameplay; never issue tokens or restart services.'

    def add_arguments(self,parser):
        sub=parser.add_subparsers(dest='operation',required=True)
        for name in ('status','install','verify-mysql','deny','disable-stream'):
            sub.add_parser(name)
        allow=sub.add_parser('allow')
        allow.add_argument('--confirm-log-redaction',required=True,action='store_true')
        stream=sub.add_parser('enable-stream')
        stream.add_argument('--confirm-live-transport-verification',required=True,action='store_true')

    def handle(self,*args,**options):
        action=options['operation']
        try:
            target=engine()
            if action=='install':
                inspector=inspect(target)
                for metadata in (s.metadata,r.metadata):
                    for table in metadata.tables.values():
                        if inspector.has_table(table.name) and {column['name'] for column in inspector.get_columns(table.name)}!=set(table.c.keys()):
                            raise CommandError('Existing gameplay schema differs; no automatic ALTER.')
                with target.connect() as db:
                    before=legacy_fingerprint(db)
                directory=backup_database()
                self.stdout.write(json.dumps({'backup_verified':True,'backup_directory':str(directory),'installation_complete':False}))
                s.metadata.create_all(target);r.metadata.create_all(target)
                with session() as db:
                    if db.execute(select(s.policy.c.id).where(s.policy.c.id=='gameplay')).first() is None:
                        db.execute(insert(s.policy).values(id='gameplay',enabled=False))
                    if legacy_fingerprint(db)!=before:
                        raise CommandError('Concurrent legacy-key change; investigate before activation.')
                    service.audit(db,'operator_gameplay','allow','schema_installed_disabled')
                self.stdout.write(json.dumps({'installed':True,'registration_changed':False,
                    'existing_grants_elevated':False,'legacy_keys_unchanged':True,'production_services_restarted':False}))
                return
            if action=='verify-mysql':
                from app.alfador_tracker.mysql_gameplay_verification import verify
                receipt=verify(target)
                with session() as db:
                    db.execute(update(s.policy).where(s.policy.c.id=='gameplay').values(
                        mysql_verified_at=int(time.time()),verified_digest=candidate_digest()))
                    service.audit(db,'operator_gameplay','allow','mysql_fixture_verified')
                self.stdout.write(json.dumps(receipt));return
            with session() as db:
                if action=='status':
                    self.stdout.write(json.dumps(core.descriptor(db)));return
                if not core.ready(db):raise CommandError('Install the separate gameplay schema first.')
                policy=service.policy(db,active=False,current=True)
                selected=set(policy['scopes'].split())
                if action=='allow':
                    receipt=db.execute(select(s.policy).where(s.policy.c.id=='gameplay')).mappings().first()
                    if not receipt or not receipt['mysql_verified_at'] or receipt['verified_digest']!=candidate_digest():
                        raise CommandError('Run current-candidate real MySQL verification before registration.')
                    selected.update((*GAMEPLAY_SCOPES,RECOVERY_SCOPE))
                    db.execute(update(a.clients).where(a.clients.c.client_id==CLIENT).values(
                        scopes=scopes(' '.join(selected)),updated_at=int(time.time())))
                    db.execute(update(s.policy).where(s.policy.c.id=='gameplay').values(enabled=True))
                elif action=='deny':
                    selected.difference_update((*GAMEPLAY_SCOPES,RECOVERY_SCOPE))
                    db.execute(update(a.clients).where(a.clients.c.client_id==CLIENT).values(
                        scopes=scopes(' '.join(selected)),updated_at=int(time.time())))
                    db.execute(update(s.policy).where(s.policy.c.id=='gameplay').values(enabled=False,stream_verified_at=None))
                    # Kill stops writes immediately. Already accumulated clocks
                    # remain clamped at their leases; do not silently transfer
                    # timing authority back to a legacy client.
                elif action=='enable-stream':
                    if not core.enabled(db):raise CommandError('Enable separately consented gameplay first.')
                    db.execute(update(s.policy).where(s.policy.c.id=='gameplay').values(stream_verified_at=int(time.time())))
                elif action=='disable-stream':
                    db.execute(update(s.policy).where(s.policy.c.id=='gameplay').values(stream_verified_at=None))
                service.audit(db,'operator_gameplay','allow',action)
                self.stdout.write(json.dumps({'operation':action,'enabled_state_preserved':True,
                    'owner_allowlist_preserved':True,'existing_grants_elevated':False,
                    'credentials_issued':False,'services_restarted':False,
                    'gameplay':core.descriptor(db)}))
        except CommandError:raise
        except Exception:
            raise CommandError('Gameplay operation failed; no credential output. Inspect candidate/schema and verification evidence.') from None
