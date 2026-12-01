"""Central FIFO, fencing and live authority. No tasks are imported from old ACKs."""
import json
import time
from uuid import uuid4
from questlog_handoff_reviews import store as h
from . import state as s,wire as w

ACTIVE=('claimed','dispatched_to_chat','running','reconcile_required','blocked')

def owner_active(db,owner):
    from app.questlog_web.models import WebUser
    from sqlalchemy import select
    value=db.execute(select(WebUser.id,WebUser.is_admin,WebUser.is_banned,WebUser.is_disabled).where(WebUser.id==owner)).mappings().first()
    return bool(value and value['is_admin'] and not value['is_banned'] and not value['is_disabled'])

def policy(db):
    value=s.policy(db)
    h.require(value['enabled'],'dispatcher_disabled',503)
    h.authorized(db,value['owner_id'])
    h.require(owner_active(db,value['owner_id']),'dispatcher_owner_unavailable',403)
    return value

def registered(db,worker_id):return s.latest(db,'dispatcher_worker',worker_id)

def register(db,value,expected_revision):
    w.registration(value);s.lock(db)
    previous=s.latest(db,'dispatcher_worker',value['worker_id'],required=False)
    h.require(type(expected_revision) is int and expected_revision==(previous['revision'] if previous else 0),'registration_revision_conflict',409)
    for other in s.all_latest(db,'dispatcher_worker'):
        if other['id']!=value['worker_id'] and other['enabled']:
            h.require(other['chat_id']!=value['chat_id'],'chat_already_registered',409)
            from pathlib import PureWindowsPath,PurePosixPath
            def normalized(path):return str(PureWindowsPath(path) if len(path)>1 and path[1]==':' else PurePosixPath(path)).rstrip('/\\').casefold()
            same_path=other['device_id']==value['device_id'] and normalized(other['worktree'])==normalized(value['worktree'])
            h.require(not same_path or other['lock_id']==value['lock_id'],'shared_worktree_requires_same_lock',409)
    stable={key:item for key,item in value.items() if key not in ('enabled','verification_sha256')}
    record={**value,'id':value['worker_id'],'revision':expected_revision+1,'binding_digest':h.digest(stable),
        'last_seen_at':previous.get('last_seen_at',0) if previous else 0}
    return s.append(db,'dispatcher_worker',record['id'],record)

def create(db,value,owner,parent=None,require_approval=False):
    w.task(value);s.lock(db);p=policy(db);h.require(owner==p['owner_id'],'wrong_dispatcher_owner',403)
    worker=registered(db,value['worker_id']);h.require(worker['enabled'],'worker_disabled',409)
    h.require(value['action'] in worker['allowed_actions'],'worker_action_not_registered',403)
    if value['action'] in w.PRIVILEGED:
        h.require(worker['recipes'].get(value['recipe_id'])==value['recipe_sha256'],'recipe_not_registered',409)
    tasks=s.all_latest(db,'dispatcher_task');h.require(len(tasks)<1000,'dispatcher_capacity_review_required',503)
    for identity in value['dependencies']:
        dependency=s.latest(db,'dispatcher_task',identity)
        h.require(dependency['owner_id']==owner,'foreign_dependency',403)
    identity=str(uuid4());now=int(time.time());privileged=value['action'] in w.PRIVILEGED
    record={**value,'id':identity,'owner_id':owner,'revision':1,'created_at':now,'queue_order':len(tasks)+1,
        'binding_digest':worker['binding_digest'],'device_id':worker['device_id'],'team':worker['team'],
        'repository':worker['repository'],'worktree':worker['worktree'],'lock_id':worker['lock_id'],'chat_id':worker['chat_id'],
        'state':'pending_approval' if require_approval or privileged or not p['auto_development'] else 'queued',
        'instructions_digest':h.digest(value),'approval_revision':None,'approval_expires_at':None,
        'authorized_until':now+7*86400 if not require_approval and not privileged and p['auto_development'] else None,
        'lease_id':None,'lease_expires_at':0,'fence':0,'dispatch_id':None,'turn_id':None,'started_at':None,
        'last_report':'','evidence':None,'parent_task_id':parent,'follow_on_id':None}
    return s.append(db,'dispatcher_task',identity,record)

def approve(db,task_id,expected_revision,owner):
    s.lock(db);p=policy(db);h.require(owner==p['owner_id'],'wrong_dispatcher_owner',403)
    task=s.latest(db,'dispatcher_task',w.identifier(task_id))
    h.require(type(expected_revision) is int and task['revision']==expected_revision and task['state']=='pending_approval','task_revision_or_state_conflict',409)
    worker=registered(db,task['worker_id']);h.require(worker['binding_digest']==task['binding_digest'],'worker_binding_changed',409)
    now=int(time.time())
    return s.bump(db,'dispatcher_task',task,state='queued',approval_revision=expected_revision+1,
        approval_expires_at=now+3600,authorized_until=now+3600)

