"""Own-task bounded receipts over the existing signed channel; never authority.

No SSH login, file path, commands or arbitrary file upload is accepted. Optional
model findings are bounded plain text for the exact own-task result, never code.
Audit storage is immutable and indexed by the actual task. Legacy transports
and report schemas are unchanged.
"""
import hashlib,json,time
from uuid import uuid5,NAMESPACE_URL
from sqlalchemy import select
from . import wire as w,state as s,service
from questlog_handoff_reviews import store as h

VERSION='questlog.dispatcher.receipts.v1'
FAMILY='dispatcher_native_receipt'
REVIEW_DOCUMENT='review_document'
REVIEW_WORKTREE='review_worktree'
DOCUMENT_LIMIT=20000

def review_document(db, row):
    from questlog_handoff_reviews import context
    current=context.latest(db,[row['id']]).get(row['id'],{})
    text=current.get('document_text')
    h.require(current.get('document_state')=='available' and isinstance(text,str)
              and 0<len(text.encode())<=DOCUMENT_LIMIT and context.no_secrets(text)
              and hashlib.sha256(text.encode()).hexdigest()==row['sha256'],
              'verified_review_document_unavailable',409)
    return text

def document_worker_ready(db,worker,checks):
    caps=s.latest(db,'dispatcher_review_capability',worker['id'],required=False)
    if not caps or not worker.get('verification_sha256') or caps['proof_sha256']!=worker['verification_sha256']:
        return False
    required=set(caps['required_checks'])
    if REVIEW_WORKTREE in checks:required=(required-{'no_tools'})|{REVIEW_WORKTREE}
    return required<=set(checks)<=set(caps['checks'])

def read_review_document(db,worker,payload):
    from . import workflow
    task=service.owned(db,worker,payload,
        ('task_id','lease_id','fence','dispatch_id','artifact_sha256'))
    service.fenced(task,payload)
    now=int(time.time())
    h.require(task['action']=='review' and REVIEW_DOCUMENT in task['checks']
              and task['state'] in ('dispatched_to_chat','running')
              and task['lease_expires_at']>now and task['dispatch_id']==payload['dispatch_id']
              and task['artifact_sha256']==payload['artifact_sha256'],
              'review_document_dispatch_mismatch',403)
    h.require(document_worker_ready(db,worker,task['checks']),'review_document_worker_not_ready',409)
    service.live(db,task,worker,now)
    workflow.review_authority(db,task,now,require_approved=True)
    meta=workflow.metadata(db,task['id'])
    h.require(meta and meta.get('review_id'),'linked_review_required',403)
    row=db.execute(select(h.reviews).where(h.reviews.c.id==meta['review_id'])).mappings().one()
    return {'version':VERSION,'execution_authorized':False,'task_id':task['id'],
            'artifact_sha256':task['artifact_sha256'],'document':review_document(db,row)}

def record_id(worker_id,name):return str(uuid5(NAMESPACE_URL,'native-receipt:'+worker_id+':'+name))

