"""Operator policy only. Never creates or displays a worker private key/token."""
import json,os
from django.core.management.base import BaseCommand,CommandError
from app.alfador_tracker.database import session
from questlog_handoff_reviews import store as h
from questlog_dispatcher import state as s

class Command(BaseCommand):
    def add_arguments(self,parser):
        parser.add_argument('operation',choices=('initialize','status','enable','disable','review-pilot','register-executor'))
        parser.add_argument('--plan');parser.add_argument('--plan-sha256')
        for name in ('registration','registration-sha256','proof','proof-sha256','config-sha256'):
            parser.add_argument('--'+name)
        parser.add_argument('--expected-revision',type=int)
    def handle(self,*args,**options):
        try:
            op=options['operation']
            if op!='status':h.require(os.geteuid()==0,'root_operator_required')
            if op=='review-pilot':
                from questlog_dispatcher import pilot
                h.require(options.get('plan') and options.get('plan_sha256'),'exact_pilot_plan_required')
                plan=pilot.read_plan(options['plan'],options['plan_sha256'])
                with session() as db:value=pilot.apply(db,plan,options['plan_sha256'])
                self.stdout.write(json.dumps(value));return
            if op=='register-executor':
                from questlog_dispatcher import executor_registration as native
                h.require(all(options.get(key) is not None for key in
                    ('registration','registration_sha256','proof','proof_sha256','config_sha256','expected_revision')),
                    'exact_native_registration_and_proof_required')
                registration=native.read(options['registration'],options['registration_sha256'])
                proof=native.read(options['proof'],options['proof_sha256'])
                with session() as db:value=native.apply(db,registration,proof,options['proof_sha256'],options['config_sha256'],options['expected_revision'])
                self.stdout.write(json.dumps(value));return
            with session() as db:
                if op=='initialize':s.initialize(db)
                if op in ('enable','disable'):
                    s.lock(db);p=s.policy(db);s.bump(db,'dispatcher_policy',p,enabled=op=='enable')
                value=s.latest(db,'dispatcher_policy',s.SEED,required=False) if op=='status' else s.policy(db)
            self.stdout.write(json.dumps({'policy':value,'schema_changed':False,'services_restarted':False,
                'credentials_issued':False,'worker_threads_created':False}))
        except Exception as error:raise CommandError(error.code if isinstance(error,h.Rejected) else 'dispatcher_operator_action_failed') from None
