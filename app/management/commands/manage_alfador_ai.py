"""Operator-only schema/pilot management; never mint/display AI credentials."""
import json
import time

from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import select, insert, update, delete, inspect

from app.alfador_tracker.database import engine, session
from app.alfador_ai import schema as s, service
from app.alfador_ai.protocol import CLIENT, CONSENT_V2


class Command(BaseCommand):
    help = 'Install a backed-up independent AI schema or explicitly configure the owner pilot. Never issue tokens.'

    def add_arguments(self, parser):
        sub = parser.add_subparsers(dest='operation', required=True)
        sub.add_parser('install')
        sub.add_parser('status')
        sub.add_parser('disable')
        sub.add_parser('disable-activity')
        sub.add_parser('prune')
        sub.add_parser('verify-mysql')
        configure = sub.add_parser('configure')
        configure.add_argument('--owner-user-id', type=int, action='append', required=True)
        configure.add_argument('--confirm-mtls-transport', action='store_true', required=True)
        configure.add_argument('--confirm-log-redaction', action='store_true', required=True)
        activity = sub.add_parser('configure-activity')
        activity.add_argument('--verified-core-release', required=True)
        activity.add_argument('--verified-desktop-version', required=True)
        activity.add_argument('--confirm-v1-v2-compatibility', action='store_true', required=True)
        activity.add_argument('--confirm-activity-transport', action='store_true', required=True)
        activity.add_argument('--confirm-log-redaction', action='store_true', required=True)

    def handle(self, *args, **options):
        action = options['operation']
        if action == 'install':
            from app.alfador_tracker.operations import backup_database
            try:
                inspector = inspect(engine())
                for table in s.metadata.sorted_tables:
                    if inspector.has_table(table.name) and {c['name'] for c in inspector.get_columns(table.name)} != set(table.c.keys()):
                        raise CommandError('Existing AI schema requires a separately reviewed migration.')
                directory = backup_database()
                s.metadata.create_all(engine())
                with session() as db:
                    if not db.execute(select(s.clients).where(s.clients.c.id == CLIENT)).first():
                        db.execute(insert(s.clients).values(id=CLIENT, enabled=False, owners='[]', updated_at=int(time.time())))
                    if not db.execute(select(s.activity_policy).where(s.activity_policy.c.id == 'activity')).first():
                        db.execute(insert(s.activity_policy).values(id='activity', enabled=False,
                            core_release='', desktop_version='', updated_at=int(time.time())))
                self.stdout.write(json.dumps({'schema_installed': True, 'new_registration_enabled': False,
                    'backup_directory': str(directory), 'existing_registration_preserved': True, 'credentials_issued': False}))
            except Exception:
                raise CommandError('AI schema installation failed; inspect private backup evidence. No activation is implied.') from None
            return
        if not inspect(engine()).has_table(s.clients.name):
            raise CommandError('AI schema is not installed. Run the explicit backup/install step first.')
        if action == 'verify-mysql':
            from app.alfador_ai.mysql_verification import verify
            try:
                self.stdout.write(json.dumps(verify(engine()), sort_keys=True))
            except Exception as exc:
                raise CommandError('AI MySQL fixture verification failed (' + type(exc).__name__ + '); no activation is implied.') from None
            return
        with session() as db:
            now = int(time.time())
            if action in ('configure-activity', 'disable-activity'):
                # Same first lock as ordinary authorization: client before gate/grants.
                client = db.execute(select(s.clients).where(s.clients.c.id == CLIENT).with_for_update()).mappings().one()
                if not inspect(engine()).has_table(s.activity_policy.name):
                    raise CommandError('Install the additive activity schema first.')
                gate = db.execute(select(s.activity_policy).where(s.activity_policy.c.id == 'activity').with_for_update()).mappings().first()
                if not gate:
                    raise CommandError('Install the disabled activity registration first.')
                if action == 'configure-activity':
                    import re
                    core, desktop = options['verified_core_release'], options['verified_desktop_version']
                    if (not client['enabled'] or not json.loads(client['owners']) or
                            not re.fullmatch(r'[A-Za-z0-9._-]{1,120}', core) or
                            not re.fullmatch(r'[0-9]+\.[0-9]+\.[0-9]+', desktop) or
                            core in ('r53', '20261110-r53')):
                        raise CommandError('Enabled owner pilot and verified compatible releases are required; r53 is v1-only.')
                    db.execute(update(s.activity_policy).where(s.activity_policy.c.id == 'activity').values(
                        enabled=True, core_release=core, desktop_version=desktop, updated_at=now))
                else:
                    db.execute(update(s.activity_policy).where(s.activity_policy.c.id == 'activity').values(enabled=False, updated_at=now))
                    db.execute(update(s.grants).where(s.grants.c.consent_version == CONSENT_V2,
                        s.grants.c.revoked_at.is_(None)).values(revoked_at=now))
                service.audit(db, 'operator_' + action.replace('-', '_'))
            elif action == 'configure':
                owners = sorted(set(options['owner_user_id']))
                if not 1 <= len(owners) <= 100 or any(x <= 0 for x in owners):
                    raise CommandError('A bounded explicit owner allowlist is required.')
                if not db.execute(select(s.clients).where(s.clients.c.id == CLIENT).with_for_update()).first():
                    raise CommandError('Run install before configure.')
                for owner in owners:
                    service.account(db, owner)
                db.execute(update(s.clients).where(s.clients.c.id == CLIENT).values(enabled=True, owners=json.dumps(owners), updated_at=now))
                db.execute(update(s.grants).where(s.grants.c.owner_id.notin_(owners), s.grants.c.revoked_at.is_(None)).values(revoked_at=now))
                service.audit(db, 'operator_configure')
            elif action == 'disable':
                db.execute(update(s.clients).where(s.clients.c.id == CLIENT).values(enabled=False, updated_at=now))
                # Re-enabling must not resurrect old AI grants.
                db.execute(update(s.grants).where(s.grants.c.revoked_at.is_(None)).values(revoked_at=now))
                service.audit(db, 'operator_disable')
            elif action == 'prune':
                from app.alfador_ai.research_cleanup import prune
                prune(db, now)
                if inspect(db.connection()).has_table(s.steam_budgets.name):
                    db.execute(delete(s.steam_budgets).where(s.steam_budgets.c.updated_at < now - 120))
                db.execute(delete(s.audits).where(s.audits.c.created_at < now - 180 * 86400))
                db.execute(delete(s.rates).where(s.rates.c.window < now // 60 - 2))
                db.execute(delete(s.authorizations).where(s.authorizations.c.expires_at < now - 86400))
                # Retain used refresh credentials until family expiry for replay detection.
                db.execute(delete(s.credentials).where(s.credentials.c.expires_at < now - 86400))
            row = db.execute(select(s.clients).where(s.clients.c.id == CLIENT)).mappings().one()
            self.stdout.write(json.dumps({'enabled': bool(row['enabled']), 'owner_ids': json.loads(row['owners']),
                'activity_enabled': service.activity_enabled(db),
                'credentials_issued': False, 'tracker_registration_changed': False, 'live_acceptance_claimed': False}))
