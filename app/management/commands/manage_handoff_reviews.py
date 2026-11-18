"""Explicit owner registration and metadata polling; no received artifact is executed."""
import json
import os
import time
from django.core.management.base import BaseCommand,CommandError
from sqlalchemy import inspect,select,insert,update
from app.alfador_tracker.database import session,engine
from app.alfador_tracker.operations import backup_database
from app.fluxer_guild.models import WebFluxerWebhookConfig
from questlog_handoff_reviews import store as s,worker


class Command(BaseCommand):
    help=__doc__
    def add_arguments(self,parser):
        parser.add_argument('operation',choices=('install','status','enable','disable','poll','context-enable','context-disable'))
        parser.add_argument('--owner-user-id',type=int,action='append')
    def handle(self,*args,**options):
        operation=options['operation']
        try:
            if operation in ('install','enable','disable','context-enable','context-disable') and os.geteuid()!=0:raise s.Rejected('root_operator_required')
            if operation=='install':
                owners=options['owner_user_id'];s.require(owners and len(owners)<=10 and all(i>0 for i in owners),'explicit_owner_allowlist_required')
                # A complete private backup is mandatory before additive schema work.
                backup=backup_database();dbengine=engine();checker=inspect(dbengine)
                existing=[t for t in s.metadata.tables if checker.has_table(t)]
                s.require(not existing or len(existing)==len(s.metadata.tables),'partial_schema_requires_review')
                if existing:
                    with session() as db:s.require(s.ready(db),'existing_schema_requires_review')
                else:s.metadata.create_all(dbengine)
                with session() as db:s.require(s.ready(db),'installed_schema_requires_review')
                with session() as db:
                    row=db.execute(select(s.policy).where(s.policy.c.id=='handoffs').with_for_update()).mappings().first()
                    if row:s.require(json.loads(row['owner_ids'])==sorted(set(owners)),'existing_owners_preserved_review_required')
                    else:db.execute(insert(s.policy).values(id='handoffs',enabled=False,owner_ids=json.dumps(sorted(set(owners))),generation='',position=0))
                    cfg=db.query(WebFluxerWebhookConfig).filter_by(event_type='handoff_review').first()
                    if not cfg:
                        now=int(time.time());db.add(WebFluxerWebhookConfig(event_type='handoff_review',label='Handoff Review Alerts',
                            is_enabled=False,embed_color='#FEE75C',created_at=now,updated_at=now))
                with session() as db:s.require(s.ready(db),'installed_schema_requires_review')
                result={'status':'schema_installed_registration_preserved','database_backup':str(backup),'services_restarted':False,'execution_supported':False}
            elif operation in ('enable','disable'):
                with session() as db:
                    s.require(s.ready(db),'schema_not_installed')
                    row=db.execute(select(s.policy).where(s.policy.c.id=='handoffs').with_for_update()).mappings().first()
                    s.require(row is not None and json.loads(row['owner_ids']),'registration_missing')
                    db.execute(update(s.policy).where(s.policy.c.id=='handoffs').values(enabled=operation=='enable'))
                    s.audit(db,{'id':'policy','revision':0},'operator_'+operation)
                result={'enabled':operation=='enable','execution_supported':False}
            elif operation in ('context-enable','context-disable'):
                from questlog_handoff_reviews import context
                with session() as db:result=context.configure(db,operation=='context-enable')
            elif operation=='poll':
                intake=worker.poll()
                from questlog_handoff_reviews import context,bridge
                result={'intake':intake,'context':context.enrich() if intake.get('enabled') else {'skipped':True}}
                if intake.get('enabled'):
                    try:result['decision_bridge']=bridge.run()
                    except Exception:result['decision_bridge']={'status':'retry_pending','reason':'decision_exchange_unavailable','execution_supported':False}
                result['notifications']=worker.notices() if intake.get('enabled') else {'skipped':True}
            else:
                from questlog_handoff_reviews import context
                with session() as db:
                    row=db.execute(select(s.policy).where(s.policy.c.id=='handoffs')).mappings().one()
                    result={'enabled':bool(row['enabled']),'context_enabled':context.enabled(db),'owner_ids':json.loads(row['owner_ids']),
                        'last_poll_at':row['last_poll_at'],'execution_supported':False}
            self.stdout.write(json.dumps(result))
        except Exception as error:
            code=error.code if isinstance(error,s.Rejected) else 'handoff_review_operation_failed'
            raise CommandError(code) from None
