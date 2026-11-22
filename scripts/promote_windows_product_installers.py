"""Exact operator-only registration transition; never install a product or job."""
import hashlib
import json
import os
import time
from pathlib import Path

from app.alfador_tracker.database import session
from questlog_dispatcher import executor_registration as native,service,state,wire
from questlog_handoff_reviews import store as h

BASE=Path('/srv/ch-webserver/runtime_data/reviews/20261121-product-installation01')


def load_plan(pin):
    wire.digest(pin)
    raw=(BASE/'windows-installer-activation-plan01.json').read_bytes()
    h.require(hashlib.sha256(raw).hexdigest()==pin,'exact_windows_installer_plan_required')
    plan=h.decode(raw)
    h.require(set(plan['roles'])=={'desktop','ffxiv','wow'}
        and plan['product_changes'] is False and plan['tasks_approved'] is False,
        'worker_only_bootstrap_required')
    for name,expected in plan['server_files'].items():
        native.read(name,expected) if name.endswith('.json') else h.require(
            hashlib.sha256(Path(name).read_bytes()).hexdigest()==expected,'bootstrap_source_changed')
    return plan


def evidence(spec):
    registration=native.read(spec['registration_file'],spec['registration_sha256'])
    proof=native.read(spec['proof_file'],spec['proof_sha256'])
    wire.registration(registration)
    stable={k:v for k,v in registration.items() if k not in ('enabled','verification_sha256')}
    h.require(registration['worker_id']==spec['worker_id'] and registration['recipes']==spec['recipes']
        and registration['enabled'] is True and proof.get('schema')=='questlog.executor.native-sandbox-proof.v1'
        and proof.get('status')=='passed' and proof.get('platform')=='nt'
        and proof.get('configuration_sha256')==spec['config_sha256']
        and proof.get('registration_binding_digest')==h.digest(stable)
        and proof.get('model_turn_started') is False and proof.get('command_cancellation_verified') is True
        and registration['worktree'] in proof.get('source_roots',[])
        and all(proof.get('checks',{}).get(k) is True for k in (
            'network_denied','private_read_denied','private_write_denied','source_write_allowed')),
        'matching_windows_installer_proof_required')
    return registration,proof


def validate_workers(db,plan,mode,now=None):
    now=time.time() if now is None else now
    ids={s['worker_id'] for s in plan['roles'].values()}
    h.require(not any(t['worker_id'] in ids and (t['state'] in service.ACTIVE or
        t['state']=='queued' and (t['authorized_until'] or 0)>now)
        for t in state.all_latest(db,'dispatcher_task')),'active_or_authorized_windows_work_preserved')
    values={}
    for role,spec in plan['roles'].items():
        registration,proof=evidence(spec)
        current=state.latest(db,'dispatcher_worker',spec['worker_id'])
        extra=1 if mode=='promote' else 0
        h.require(current['revision']==spec['expected_revision']+extra
            and current['enabled']==(mode!='promote')
            and current['binding_digest']==spec['old_binding_digest'],'windows_registration_changed')
        h.require(all(current[k]==registration[k] for k in (
            'worker_id','device_id','repository','worktree','chat_id','lock_id','public_key','team')),
            'windows_identity_reassignment_forbidden')
        h.require(set(registration['allowed_actions'])==set(current['allowed_actions'])|{'install','rollback'}
            and not {'activate','restart'} & set(registration['allowed_actions']),
            'only_pinned_install_and_rollback_added')
        values[role]=(current,registration,proof)
    return values


def run(pin,mode):
    h.require(mode in ('check','suspend','promote'),'unknown_bootstrap_phase')
    h.require(mode=='check' or os.geteuid()==0,'root_operator_required')
    plan=load_plan(pin)
    result_path=BASE/('windows-installer-'+mode+'01.json')
    h.require(mode=='check' or not result_path.exists(),'existing_transition_preserved_no_replay')
    with session() as db:
        if mode!='check':state.lock(db)
        owner=service.policy(db)['owner_id'];h.authorized(db,owner)
        values=validate_workers(db,plan,mode)
        revisions={}
        for role,(current,registration,proof) in values.items():
            spec=plan['roles'][role]
            if mode=='check':revision=current['revision']
            elif mode=='suspend':revision=state.bump(db,'dispatcher_worker',current,enabled=False)['revision']
            else:revision=native.apply(db,registration,proof,spec['proof_sha256'],
                spec['config_sha256'],spec['expected_revision']+1)['revision']
            revisions[role]=revision
            if mode!='check':h.audit(db,{'id':spec['worker_id'],'revision':revision,'plan_json':json.dumps({
                'schema':'questlog.windows-installer.bootstrap.v1','plan_sha256':pin,'phase':mode,
                'product_changes':False,'tasks_created':False,'tasks_approved':False})},'owner_installer_bootstrap',owner)
    result={'status':'windows_installer_'+mode+'_verified','plan_sha256':pin,'worker_revisions':revisions,
        'product_changes':False,'tasks_created':False,'tasks_approved':False}
    if mode!='check':
        with result_path.open('x') as stream:stream.write(json.dumps(result,indent=2)+'\n')
    print(json.dumps(result))
