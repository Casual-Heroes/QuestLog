"""Own-task bounded receipts over the existing signed channel; never authority.

No SSH login, file path, commands, arbitrary blob or private payload is accepted.
Audit storage is immutable and indexed by the actual task. Legacy transports
and report schemas are unchanged.
"""
import json,time
from uuid import uuid5,NAMESPACE_URL
from sqlalchemy import select
from . import wire as w,state as s,service
from questlog_handoff_reviews import store as h

VERSION='questlog.dispatcher.receipts.v1'
FAMILY='dispatcher_native_receipt'

def record_id(worker_id,name):return str(uuid5(NAMESPACE_URL,'native-receipt:'+worker_id+':'+name))

def validate_receipt(task,name,pin,value):
    import re
    h.require(isinstance(value,dict),'invalid_native_receipt')
    step=value.get('schema')=='questlog.executor.step-receipt.v1'
    fields=('schema','task_id','dispatch_id','execution_id','index','exit_code','stdout_sha256','stderr_sha256','procedure_pins') if step else (
        'schema','task_id','dispatch_id','execution_id','chat_id','turn_id','action','checks','step_receipts','native_configuration_sha256','artifact_sha256')
    w.closed(value,fields);w.identifier(value['execution_id'])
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
    h.require(name==expected,'receipt_name_identity_mismatch',409)
    raw=json.dumps(value,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
    import hashlib
    h.require(len(raw)<=12000 and hashlib.sha256(raw).hexdigest()==pin,'receipt_hash_or_size_mismatch',409)
    return raw

def run(db,worker_id,operation,operation_id,payload):
    w.identifier(operation_id);s.lock(db);service.policy(db)
    worker=service.registered(db,worker_id);h.require(worker['enabled'],'worker_disabled',403)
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

def metadata(db,task_id):
    rows=db.execute(select(h.events.c.plan_json).where(h.events.c.review_id==task_id,h.events.c.action==FAMILY).limit(66)).all()
    return [{key:value[key] for key in ('name','sha256')} for value in (h.decode(row[0]) for row in rows)]
