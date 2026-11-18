"""Additive closed wire schema for human waits; no edits to old discovery pins."""
from copy import deepcopy
from .contracts import openapi as legacy,obj,ref,UUID,SHA,TEXT
from .operator_wait import VERSION
from .wire import WORKER_PATH

def openapi():
    document=deepcopy(legacy())
    document['info']={'title':'QuestLog durable operator wait','version':'1.0.0'}
    common={'task_id':UUID,'lease_id':UUID,'fence':{'type':'integer','minimum':1},'execution_id':UUID}
    payloads={'status':obj({'task_id':UUID}),'wait':obj({**common,'index':{'type':'integer','minimum':0,'maximum':63},
        'step_sha256':SHA,'instructions':TEXT}),'begin':obj(common),'complete':obj(common)}
    request=obj({'version':{'const':VERSION},'operation':{'enum':list(payloads)},'operation_id':UUID,'payload':{}})
    request['oneOf']=[{'properties':{'operation':{'const':op},'payload':shape}} for op,shape in payloads.items()]
    wait=obj({'id':UUID,'revision':{'type':'integer','minimum':1},'worker_id':UUID,'execution_id':UUID,
        'index':{'type':'integer','minimum':0,'maximum':63},'step_sha256':SHA,'instructions':TEXT,
        'pins':obj({'artifact_sha256':SHA,'instructions_digest':SHA,'binding_digest':SHA,'recipe_sha256':SHA,'dispatch_id':UUID}),
        'state':{'enum':['waiting','released','executing','completed']},'waiting_at':{'type':'integer','minimum':0},
        'resumed_at':{'type':['integer','null'],'minimum':0},'resumed_by':{'type':['integer','null'],'minimum':1},
        'paused_seconds':{'type':'integer','minimum':0}})
    reply=obj({'version':{'const':VERSION},'execution_authorized':{'const':False},'task':ref('TaskSnapshot'),
               'operator_wait':{'anyOf':[ref('OperatorWait'),{'type':'null'}]}})
    reply['properties']['replayed']={'type':'boolean'}
    schemas=document['components']['schemas'];schemas.update(OperatorRequest=request,OperatorWait=wait,OperatorReply=reply)
    operation=document['paths'][WORKER_PATH]['post']
    operation['operationId']='operatorWaitOperation'
    operation['requestBody']['content']['application/json']['schema']=ref('OperatorRequest')
    operation['responses']['200']['content']['application/json']['schema']=ref('OperatorReply')
    operation['description']='Signed inert wait/status or exact single-use begin receipt. Never grants execution; use fresh legacy validate before and during commands. Waiting has no expiry. Human resume requires Admin and CSRF.'
    document['paths']['/api/admin/questlog-dispatcher/']['post']['requestBody']['content']['application/json']['schema']=obj({
        'operation':{'const':'resume_operator'},'task_id':UUID,'expected_revision':{'type':'integer','minimum':1},
        'expected_wait_revision':{'type':'integer','minimum':1}})
    return document
