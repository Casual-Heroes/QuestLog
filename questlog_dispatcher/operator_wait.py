"""Inert, durable human waits. No sudo credentials or executable permits stored here.

Uses a separate signed envelope; installed v1/workflow schemas stay unchanged.
The legacy task remains blocked so old workers cannot mistake a wait for authority.
"""
import time
from . import service, state as s, wire as w
from questlog_handoff_reviews import store as h

VERSION = 'questlog.dispatcher.operator.v1'
FAMILY = 'dispatcher_operator_wait'

def get(db, task_id):
    return s.latest(db, FAMILY, task_id, required=False)

def identity(task):
    return {k: task[k] for k in ('artifact_sha256', 'instructions_digest', 'binding_digest', 'recipe_sha256', 'dispatch_id')}

def unchanged(db, task, worker, wait):
    h.require(worker['enabled'] and worker['binding_digest'] == task['binding_digest'], 'operator_worker_changed', 409)
    h.require(wait['pins'] == identity(task), 'operator_request_changed', 409)
    h.require(task['action'] in worker['allowed_actions'] and worker['recipes'].get(task['recipe_id']) == task['recipe_sha256'],
              'operator_recipe_changed', 409)

def resume(db, task_id, revision, wait_revision, owner):
    """New explicit human decision, not revival by a worker or static receipt."""
    s.lock(db); p=service.policy(db)
    h.require(owner == p['owner_id'], 'wrong_dispatcher_owner', 403)
    task=s.latest(db, 'dispatcher_task', w.identifier(task_id)); wait=get(db, task_id)
    h.require(type(revision) is int and type(wait_revision) is int and task['revision'] == revision
              and wait is not None and wait['revision'] == wait_revision and wait['state'] in ('waiting','released')
              and task['state'] in ('blocked','running','reconcile_required'), 'operator_wait_revision_conflict', 409)
    worker=service.registered(db, task['worker_id']); unchanged(db, task, worker, wait)
    # Expiry may pass while the owner sleeps. Revocation/replacement may NOT.
    h.require(task['authorized_until'] not in (None, 0), 'operator_task_revoked', 403)
    from .workflow import review_authority
    review_authority(db, task, int(time.time()), ignore_expiry=True)
    current=s.latest(db, 'dispatcher_procedure', task_id)
    h.require(current['execution_id'] == wait['execution_id'] and current['step_phase'] in (None, 'verified')
              and len(current['verified_steps']) == wait['index'], 'uncertain_step_requires_resolution', 409)
    now=int(time.time())
    wait=s.bump(db, FAMILY, wait, state='released', resumed_at=now, resumed_by=owner,
                paused_seconds=wait['paused_seconds'] + max(0, now-(wait['resumed_at'] if wait['state']=='released' else wait['waiting_at'])))
    task=s.bump(db, 'dispatcher_task', task, state='running', authorized_until=now+3600,
                approval_expires_at=now+3600, approval_revision=task['revision']+1, lease_expires_at=now+60,
                last_report='Operator approved the unchanged step. Waiting for its local terminal execution.')
    return {'task': task, 'operator_wait': wait, 'execution_authorized': False}

def worker_operation(db, worker, operation, payload):
    if operation == 'status':
        task=service.owned(db, worker, payload, ('task_id',))
        return {'task': task, 'operator_wait': get(db, task['id'])}
    common=('task_id','lease_id','fence','execution_id')
    task=service.owned(db, worker, payload, common+('index','step_sha256','instructions') if operation=='wait' else common)
    service.fenced(task, payload); w.identifier(payload['execution_id'])
    h.require(task['action'] in w.PRIVILEGED, 'operator_procedure_required', 403)
    current=s.latest(db, 'dispatcher_procedure', task['id'])
    h.require(current['execution_id']==payload['execution_id'], 'original_execution_required', 409)
    wait=get(db, task['id']); now=int(time.time())
    if operation == 'wait':
        service.live(db, task, worker, now)
        w.digest(payload['step_sha256']); w.text(payload['instructions'], 1200)
        h.require(type(payload['index']) is int and 0 <= payload['index'] < current['step_count']
                  and current['step_phase'] in (None,'verified') and len(current['verified_steps'])==payload['index'],
                  'operator_wait_requires_safe_boundary',409)
        h.require(wait is None or wait['state']=='completed', 'operator_wait_already_exists',409)
        wait=s.append(db,FAMILY,task['id'],{'id':task['id'],'revision':1 if wait is None else wait['revision']+1,
            'worker_id':worker['id'],'execution_id':payload['execution_id'],'index':payload['index'],
            'step_sha256':payload['step_sha256'],'instructions':payload['instructions'],'pins':identity(task),
            'state':'waiting','waiting_at':now,'resumed_at':None,'resumed_by':None,
            'paused_seconds':wait['paused_seconds'] if wait else 0})
        task=s.bump(db,'dispatcher_task',task,state='blocked',lease_expires_at=0,
                    last_report='Waiting for operator — no timeout. No elevated process is running.')
    elif operation == 'begin':
        h.require(wait is not None and wait['state']=='released', 'operator_wait_not_released',409)
        unchanged(db,task,worker,wait)
        h.require(task['state'] in ('running','reconcile_required') and task['authorized_until']>now
                  and current['step_phase'] in (None,'verified') and len(current['verified_steps'])==wait['index'],
                  'operator_fresh_approval_required',403)
        # Count only inert waiting time, never actual command execution.
        wait=s.bump(db,FAMILY,wait,state='executing',paused_seconds=wait['paused_seconds']+max(0,now-wait['resumed_at']))
        task=s.bump(db,'dispatcher_task',task,state='running',lease_expires_at=now+60)
        service.live(db,task,worker,now)
    elif operation == 'complete':
        h.require(wait is not None and wait['state']=='executing', 'operator_wait_not_executing',409)
        unchanged(db,task,worker,wait)
        h.require(current['step_index']==wait['index'] and current['step_phase'] in ('verified','failed'),
                  'operator_verified_exit_required',409)
        wait=s.bump(db,FAMILY,wait,state='completed')
    else: raise h.Rejected('unknown_operator_operation')
    return {'task':task,'operator_wait':wait}

def run(db,worker_id,operation,operation_id,payload):
    w.identifier(operation_id); s.lock(db); service.policy(db)
    worker=service.registered(db,worker_id); h.require(worker['enabled'],'worker_disabled',403)
    pin=h.digest({'operation':operation,'payload':payload}); key='operator:'+operation_id
    previous=s.operation(db,worker_id,key)
    if previous:
        h.require(previous['request_digest']==pin,'operation_id_conflict',409)
        return {**previous['response'],'replayed':True,'execution_authorized':False}
    value={'version':VERSION,'execution_authorized':False,**worker_operation(db,worker,operation,payload)}
    s.event(db,worker_id,'dispatcher_operation',{'request_digest':pin,'response':value},'dispatcher-op:'+worker_id+':'+key)
    return value
