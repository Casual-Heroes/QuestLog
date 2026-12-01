"""Local operator lifecycle. Deliberately cannot mint or display credentials."""
import json
import time
from django.core.management.base import BaseCommand, CommandError
from sqlalchemy import select, update, delete, text
from app.alfador_tracker.database import engine, session
from app.alfador_tracker.operations import install
from app.alfador_tracker import schema as s, service
from app.alfador_tracker.protocol import CLIENT, opaque, BUILD_WRITE_SCOPE, JOURNEY_LIFECYCLE_SCOPE, scopes
from app.alfador_tracker.protocol import GAME_READ_SCOPE, GAME_ANALYZE_SCOPE


class Command(BaseCommand):
    help='Back up/install, configure or prune the independent Tracker boundary; never issue credentials.'
    def add_arguments(self,parser):
        sub=parser.add_subparsers(dest='operation',required=True)
        sub.add_parser('install')
        configure=sub.add_parser('configure')
        configure.add_argument('--owner-user-id',type=int,action='append',required=True)
        group=configure.add_mutually_exclusive_group(required=True)
        group.add_argument('--enable',action='store_true');group.add_argument('--disable',action='store_true')
        configure.add_argument('--confirm-log-redaction',action='store_true',
            help='Operator attestation after proxy/Gunicorn query and referrer logging are disabled.')
        writes=configure.add_mutually_exclusive_group()
        writes.add_argument('--allow-build-write',action='store_true',help='Permit new explicit browser consent for build editing; existing grants are not elevated.')
        writes.add_argument('--deny-build-write',action='store_true',help='Remove build-write from the allowed policy; read-only grants remain valid.')
        sub.add_parser('status');sub.add_parser('prune');sub.add_parser('verify-mysql');sub.add_parser('verify-build-edits')
        allow=sub.add_parser('allow-build-write',help='After live logging verification, add only the write registration; preserve enabled state, owners and existing grants.')
        allow.add_argument('--confirm-log-redaction',action='store_true',required=True)
        lifecycle=sub.add_parser('allow-journey-lifecycle',help='Allow new explicit end/reopen consent; preserve owners, build permissions and old grants.')
        lifecycle.add_argument('--confirm-log-redaction',action='store_true',required=True)
        sub.add_parser('deny-journey-lifecycle',help='Remove only Journey lifecycle registration; unchanged read-only grants remain valid.')
        data=sub.add_parser('allow-game-data',help='Register new explicit catalog/calculation consent; preserve owners and existing grants. No writes.')
        data.add_argument('--confirm-log-redaction',action='store_true',required=True)
        reads=sub.add_parser('verify-reads');reads.add_argument('--owner-user-id',type=int,required=True)
    def handle(self,*args,**options):
        action=options['operation']
        if action=='install':
            try:directory=install(engine())
            except Exception as exc:
                safe={'backup_privilege_denied','backup_option_unsupported','backup_connection_failed',
                      'backup_option_file_unavailable','backup_tool_failed'}
                reason=str(exc) if str(exc) in safe else type(exc).__name__
                raise CommandError('Tracker installation failed ('+reason+'); no backup is implied by this error.') from None
            self.stdout.write('Installed with issuance disabled. Verified private backup: '+str(directory))
            return
        if action=='verify-mysql':
            from app.alfador_tracker.mysql_verification import verify
            self.stdout.write(json.dumps(verify(engine()),sort_keys=True))
            return
        if action=='verify-build-edits':
            from app.alfador_tracker.mysql_editing_verification import verify
            try:result=verify(engine())
            except Exception as exc:
                # Never expose driver/SQL exception values or fixture credentials.
                raise CommandError('Tracker build verification failed ('+type(exc).__name__+'); write registration was not changed.') from None
            self.stdout.write(json.dumps(result,sort_keys=True))
            return
        if action=='verify-reads':
            from pathlib import Path
            from jsonschema import Draft202012Validator,FormatChecker
            from app.alfador_tracker import reads
            spec=json.loads(Path(reads.__file__).with_name('openapi.json').read_text())
            def validate(name,value):
                validator=Draft202012Validator({'$ref':'#/components/schemas/'+name,
                    'components':spec['components']},format_checker=FormatChecker())
                # Never include private data or schema-validation exception values in output.
                if next(validator.iter_errors(value),None) is not None:
                    raise CommandError('Tracker read projection failed schema validation: '+name)
            with session() as db:
                owner=options['owner_user_id'];service.account(db,owner)
                builds=reads.builds(db,owner,{});validate('BuildPage',builds)
                for row in builds['items']:validate('Build',reads.build_detail(db,owner,row['id']))
                journeys=reads.journeys(db,owner,{});validate('JourneyPage',journeys)
                for row in journeys['items']:
                    validate('Journey',reads.journey_detail(db,owner,row['id']))
                    validate('BossPage',reads.bosses(db,owner,row['id'],{}))
                self.stdout.write(json.dumps({'builds_verified':len(builds['items']),
                    'journeys_verified':len(journeys['items']),'schema_validation':'passed',
                    'credentials_issued':False,'game_data_writes':False}))
            return
        with session() as db:
            if action=='allow-game-data':
                if not options['confirm_log_redaction']:raise CommandError('Live log redaction verification is required.')
                db.execute(select(s.clients).where(s.clients.c.client_id==CLIENT).with_for_update()).mappings().one()
                current=service.policy(db,active=False)
                if not current['enabled'] or not current['owners']:raise CommandError('An enabled owner-restricted pilot is required.')
                for owner in current['owners']:service.account(db,owner)
                allowed=scopes(' '.join(sorted(set(current['scopes'].split())|{GAME_READ_SCOPE,GAME_ANALYZE_SCOPE})))
                db.execute(update(s.clients).where(s.clients.c.client_id==CLIENT).values(scopes=allowed,updated_at=int(time.time())))
                service.audit(db,'operator_game_data','allow','logging_verified')
                self.stdout.write(json.dumps({'enabled':True,'owner_ids':current['owners'],
                    'game_read_scope_registered':True,'game_analyze_scope_registered':True,
                    'existing_grants_elevated':False,'writes_added':False}))
            elif action in ('allow-build-write','allow-journey-lifecycle'):
                if not options['confirm_log_redaction']:raise CommandError('Live log redaction verification is required.')
                db.execute(select(s.clients).where(s.clients.c.client_id==CLIENT).with_for_update()).mappings().one()
                current=service.policy(db,active=False)
                if not current['enabled']:raise CommandError('The existing Tracker client must already be enabled.')
                for owner in current['owners']:service.account(db,owner)
                if not current['owners']:raise CommandError('An existing explicit owner allowlist is required.')
                scope=BUILD_WRITE_SCOPE if action=='allow-build-write' else JOURNEY_LIFECYCLE_SCOPE
                allowed=scopes(' '.join(sorted(set(current['scopes'].split())|{scope})))
                db.execute(update(s.clients).where(s.clients.c.client_id==CLIENT).values(scopes=allowed,updated_at=int(time.time())))
                service.audit(db,'operator_build_write' if action=='allow-build-write' else 'operator_journey_lifecycle','allow','logging_verified')
                self.stdout.write(json.dumps({'enabled':True,'owner_ids':current['owners'],
                    ('write_scope_registered' if action=='allow-build-write' else 'lifecycle_scope_registered'):True,
                    'existing_grants_elevated':False}))
            elif action=='deny-journey-lifecycle':
                db.execute(select(s.clients).where(s.clients.c.client_id==CLIENT).with_for_update()).mappings().one()
                current=service.policy(db,active=False)
                allowed=scopes(' '.join(value for value in current['scopes'].split() if value!=JOURNEY_LIFECYCLE_SCOPE))
                db.execute(update(s.clients).where(s.clients.c.client_id==CLIENT).values(scopes=allowed,updated_at=int(time.time())))
                service.audit(db,'operator_journey_lifecycle','allow','disabled')
                self.stdout.write(json.dumps({'lifecycle_scope_registered':False,'existing_grants_elevated':False}))
            elif action=='configure':
                if options['enable'] and not options['confirm_log_redaction']:
                    raise CommandError('Verify proxy/Gunicorn log redaction first, then explicitly use --confirm-log-redaction.')
                owners=sorted(set(options['owner_user_id']))
                if not owners or len(owners)>100:raise CommandError('Provide 1-100 exact owner IDs.')
                for owner in owners:
                    if owner<=0:raise CommandError('Owner IDs must be positive.')
                    service.account(db,owner)
                current=service.policy(db,active=False)
                permitted=set(current['scopes'].split())
                if options['allow_build_write']:permitted.add(BUILD_WRITE_SCOPE)
                if options['deny_build_write']:permitted.discard(BUILD_WRITE_SCOPE)
                allowed=scopes(' '.join(sorted(permitted)))
                result=db.execute(update(s.clients).where(s.clients.c.client_id==CLIENT).values(
                    enabled=bool(options['enable']),allowed_owners=json.dumps(owners),scopes=allowed,updated_at=int(time.time())))
                if result.rowcount!=1:raise CommandError('Install the dedicated schema first.')
                if options['disable']:
                    db.execute(update(s.grants).where(s.grants.c.client_id==CLIENT,
                        s.grants.c.revoked_at.is_(None)).values(revoked_at=int(time.time()),revocation_reason='operator_disabled'))
                service.audit(db,'operator_configure','allow','enabled' if options['enable'] else 'disabled')
                self.stdout.write('Tracker policy updated; enabled='+str(bool(options['enable']))+'; allowed owner IDs='+','.join(map(str,owners)))
            elif action=='status':
                p=service.policy(db,active=False)
                self.stdout.write(json.dumps({'client_id':CLIENT,'enabled':bool(p['enabled']),
                    'owner_ids':p['owners'],'minimum_app_version':p['minimum_version'],
                    'protocol_version':1,'scopes':p['scopes'].split()}))
            elif action=='prune':
                now=int(time.time())
                # Refresh reuse evidence survives until its family absolutely expires.
                old_grants=select(s.grants.c.id).where(s.grants.c.absolute_expires_at<now-86400)
                db.execute(delete(s.credentials).where(s.credentials.c.grant_id.in_(old_grants)))
                db.execute(delete(s.grants).where(s.grants.c.absolute_expires_at<now-86400))
                db.execute(delete(s.credentials).where(s.credentials.c.kind=='access',s.credentials.c.expires_at<now-86400))
                db.execute(delete(s.authorizations).where(s.authorizations.c.expires_at<now-86400))
                db.execute(delete(s.rates).where(s.rates.c.expires_at<now))
                db.execute(delete(s.audits).where(s.audits.c.created_at<now-180*86400))
                self.stdout.write('Expired Tracker lifecycle records pruned; game data and legacy keys untouched.')
