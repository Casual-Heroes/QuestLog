"""Exact operator-reviewed three-worker/read-only setup. No installers or restarts."""
import hashlib,json,os,time
from pathlib import Path
from uuid import NAMESPACE_URL,uuid5
from sqlalchemy import select
from questlog_handoff_reviews import store as h
from . import state as s,service as d,wire as w,contracts

ROOT=Path(__file__).resolve().parents[1]
SCHEMA='questlog.dispatcher.review-pilot-plan.v1'


def validate(value):
    w.closed(value,('schema','owner_id','prepared_at','expires_at','contract_digest','source_manifest','workers'))
    h.require(value['schema']==SCHEMA and type(value['owner_id']) is int and value['owner_id']==1,'invalid_pilot_owner')
    h.require(type(value['prepared_at']) is int and type(value['expires_at']) is int and
        0<value['expires_at']-value['prepared_at']<=86400,'invalid_pilot_window')
    w.digest(value['contract_digest'])
    h.require(isinstance(value['source_manifest'],dict) and 1<=len(value['source_manifest'])<=40,'pilot_source_pins_required')
    for name,digest in value['source_manifest'].items():
        h.require(isinstance(name,str) and not Path(name).is_absolute() and '..' not in Path(name).parts
            and name.endswith('.py') and name.startswith(('questlog_dispatcher/','questlog_handoff_reviews/','app/management/commands/manage_questlog_dispatcher.py')),
            'invalid_pilot_source_pin')
        w.digest(digest)
    h.require(isinstance(value['workers'],list) and len(value['workers'])==3,'three_review_workers_required')
    teams=[];keys=[];identities=[];chats=[]
    for entry in value['workers']:
        w.closed(entry,('registration','evidence_archive_sha256','tasks'))
        registration=w.registration(entry['registration']);w.digest(entry['evidence_archive_sha256'])
        h.require(registration['enabled'] and registration['recipes']=={} and registration['verification_sha256'] is None
            and set(registration['allowed_actions'])<=set(w.DEVELOPMENT) and 'review' in registration['allowed_actions'],
            'review_pilot_cannot_register_privileged_actions')
        teams.append(registration['team']);keys.append(registration['public_key']);identities.append(registration['worker_id']);chats.append(registration['chat_id'])
        h.require(isinstance(entry['tasks'],list) and len(entry['tasks'])==2,'two_readonly_canaries_required')
        for task in entry['tasks']:
            w.task(task)
            h.require(task['worker_id']==registration['worker_id'] and task['action']=='review'
                and task['dependencies']==[] and task['timeout_seconds']<=180,'only_readonly_canaries_allowed')
    h.require(set(teams)=={'server_b','desktop','addon'} and len(set(keys))==3
        and len(set(identities))==3 and len(set(chats))==3,'distinct_exact_workers_required')
    return value


def read_plan(path,expected_sha256):
    w.digest(expected_sha256);path=Path(path)
    h.require(not any(item.is_symlink() for item in (path,*path.parents)),'pilot_plan_symlink_refused')
    h.require(path.is_file() and path.stat().st_size<=80000,'invalid_pilot_plan_file')
    raw=path.read_bytes()
    h.require(hashlib.sha256(raw).hexdigest()==expected_sha256,'pilot_plan_hash_changed',409)
    value=validate(h.decode(raw))
    h.require(value['prepared_at']-60<=int(time.time())<value['expires_at'],'pilot_plan_expired',409)
    h.require(value['contract_digest']==h.digest(contracts.openapi()),'pilot_contract_changed',409)
    for name,expected in value['source_manifest'].items():
        source=ROOT/name
        h.require(source.is_file() and not any(item.is_symlink() for item in (source,*source.parents))
            and hashlib.sha256(source.read_bytes()).hexdigest()==expected,'pilot_source_changed',409)
    return value


def apply(db,value,plan_sha256):
    validate(value);w.digest(plan_sha256)
    owner=value['owner_id'];h.authorized(db,owner)
    h.require(d.owner_active(db,owner),'pilot_owner_unavailable',403)
    marker=str(uuid5(NAMESPACE_URL,'dispatcher-review-pilot:'+plan_sha256))
    # Initialization and every registration/task are committed atomically by the caller.
    s.initialize(db);s.lock(db)
    prior=db.execute(select(h.events.c.plan_json).where(h.events.c.id==marker)).first()
    if prior:return {**h.decode(prior[0]),'replayed':True,'enabled':s.policy(db)['enabled']}
    policy=s.policy(db);h.require(policy['owner_id']==owner,'wrong_dispatcher_owner',403)
    h.require(not s.all_latest(db,'dispatcher_task'),'existing_dispatcher_tasks_require_reconciliation',409)
    h.require(not s.all_latest(db,'dispatcher_worker'),'existing_registrations_require_explicit_review',409)
    s.bump(db,'dispatcher_policy',policy,enabled=True)
    registrations=[];task_ids=[]
    for entry in value['workers']:
        worker=d.register(db,entry['registration'],0)
        registrations.append({'worker_id':worker['id'],'team':worker['team'],'chat_id':worker['chat_id'],
            'binding_digest':worker['binding_digest'],'revision':worker['revision']})
        first=d.create(db,entry['tasks'][0],owner)
        second=d.create(db,{**entry['tasks'][1],'dependencies':[first['id']]},owner)
        task_ids.append({'team':worker['team'],'first':first['id'],'second':second['id']})
    receipt={'schema':'questlog.dispatcher.review-pilot-applied.v1','status':'registered_six_readonly_canaries_queued',
        'plan_sha256':plan_sha256,'enabled':True,'registrations':registrations,'tasks':task_ids,
        'historical_approvals_reexecuted':False,'verification_elevated':False,'privileged_recipes_registered':False,
        'services_restarted':False,'background_services_installed':False,'live_acceptance':False}
    s.event(db,s.SEED,'dispatcher_pilot_apply',receipt,'dispatcher-review-pilot:'+plan_sha256)
    return receipt
