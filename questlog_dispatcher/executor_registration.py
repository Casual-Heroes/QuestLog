"""Explicit root/operator promotion of an exact native registration and proof."""
import hashlib
from pathlib import Path
from questlog_handoff_reviews import store as h
from . import state as s,service,wire as w

def read(path,pin):
    w.digest(pin);path=Path(path)
    h.require(path.is_absolute() and path.is_file() and path.stat().st_size<65536
        and not any(p.is_symlink() for p in (path,*path.parents)),'bounded_regular_native_evidence_required')
    raw=path.read_bytes();h.require(hashlib.sha256(raw).hexdigest()==pin,'native_evidence_hash_changed',409)
    return h.decode(raw)

def apply(db,registration,proof,proof_pin,config_pin,revision):
    w.registration(registration);w.digest(proof_pin);w.digest(config_pin);s.lock(db)
    current=s.latest(db,'dispatcher_worker',registration['worker_id'],required=False)
    h.require(service.owner_active(db,service.policy(db)['owner_id']),'dispatcher_owner_unavailable',403)
    if current:
        h.require(all(current[key]==registration[key] for key in
            ('worker_id','device_id','repository','worktree','chat_id','lock_id','public_key','team')),
            'native_upgrade_cannot_reassign_existing_identity',409)
    h.require(not any(task['worker_id']==registration['worker_id'] and task['state'] in service.ACTIVE
        for task in s.all_latest(db,'dispatcher_task')),'reconcile_existing_task_before_native_upgrade',409)
    checks=proof.get('checks',{})
    windows_path=len(registration['worktree'])>1 and registration['worktree'][1]==':'
    h.require(not windows_path or (proof.get('platform')=='nt' and proof.get('command_cancellation_verified') is True),
        'windows_command_cancellation_proof_required',409)
    stable={k:v for k,v in registration.items() if k not in ('enabled','verification_sha256')}
    h.require(proof.get('schema')=='questlog.executor.native-sandbox-proof.v1'
        and proof.get('status')=='passed' and proof.get('configuration_sha256')==config_pin
        and proof.get('registration_binding_digest')==h.digest(stable)
        and proof.get('model_turn_started') is False and registration['worktree'] in proof.get('source_roots',[])
        and all(checks.get(key) is True for key in
            ('source_write_allowed','private_read_denied','private_write_denied','network_denied')),
        'matching_actual_native_proof_required',409)
    promoted={**registration,'verification_sha256':proof_pin}
    review_checks=proof.get('review_document_checks')
    if review_checks is not None:
        from .receipts import REVIEW_DOCUMENT,REVIEW_WORKTREE
        h.require('review' in registration['allowed_actions'] and isinstance(review_checks,list)
                  and 1<=len(review_checks)<=12 and REVIEW_DOCUMENT in review_checks
                  and all(isinstance(check,str) and 1<=len(check)<=200 for check in review_checks)
                  and len(set(review_checks))==len(review_checks),'invalid_native_review_document_checks')
        h.require(REVIEW_WORKTREE not in review_checks or proof.get('review_worktree_write_denied') is True,
                  'native_read_only_worktree_proof_required',409)
        required=proof.get('review_document_required_checks')
        h.require(isinstance(required,list) and all(isinstance(check,str) for check in required)
                  and {REVIEW_DOCUMENT,'no_tools'}<=set(required)<=set(review_checks)
                  and REVIEW_WORKTREE not in required,'invalid_native_required_review_checks')
        previous=s.latest(db,'dispatcher_review_capability',registration['worker_id'],required=False)
        if not previous or previous['proof_sha256']!=proof_pin:
            s.append(db,'dispatcher_review_capability',registration['worker_id'],{
                'id':registration['worker_id'],'revision':previous['revision']+1 if previous else 1,
                'proof_sha256':proof_pin,'checks':review_checks,'required_checks':required})
    if current and all(current.get(k)==v for k,v in promoted.items()):
        return {'status':'native_registration_already_applied','revision':current['revision'],'replayed':True,
            'services_restarted':False,'tasks_created':False}
    result=service.register(db,promoted,revision)
    return {'status':'native_registration_applied_no_task_execution','worker_id':result['id'],
        'revision':result['revision'],'binding_digest':result['binding_digest'],'services_restarted':False,'tasks_created':False}