def cancel(db,task_id,expected_revision,owner):
    s.lock(db);p=s.policy(db);h.authorized(db,owner)
    h.require(owner==p['owner_id'] and owner_active(db,owner),'wrong_dispatcher_owner',403)
    task=s.latest(db,'dispatcher_task',w.identifier(task_id))
    h.require(type(expected_revision) is int and task['revision']==expected_revision and task['state'] not in w.TERMINAL,'task_revision_or_state_conflict',409)
    # An uncertain/in-flight turn keeps its resource lock until reconciled.
    next_state='reconcile_required' if task['state'] in ACTIVE and task['dispatch_id'] else 'cancelled'
    return s.bump(db,'dispatcher_task',task,state=next_state,authorized_until=0,last_report='Owner cancelled/revoked this task.')

def acknowledge_failure(db, task_id, expected_revision, owner):
    """Record an owner review without changing the failed task or its evidence."""
    s.lock(db)
    h.authorized(db, owner)
    h.require(owner == s.policy(db)['owner_id'] and owner_active(db, owner), 'wrong_dispatcher_owner', 403)
    task = s.latest(db, 'dispatcher_task', w.identifier(task_id))
    h.require(type(expected_revision) is int and task['revision'] == expected_revision
        and task['state'] == 'failed', 'task_revision_or_state_conflict', 409)
    recorded = s.latest(db, 'dispatcher_failure_ack', task['id'], required=False)
    if not recorded or recorded['revision'] != task['revision']:
        h.audit(db, {
            'id': task['id'], 'revision': task['revision'],
            'plan_json': json.dumps({'revision': task['revision']}),
        }, 'dispatcher_failure_ack', owner)
    return {**task, 'failure_acknowledged': True}


def live(db,task,worker,now=None):
    now=int(time.time()) if now is None else now
    policy(db)
    h.require(worker['enabled'] and worker['binding_digest']==task['binding_digest'],'worker_disabled_or_binding_changed',403)
    h.require(task['worker_id']==worker['id'] and task['chat_id']==worker['chat_id'],'wrong_task_worker',403)
    h.require(task['action'] in worker['allowed_actions'],'worker_action_not_registered',403)
    h.require(task['authorized_until'] is not None and task['authorized_until']>now,'task_authorization_expired_or_revoked',403)
    from .workflow import review_authority
    review_authority(db,task,now)
    h.require(task['state'] not in w.TERMINAL+('pending_approval','blocked'),'task_not_authorized_to_execute',409)
    from .operator_wait import get as operator_wait
    wait=operator_wait(db,task['id'])
    paused=wait['paused_seconds'] if wait else 0
    h.require(not task['started_at'] or now<task['started_at']+task['timeout_seconds']+paused,'task_execution_deadline_passed',403)
    if task['action'] in w.PRIVILEGED:
        h.require(task['approval_revision'] is not None and task['approval_expires_at']>now,'installation_approval_required',403)
        h.require(worker['recipes'].get(task['recipe_id'])==task['recipe_sha256'],'recipe_pin_changed',403)
    if task['action']!='review':h.require(worker['verification_sha256'] is not None,'worker_chat_not_verified',409)
    return True

def owned(db,worker,payload,fields):
    w.closed(payload,fields);task=s.latest(db,'dispatcher_task',w.identifier(payload['task_id']))
    h.require(task['worker_id']==worker['id'],'wrong_task_worker',403)
    return task

def fenced(task,payload):
    h.require(task['lease_id']==payload['lease_id'] and type(payload['fence']) is int and task['fence']==payload['fence'],
        'stale_or_foreign_claim',409)

def recover(db,now):
    for task in s.all_latest(db,'dispatcher_task'):
        if task['state'] in ACTIVE and task['state']!='blocked' and task['lease_expires_at']<=now:
            if task['dispatch_id']:
                if task['state']!='reconcile_required':s.bump(db,'dispatcher_task',task,state='reconcile_required',last_report='Lease expired after dispatch reservation; reconcile original turn, never blindly rerun.')
            else:s.bump(db,'dispatcher_task',task,state='queued',lease_id=None,lease_expires_at=0)

