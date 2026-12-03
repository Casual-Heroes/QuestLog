"""Read-only execution readiness. Historical owner decisions are never replayed."""
import time
from . import store as h,context

EXECUTABLE={'implement','test','package','install','update','activate','restart','rollback'}
PRE_INSTALL_ACTIONS={'review_only','implement','test','package'}

def verified_completions(db):
    """Historical results for an unchanged approved plan; never renewed authority."""
    from sqlalchemy import select
    from questlog_dispatcher import state as s,workflow,receipts
    if s.latest(db,'dispatcher_policy',s.SEED,required=False) is None:return {}
    tasks={t['id']:t for t in s.all_latest(db,'dispatcher_task') if t['state']=='completed'}
    links=[m for m in s.all_latest(db,workflow.FAMILY) if m.get('review_id') and m['id'] in tasks]
    if not links:return {}
    reviews={r['id']:r for r in db.execute(select(h.reviews).where(
        h.reviews.c.id.in_([m['review_id'] for m in links]),h.reviews.c.status=='approved')).mappings()}
    result={}
    for meta in links:
        row=reviews.get(meta['review_id']);task=tasks[meta['id']]
        if row is None or not workflow.review_binding_matches(db,meta,row):continue
        if task['artifact_sha256']!=row['sha256']:continue
        try:workflow.validate_candidate(task,meta)
        except h.Rejected:continue
        evidence=task.get('evidence') or {}
        for artifact in evidence.get('artifacts',[]):
            if not isinstance(artifact,dict) or not isinstance(artifact.get('name'),str):continue
            stored=db.execute(select(h.events).where(h.events.c.id==receipts.record_id(task['worker_id'],artifact['name']),
                h.events.c.action==receipts.FAMILY,h.events.c.review_id==task['id'])).mappings().first()
            if stored is None:continue
            try:
                value=h.decode(stored['plan_json'])
                if (value['worker_id']!=task['worker_id'] or value['name']!=artifact['name']
                    or value['sha256']!=artifact.get('sha256') or stored['plan_digest']!=value['sha256']
                    or value['receipt']['schema']!='questlog.executor.result.v1'
                    or evidence.get('checks')!=value['receipt']['checks']):continue
                receipts.validate_receipt(task,value['name'],value['sha256'],value['receipt'])
            except (h.Rejected,ValueError,KeyError,TypeError):continue
            result[row['id']]={'task_id':task['id'],'worker_id':task['worker_id'],
                'receipt_name':value['name'],'receipt_sha256':value['sha256']}
            if value['receipt'].get('findings'):result[row['id']]['findings']=value['receipt']['findings']
            break
    return result

