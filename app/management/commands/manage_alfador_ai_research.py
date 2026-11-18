"""Explicit schema preparation and root-verified owner-only research pilot."""
import json
import time

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import inspect, select, insert

from app.alfador_tracker.database import engine, session
from app.alfador_tracker.operations import backup_database
from app.alfador_ai import research_schema as s, research_policy, service
from app.alfador_ai import research_sessions_schema as broker_schema


class Command(BaseCommand):
    help = 'Prepare research, or register the owner pilot using a fresh root verification receipt. Never issue tokens.'

    def add_arguments(self, parser):
        parser.add_argument('operation', choices=('status', 'install', 'verify-mysql', 'pin-releases', 'configure-pilot', 'disable'))

    def handle(self, *args, **options):
        try:
            if options['operation'] in ('configure-pilot', 'disable'):
                import os
                from app.alfador_ai import research_activation
                if os.geteuid() != 0:
                    raise CommandError('Run this operator action as root; no password or token is accepted by the command.')
                with session() as db:
                    result = (research_activation.configure(db, research_activation.load_proof(), int(time.time()))
                        if options['operation'] == 'configure-pilot' else research_activation.disable(db, int(time.time())))
                self.stdout.write(json.dumps(result, sort_keys=True))
                return
            if options['operation'] == 'verify-mysql':
                from app.alfador_ai.mysql_research_verification import verify
                self.stdout.write(json.dumps(verify(engine()), sort_keys=True))
                return
            if options['operation'] == 'pin-releases':
                import hashlib
                import os
                from pathlib import Path
                from sqlalchemy import update
                from app.alfador_ai import research_pins
                from app.alfador_ai.protocol import Denied
                base = Path('/srv/ch-webserver/app/runtime_data/ai_research_pins')
                if any(path.is_symlink() for path in (base, *base.parents)):
                    raise CommandError('Pin destination must not be a symlink.')
                base.mkdir(mode=0o755, parents=True, exist_ok=True)
                reports = []
                for game in ('elden_ring', 'err', 'ffxiv'):
                    manifest, pin = research_pins.build(game)
                    raw = research_pins.canonical(manifest)
                    checksum = hashlib.sha256(raw).hexdigest()
                    path = base / ('research-native-dependencies-'+checksum+'.json')
                    if path.exists():
                        if path.read_bytes() != raw:
                            raise CommandError('Immutable pin destination differs.')
                    else:
                        with path.open('xb') as target:
                            os.fchmod(target.fileno(), 0o644)
                            target.write(raw); target.flush(); os.fsync(target.fileno())
                    pin['files'] = [{'path': str(path.relative_to(research_pins.ROOT)), 'sha256': checksum}]
                    with session() as db:
                        if research_policy.enabled(db):
                            raise CommandError('Disable research before replacing native pins.')
                        old = db.execute(select(broker_schema.releases).where(
                            broker_schema.releases.c.game == game).with_for_update()).first()
                        statement = update(broker_schema.releases).where(broker_schema.releases.c.game == game) if old else insert(broker_schema.releases)
                        db.execute(statement.values(game=game, document_json=json.dumps(pin, sort_keys=True)))
                        from app.alfador_ai.research_adapters import release
                        release(db, game)
                    reports.append({'game': game, 'version': pin['version'],
                        'manifest_sha256': checksum, 'dependency_files': len(manifest['files']),
                        'data_digest': pin['data_digest'], 'calculator_digest': pin['calculator_digest']})
                self.stdout.write(json.dumps({'pins': reports, 'registration_changed': False,
                    'credentials_issued': False, 'services_restarted': False}, sort_keys=True))
                return
            if options['operation'] == 'install':
                target = engine(); inspector = inspect(target)
                for table in (*s.metadata.tables.values(), *broker_schema.metadata.tables.values()):
                    if inspector.has_table(table.name) and {c['name'] for c in inspector.get_columns(table.name)} != set(table.c.keys()):
                        raise CommandError('Existing research schema differs; no automatic ALTER.')
                backup = backup_database()
                s.metadata.create_all(target)
                broker_schema.metadata.create_all(target)
                with session() as db:
                    if not research_policy.ready(db):
                        raise CommandError('Research schema verification failed.')
                    if db.execute(select(s.policy.c.id).where(s.policy.c.id == 'research')).first() is None:
                        db.execute(insert(s.policy).values(id='research', enabled=False, owner_ids='[]',
                            core_release='', desktop_version='', broker_verified=False,
                            transport_verified=False, updated_at=int(time.time())))
                    # MySQL treats zero in an AUTO_INCREMENT PK as a generated
                    # identity. Explicit positive IDs avoid a duplicate slot 1.
                    for worker in range(1, 5):
                        if db.execute(select(broker_schema.workers.c.id).where(broker_schema.workers.c.id == worker)).first() is None:
                            db.execute(insert(broker_schema.workers).values(id=worker, expires_at=0))
                    service.audit(db, 'research_schema_installed')
                self.stdout.write(json.dumps({'schema_installed': True, 'backup_directory': str(backup),
                    'research_enabled': False, 'existing_grants_changed': False,
                    'credentials_issued': False, 'services_restarted': False}))
                return
            with session() as db:
                self.stdout.write(json.dumps(research_policy.descriptor(db)))
        except CommandError:
            raise
        except Exception:
            raise CommandError('Research schema operation failed. No activation or credential output.') from None