def worker_operation(db,worker,operation,payload):
    now=int(time.time());policy(db)
    if operation=='poll':
        w.closed(payload,())
        worker=s.bump(db,'dispatcher_worker',worker,last_seen_at=now)
        tasks=[t for t in s.all_latest(db,'dispatcher_task') if t['worker_id']==worker['id']]
        tasks=sorted((t for t in tasks if t['state'] not in w.TERMINAL),key=lambda t:t['queue_order'])[:50]
        keys=('id','revision','queue_order','action','state','artifact_sha256','chat_id','dispatch_id','turn_id')
        return {'worker':s.public_worker(worker),'tasks':[{key:t[key] for key in keys} for t in tasks],'execution_authorized':False}
    if operation=='status':
        task=owned(db,worker,payload,('task_id',));return {'task':task,'execution_authorized':False}
    if operation=='claim':
        w.closed(payload,());recover(db,now)
        tasks=s.all_latest(db,'dispatcher_task')
        h.require(not any(t['lock_id']==worker['lock_id'] and t['state'] in ACTIVE and
            (t['state']!='blocked' or t['dispatch_id']) for t in tasks),'worktree_busy',409)
        candidates=sorted((t for t in tasks if t['worker_id']==worker['id'] and t['state']=='queued'),key=lambda t:t['queue_order'])
        for task in candidates:
            if any(s.latest(db,'dispatcher_task',dep)['state']!='completed' for dep in task['dependencies']):continue
            if task['action']!='review' and worker['verification_sha256'] is None:continue
            if task['authorized_until'] is None or task['authorized_until']<=now:
                s.bump(db,'dispatcher_task',task,state='cancelled',last_report='Authorization expired before claim.');continue
            live(db,task,worker,now)
            task=s.bump(db,'dispatcher_task',task,state='claimed',lease_id=str(uuid4()),lease_expires_at=now+60,fence=task['fence']+1)
            return {'task':task,'execution_authorized':False,'next_operation':'reserve_dispatch'}
        return {'task':None,'execution_authorized':False}
    common=('task_id','lease_id','fence')
    if operation in ('validate','reserve_dispatch'):
        task=owned(db,worker,payload,common+('artifact_sha256','instructions_digest','binding_digest'));fenced(task,payload);live(db,task,worker,now)
        h.require(all(payload[key]==task[key] for key in ('artifact_sha256','instructions_digest','binding_digest')),'task_or_artifact_pin_mismatch',409)
        h.require(task['lease_expires_at']>now,'lease_expired_reconciliation_required',409)
        h.require(task['state'] in ('claimed','dispatched_to_chat','running'),'invalid_execution_state',409)
        if operation=='reserve_dispatch':
            h.require(task['state']=='claimed' or task['dispatch_id'] is not None,'invalid_dispatch_state',409)
            if task['dispatch_id'] is None:task=s.bump(db,'dispatcher_task',task,state='dispatched_to_chat',dispatch_id=str(uuid4()))
        return {'task':task,'execution_authorized':operation=='validate','valid_until':min(task['authorized_until'],task['lease_expires_at'],now+15),
            'instruction':'Validation is short-lived; revalidate before each privileged step. Never substitute a different chat/worktree.'}
    if operation=='heartbeat':
        task=owned(db,worker,payload,common);fenced(task,payload);live(db,task,worker,now)
        h.require(task['lease_expires_at']>now and task['state'] in ACTIVE,'lease_expired_reconciliation_required',409)
        task=s.bump(db,'dispatcher_task',task,lease_expires_at=now+60)
        return {'task':task,'execution_authorized':False}
    if operation=='started':
        task=owned(db,worker,payload,common+('dispatch_id','chat_id','turn_id'));fenced(task,payload);live(db,task,worker,now)
        h.require(s.latest(db,'dispatcher_procedure',task['id'],required=False) is None,'native_procedure_requires_workflow_receipt',409)
        h.require(task['state']=='dispatched_to_chat' and task['lease_expires_at']>now,'invalid_start_state',409)
        h.require(payload['dispatch_id']==task['dispatch_id'] and payload['chat_id']==task['chat_id'],'dispatch_identity_mismatch',409)
        w.text(payload['turn_id'],200)
        task=s.bump(db,'dispatcher_task',task,state='running',turn_id=payload['turn_id'],started_at=now,lease_expires_at=now+60)
        return {'task':task,'execution_authorized':False}
    if operation=='report':
        task=owned(db,worker,payload,common+('status','summary','evidence'));fenced(task,payload)
        h.require(s.latest(db,'dispatcher_procedure',task['id'],required=False) is None,'native_procedure_requires_workflow_receipt',409)
        h.require(payload['status'] in ('blocked','failed','completed'),'invalid_task_report')
        w.text(payload['summary'])
        h.require(task['state'] in ACTIVE,'task_report_state_conflict',409)
        if payload['status']=='completed':
            w.evidence(payload['evidence'],task['checks'])
            try:live(db,task,worker,now)
            except h.Rejected as error:
                task=s.bump(db,'dispatcher_task',task,state='blocked',last_report='Completion retained for owner review: '+error.code,evidence=payload['evidence'])
                return {'task':task,'execution_authorized':False,'completion_accepted':False}
            if task['state']!='running' or task['turn_id'] is None or task['lease_expires_at']<=now:
                task=s.bump(db,'dispatcher_task',task,state='reconcile_required',
                    last_report='Completion evidence retained; reconcile the original chat/turn before accepting completion.',evidence=payload['evidence'])
                return {'task':task,'execution_authorized':False,'completion_accepted':False}
        else:h.require(payload['evidence'] is None,'unexpected_report_evidence')
        task=s.bump(db,'dispatcher_task',task,state=payload['status'],last_report=payload['summary'],evidence=payload['evidence'],lease_expires_at=0)
        return {'task':task,'execution_authorized':False,'completion_accepted':payload['status']=='completed'}
    if operation=='reconcile':
        task=owned(db,worker,payload,common+('dispatch_id','chat_id','turn_id','resolution','evidence'));fenced(task,payload)
        h.require(s.latest(db,'dispatcher_procedure',task['id'],required=False) is None,'native_procedure_requires_workflow_receipt',409)
        h.require(task['state'] in ACTIVE and task['dispatch_id']==payload['dispatch_id'] and task['chat_id']==payload['chat_id'],'reconciliation_identity_mismatch',409)
        h.require(payload['resolution'] in ('running','completed','failed','cancelled','unknown'),'invalid_reconciliation')
        if task['turn_id']:h.require(payload['turn_id']==task['turn_id'],'original_turn_required',409)
        if payload['resolution']=='unknown':
            task=s.bump(db,'dispatcher_task',task,state='reconcile_required',last_report='Original turn outcome remains unknown; resource lock retained.')
        elif payload['resolution'] in ('failed','cancelled'):
            h.require(payload['evidence'] is not None,'reconciliation_evidence_required',409)
            w.evidence(payload['evidence'],['original_turn_terminal'])
            task=s.bump(db,'dispatcher_task',task,state=payload['resolution'],evidence=payload['evidence'],lease_expires_at=0)
        else:
            live(db,task,worker,now);w.text(payload['turn_id'],200)
            if payload['resolution']=='completed':w.evidence(payload['evidence'],task['checks'])
            task=s.bump(db,'dispatcher_task',task,state=payload['resolution'],turn_id=payload['turn_id'],lease_expires_at=now+60,
                evidence=payload['evidence'] if payload['resolution']=='completed' else None)
        return {'task':task,'execution_authorized':False,'completion_accepted':payload['resolution']=='completed'}
    if operation=='follow_on':
        task=owned(db,worker,payload,('task_id','candidate'))
        h.require(task['state']=='completed','completed_parent_required',409)
        from .workflow import CONTINUATION
        h.require(s.latest(db,CONTINUATION,task['id'],required=False) is None,
            'exact_continuation_already_bound',409)
        w.task(payload['candidate']);h.require(payload['candidate']['action'] in w.PRIVILEGED,'follow_on_requires_distinct_deployment_request')
        h.require(task['id'] in payload['candidate']['dependencies'],'follow_on_must_depend_on_parent')
        h.require(task['follow_on_id'] is None,'follow_on_already_created',409)
        child=create(db,payload['candidate'],task['owner_id'],parent=task['id'])
        task=s.bump(db,'dispatcher_task',task,follow_on_id=child['id'])
        return {'task_id':task['id'],'follow_on':child,'execution_authorized':False}
    raise h.Rejected('unknown_dispatcher_operation')

def run(db,worker_id,operation,operation_id,payload):
    w.identifier(operation_id);s.lock(db);policy(db)
    worker=registered(db,worker_id);h.require(worker['enabled'],'worker_disabled',403)
    request_digest=h.digest({'operation':operation,'payload':payload})
    previous=s.operation(db,worker_id,operation_id)
    if previous:
        h.require(previous['request_digest']==request_digest,'operation_id_conflict',409)
        # Replays are reconciliation receipts, never renewed execution authority.
        return {**previous['response'],'execution_authorized':False,'replayed':True,'requires_live_revalidation':True}
    response=worker_operation(db,worker,operation,payload)
    s.event(db,worker_id,'dispatcher_operation',{'request_digest':request_digest,'response':response},
        'dispatcher-op:'+worker_id+':'+operation_id)
    return response