def attach(db,rows,completions=None):
    if not rows:return rows
    if completions is None:completions=verified_completions(db)
    from questlog_dispatcher import state as s,workflow,service,receipts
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
        continuation = None
        if row['id'] in completions:
            completed=completions[row['id']]
            row['execution']={'schema':'questlog.handoff-execution-readiness.v1','state':'completed',
                'label':'Completed — authenticated result verified.',
                'requires_execution':executable,'approval_available':False,'task_id':completed['task_id'],
                'worker_id':completed['worker_id'],'blockers':[],'historical_task_ids':[m['id'] for m in links],
                'automatic_execution':False,'approval_is_completion':False,'verified_receipt':completed}
            continuation = s.latest(db, workflow.CONTINUATION, completed['task_id'], required=False)
            if continuation:
                row['execution']['continuation'] = continuation
            continue
        # A stale task for an older plan is evidence, not authority for this one.
        # Expiry ends execution authority, not the historical task link. This
        # normalization is only for read-only display; validators keep expiry.
        binding_row={**row,'status':'approved'} if row['status']=='expired' else row
        exact=[m for m in links if workflow.review_binding_matches(db,m,binding_row)]
        link=max(exact,key=lambda m:m['revision']) if exact else None
        task=tasks.get(link['id']) if link else None
        problems=[]
        if not task:problems.append('sender_task_missing')
        else:
            if row['status']=='expired':problems.append('approval_expired')
            if task['state']=='completed':problems.append('verified_completion_receipt_missing')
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
            if worker and receipts.REVIEW_DOCUMENT in task['checks'] and not receipts.document_worker_ready(db,worker,task['checks']):
                problems.append('review_document_worker_not_ready')
            if task['action'] in ('install','activate','restart','rollback') and worker and worker['recipes'].get(task['recipe_id'])!=task['recipe_sha256']:
                problems.append('registered_installation_procedure_missing')
            if task['state']=='pending_approval' and link['state']!='awaiting_decision':problems.append('request_replaced')
        if row['status']=='acknowledged':
            state='acknowledged_information';label='Acknowledged — no installation was requested.'
        elif row['status'] in ('approved','expired') and executable and not task:
            state='approved_not_queued';label='Your approval is saved, but no execution task was linked. Automatic execution and completion are not recorded.'
        elif task:
            state=task['state'];label='Linked work: '+task['state'].replace('_',' ')+'.'
            if task['state']=='completed':
                state='completion_unverified';label='Completion needs review: a matching authenticated result receipt is missing or invalid.'
            elif problems:label+=' Worker setup is incomplete; this is not running.'
        elif executable:
            state='waiting_for_sender_setup';label='Waiting for the sender to supply a runnable task, required checks and any exact installation procedure. You do not need to enter these.'
        else:
            state='review_or_information_only';label='Review / decision delivery only. This does not install software.'
        row['execution']={'schema':'questlog.handoff-execution-readiness.v1','state':state,'label':label,
            'requires_execution':executable,'approval_available':bool(task and not problems and task['state']=='pending_approval') or (not executable and not task),
            'start_work_available':bool(task and not problems and action in PRE_INSTALL_ACTIONS
                and task['state']=='pending_approval' and row['status']=='ready'),
            'task_id':task['id'] if task else None,'worker_id':task['worker_id'] if task else None,
            'blockers':problems if executable or task else [],'historical_task_ids':[m['id'] for m in links],
            'automatic_execution':bool(task and not problems),'approval_is_completion':False}
        if task:
            continuation = s.latest(db, workflow.CONTINUATION, task['id'], required=False)
            if continuation:
                row['execution']['continuation'] = {**continuation,
                    'worktree': workers.get(continuation['candidate']['worker_id'], {}).get('worktree')}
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
    fields = {'action','expected_revision','sha256','context_digest'}
    h.require(isinstance(data,dict) and (set(data)==fields or
        data.get('action')=='start_work' and set(data)==fields|{'continuation_digest'}),'invalid_sender_decision')
    h.require(data['action'] in ('approve_sender','start_work'),'invalid_sender_decision')
    row=db.execute(select(h.reviews).where(h.reviews.c.id==identity).with_for_update()).mappings().first()
    h.require(row is not None,'not_found',404)
    h.require(type(data['expected_revision']) is int and row['revision']==data['expected_revision']
        and row['sha256']==data['sha256'],'review_changed_reload_required',409)
    current=context.latest(db,[identity]).get(identity)
    h.require(current is not None and current.get('approval_ready') is True and current.get('kind')=='action_request'
        and current.get('context_digest')==data['context_digest'],'sender_plan_changed_reload_required',409)
    description=current['description']
    h.require(row['status'] in ('pending_review','ready'),'review_not_pending',409)
    if data['action']=='start_work':
        readiness=require_approvable(db,dict(row))
        h.require(readiness.get('start_work_available') is True,'pre_install_work_binding_required',409)
    if row['status']=='ready':prepared=h.public(row)
    else:
        prepared=h.decision(db,owner,identity,{'action':'prepare','expected_revision':row['revision'],'sha256':row['sha256'],
            'plan':{'summary':description['summary'],'action':description['requested_action'],'target':description['target'],
                'command':description['proposed_command']}})
    result=h.decision(db,owner,identity,{'action':'approve','expected_revision':prepared['revision'],
        'sha256':prepared['sha256'],'plan_digest':prepared['plan_digest']})
    require_approvable(db,result)
    return result


def owner_action(row: dict) -> str | None:
    """Return the exact owner action available from a reviewed sender packet."""
    packet = row.get('context') or {}
    readiness = row.get('execution') or {}
    if (row['status'] not in ('pending_review', 'ready')
            or packet.get('kind') != 'action_request'
            or packet.get('approval_ready') is not True
            or readiness.get('approval_available') is not True):
        return None
    if readiness.get('continuation'):
        return 'start_work' if readiness.get('start_work_available') is True else None
    return 'approve_sender'


def pending_owner_reviews(db, *, owner: int | None = None, since: int | None = None) -> list[dict]:
    """Start from the dispatcher queue so reports cannot bury actionable reviews."""
    from sqlalchemy import select
    from questlog_dispatcher import state, workflow
    from . import supporting

    policy = state.latest(db, 'dispatcher_policy', state.SEED, required=False)
    if not policy or not policy['enabled']:
        return []
    owner = policy['owner_id'] if owner is None else owner
    task_ids = {row['id'] for row in state.all_latest(db, 'dispatcher_task')
                if row['state'] == 'pending_approval' and row['owner_id'] == owner}
    if not task_ids:
        return []
    identities = {row['review_id'] for row in state.all_latest(db, workflow.FAMILY)
                  if row['id'] in task_ids and row.get('review_id')}
    table = h.reviews
    query = select(table).where(table.c.id.in_(identities), supporting.visible(),
                                table.c.status.in_(('pending_review', 'ready')))
    if since is not None:
        query = query.where(table.c.created_at >= since)
    rows = db.execute(query.order_by(table.c.created_at.desc(), table.c.id)).mappings().all()
    resolved = attach(db, context.attach(db, [h.public(row) for row in rows]), completions={})
    return [row for row in resolved if owner_action(row)]