def validate_receipt(task,name,pin,value):
    import re
    h.require(isinstance(value,dict),'invalid_native_receipt')
    step=value.get('schema')=='questlog.executor.step-receipt.v1'
    fields=('schema','task_id','dispatch_id','execution_id','index','exit_code','stdout_sha256','stderr_sha256','procedure_pins') if step else (
        'schema','task_id','dispatch_id','execution_id','chat_id','turn_id','action','checks','step_receipts','native_configuration_sha256','artifact_sha256')
    w.closed(value,(*fields,'findings') if not step and 'findings' in value else fields);w.identifier(value['execution_id'])
    h.require(value['task_id']==task['id'] and value['dispatch_id']==task['dispatch_id'] and task['dispatch_id'] is not None,
              'receipt_task_identity_mismatch',403)
    if step:
        index=value['index'];h.require(type(index) is int and 0<=index<64,'invalid_receipt_step')
        expected='executor-step-'+value['execution_id']+'-'+str(index)+'.json'
        h.require(type(value['exit_code']) is int and -(2**31)<=value['exit_code']<2**31,'invalid_receipt_exit')
        w.digest(value['stdout_sha256']);w.digest(value['stderr_sha256'])
        pins=value['procedure_pins'];h.require(isinstance(pins,dict) and 1<=len(pins)<=64,'bounded_receipt_pins_required')
        for path,digest in pins.items():w.text(path,500);w.digest(digest)
    else:
        h.require(value['schema']=='questlog.executor.result.v1','invalid_native_receipt')
        expected='executor-result-'+value['execution_id']+'.json'
        h.require(value['chat_id']==task['chat_id'] and value['turn_id']==task['turn_id'] and value['action']==task['action']
                  and value['artifact_sha256']==task['artifact_sha256'],'receipt_context_mismatch',403)
        w.digest(value['native_configuration_sha256'])
        h.require(value['checks']=={key:'passed' for key in task['checks']},'receipt_checks_mismatch',409)
        h.require(isinstance(value['step_receipts'],list) and len(value['step_receipts'])<=64,'bounded_step_receipts_required')
        for item in value['step_receipts']:
            w.closed(item,('name','sha256'));w.digest(item['sha256']);w.text(item['name'],200)
            h.require(re.fullmatch(r'executor-step-[a-z0-9-]+\.json',item['name']) is not None,'invalid_step_receipt_name')
        if 'findings' in value:
            findings=value['findings'];w.closed(findings,('text','sha256','original_characters','truncated'))
            w.text(findings['text'],8192);w.digest(findings['sha256'])
            count=findings['original_characters']
            h.require(type(count) is int and len(findings['text'])<=count<=65536
                and type(findings['truncated']) is bool,'invalid_findings_size')
            if findings['truncated']:h.require(count>len(findings['text']),'invalid_findings_truncation')
            else:
                import hashlib
                h.require(count==len(findings['text']) and hashlib.sha256(findings['text'].encode()).hexdigest()==findings['sha256'],
                    'findings_digest_mismatch',409)
    h.require(name==expected,'receipt_name_identity_mismatch',409)
    raw=json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    import hashlib
    h.require(len(raw)<=12000 and hashlib.sha256(raw).hexdigest()==pin,'receipt_hash_or_size_mismatch',409)
    return raw

def run(db,worker_id,operation,operation_id,payload):
    w.identifier(operation_id);s.lock(db);service.policy(db)
    worker=service.registered(db,worker_id);h.require(worker['enabled'],'worker_disabled',403)
    if operation=='read_review_document':return read_review_document(db,worker,payload)
    w.closed(payload,('task_id','name','sha256','receipt'))
    task=s.latest(db,'dispatcher_task',w.identifier(payload['task_id']))
    h.require(task['worker_id']==worker['id'] and task['binding_digest']==worker['binding_digest'],
              'receipt_wrong_worker_or_binding',403)
    h.require(operation=='deliver','unknown_receipt_operation')
    name=w.text(payload['name'],200);pin=w.digest(payload['sha256'])
    validate_receipt(task,name,pin,payload['receipt'])
    for step in payload['receipt'].get('step_receipts',[]):
        found=db.execute(select(h.events.c.plan_json,h.events.c.review_id).where(
            h.events.c.id==record_id(worker_id,step['name']))).first()
        h.require(found is not None and found[1]==task['id'] and h.decode(found[0])['sha256']==step['sha256'],
                  'result_step_bytes_not_received',409)
    identity=record_id(worker_id,name)
    previous=db.execute(select(h.events.c.plan_json).where(h.events.c.id==identity)).first()
    if previous:
        existing=h.decode(previous[0]);h.require(existing['sha256']==pin,'immutable_receipt_conflict',409)
    else:
        from sqlalchemy import insert
        db.execute(insert(h.events).values(id=identity,review_id=task['id'],action=FAMILY,actor_id=None,revision=0,
            created_at=int(time.time()),plan_json=json.dumps({'worker_id':worker_id,'name':name,'sha256':pin,
                'receipt':payload['receipt']},sort_keys=True,separators=(',',':')),plan_digest=pin))
    return {'version':VERSION,'execution_authorized':False,'received':True,'name':name,'sha256':pin,
            'task_id':task['id'],'replayed':bool(previous)}

def metadata(db,task_id,task=None):
    rows=db.execute(select(h.events.c.plan_json).where(h.events.c.review_id==task_id,h.events.c.action==FAMILY).limit(66)).all()
    values=[]
    for row in rows:
        value=h.decode(row[0]);item={key:value[key] for key in ('name','sha256')}
        if value.get('receipt',{}).get('findings'):
            if task is None:task=s.latest(db,'dispatcher_task',task_id)
            try:
                h.require(value['worker_id']==task['worker_id'],'receipt_wrong_worker',403)
                validate_receipt(task,value['name'],value['sha256'],value['receipt'])
            except (h.Rejected,KeyError,TypeError,ValueError):pass
            else:item['findings']=value['receipt']['findings']
        values.append(item)
    return values
