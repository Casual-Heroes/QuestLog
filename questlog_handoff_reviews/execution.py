"""Read-only execution readiness. Historical owner decisions are never replayed."""
import time
from . import store as h,context

EXECUTABLE={'implement','test','package','install','update','activate','restart','rollback'}

def attach(db,rows):
    if not rows:return rows
    from questlog_dispatcher import state as s,workflow,service
    policy=s.latest(db,'dispatcher_policy',s.SEED,required=False)
    metadata=s.all_latest(db,workflow.FAMILY) if policy else []
    tasks={t['id']:t for t in s.all_latest(db,'dispatcher_task')} if policy else {}
    workers={w['id']:w for w in s.all_latest(db,'dispatcher_worker')} if policy else {}
    for row in rows:
        description=(row.get('context') or {}).get('description') or {}
        action=(row.get('plan') or {}).get('action') or description.get('requested_action')
        executable=action in EXECUTABLE or (action=='review_only' and
            (row.get('context') or {}).get('kind')=='action_request')
        links=[m for m in metadata if m.get('review_id')==row['id']]
        # A stale task for an older plan is evidence, not authority for this one.
        exact=[m for m in links if workflow.review_binding_matches(db,m,row)]
        link=max(exact,key=lambda m:m['revision']) if exact else None
        task=tasks.get(link['id']) if link else None
        problems=[]
        if not task:problems.append('sender_task_missing')
        else:
            worker=workers.get(task['worker_id'])
            expected={'review_only':'review','update':'install'}.get(action,action)
            if task['action']!=expected or task['artifact_sha256']!=row['sha256']:
                problems.append('task_does_not_match_review')
            try:workflow.validate_candidate(task,link)
            except h.Rejected:problems.append('review_task_binding_changed')
            if not policy['enabled']:problems.append('dispatcher_disabled')
            if not worker or not worker['enabled']:problems.append('worker_disabled_or_missing')
            elif worker['binding_digest']!=task['binding_digest']:problems.append('worker_binding_changed')
            elif task['action'] not in worker['allowed_actions']:problems.append('worker_action_not_registered')
            elif task['action']!='review' and not worker.get('verification_sha256'):problems.append('native_worker_setup_required')
            if task['action'] in ('install','activate','restart','rollback') and worker and worker['recipes'].get(task['recipe_id'])!=task['recipe_sha256']:
                problems.append('registered_installation_procedure_missing')
            if task['state']=='pending_approval' and link['state']!='awaiting_decision':problems.append('request_replaced')
        if row['status']=='acknowledged':
            state='acknowledged_information';label='Acknowledged — no installation was requested.'
        elif row['status'] in ('approved','expired') and executable and not task:
            state='approved_not_queued';label='Your approval is saved, but no execution task was linked. Automatic execution and completion are not recorded.'
        elif task:
            state=task['state'];label='Linked work: '+task['state'].replace('_',' ')+'.'
            if problems:label+=' Worker setup is incomplete; this is not running.'
        elif executable:
            state='waiting_for_sender_setup';label='Waiting for the sender to supply a runnable task, required checks and any exact installation procedure. You do not need to enter these.'
        else:
            state='review_or_information_only';label='Review / decision delivery only. This does not install software.'
        row['execution']={'schema':'questlog.handoff-execution-readiness.v1','state':state,'label':label,
            'requires_execution':executable,'approval_available':bool(task and not problems and task['state']=='pending_approval') or (not executable and not task),
            'task_id':task['id'] if task else None,'worker_id':task['worker_id'] if task else None,
            'blockers':problems if executable or task else [],'historical_task_ids':[m['id'] for m in links],
            'automatic_execution':bool(task and not problems),'approval_is_completion':False}
    return rows

def require_approvable(db,row):
    value=context.attach(db,[h.public(row) if 'plan_json' in row else dict(row)])[0]
    attach(db,[value]);readiness=value['execution']
    h.require(readiness['approval_available'],
        'execution_setup_required_no_runnable_task',409)
    return readiness

def approve_sender(db,identity,data,owner):
    """Prepare from the displayed sender context and decide atomically, no form."""
    from sqlalchemy import select
    h.require(isinstance(data,dict) and set(data)=={'action','expected_revision','sha256','context_digest'},'invalid_sender_decision')
    h.require(data['action']=='approve_sender','invalid_sender_decision')
    row=db.execute(select(h.reviews).where(h.reviews.c.id==identity).with_for_update()).mappings().first()
    h.require(row is not None,'not_found',404)
    h.require(type(data['expected_revision']) is int and row['revision']==data['expected_revision']
        and row['sha256']==data['sha256'],'review_changed_reload_required',409)
    current=context.latest(db,[identity]).get(identity)
    h.require(current is not None and current.get('approval_ready') is True and current.get('kind')=='action_request'
        and current.get('context_digest')==data['context_digest'],'sender_plan_changed_reload_required',409)
    description=current['description']
    h.require(row['status'] in ('pending_review','ready'),'review_not_pending',409)
    if row['status']=='ready':prepared=h.public(row)
    else:
        prepared=h.decision(db,owner,identity,{'action':'prepare','expected_revision':row['revision'],'sha256':row['sha256'],
            'plan':{'summary':description['summary'],'action':description['requested_action'],'target':description['target'],
                'command':description['proposed_command']}})
    result=h.decision(db,owner,identity,{'action':'approve','expected_revision':prepared['revision'],
        'sha256':prepared['sha256'],'plan_digest':prepared['plan_digest']})
    require_approvable(db,result)
    return result
