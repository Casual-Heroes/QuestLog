"""Separate additive contract; never alter installed legacy OpenAPI pins."""
from copy import deepcopy
from .contracts import openapi as legacy,obj,ref,UUID,SHA,TEXT
from . import wire as w,workflow as f

def openapi():
    nullable_uuid={'anyOf':[UUID,{'type':'null'}]}
    nullable_time={'type':['integer','null'],'minimum':0}
    meta=obj({'id':UUID,'revision':{'type':'integer','minimum':1},'worker_id':UUID,'proposer_worker_id':UUID,
        'state':{'enum':['awaiting_decision','approved','rejected','superseded']},'candidate_digest':SHA,
        **{name:nullable_uuid for name in ('parent_task_id','replaces_task_id','replacement_task_id','revision_task_id','review_id')},
        'reason':{'type':'string','maxLength':1200},'feedback_received':{'type':'boolean'},
        'review_revision':nullable_time,'review_plan_digest':{'anyOf':[SHA,{'type':'null'}]},
        'decision_at':nullable_time,'decided_by':nullable_time})
    payloads={'feedback':obj({}),'feedback_received':obj({'task_id':UUID,'expected_revision':{'type':'integer','minimum':1}}),
        'plan_revision':obj({'task_id':UUID,'expected_revision':{'type':'integer','minimum':1},'checks':{
            'type':'array','minItems':1,'maxItems':12,'uniqueItems':True,'items':{'type':'string','minLength':1,'maxLength':200}}}),
        'propose':obj({'candidate':ref('TaskInput'),'parent_task_id':nullable_uuid,'replaces_task_id':nullable_uuid})}
    common={'task_id':UUID,'lease_id':UUID,'fence':{'type':'integer','minimum':1},'execution_id':UUID}
    payloads.update(procedure_status=obj({'task_id':UUID}),procedure_started=obj({**common,'recipe_sha256':SHA,
        'step_count':{'type':'integer','minimum':1,'maximum':64}}),
        procedure_step=obj({**common,'index':{'type':'integer','minimum':0,'maximum':63},
            'phase':{'enum':['intent','verified','failed']},'receipt_sha256':{'anyOf':[SHA,{'type':'null'}]}}),
        procedure_report=obj({**common,'status':{'enum':['completed','failed','blocked']},'summary':TEXT,
            'evidence':{'anyOf':[ref('Evidence'),{'type':'null'}]}}))
    payloads['procedure_resume']=obj(common)
    payloads['procedure_resolve']=obj({**common,'index':{'type':'integer','minimum':0,'maximum':63},
        'phase':{'enum':['verified','failed']},'receipt_sha256':SHA})
    request=obj({'version':{'const':f.VERSION},'operation':{'enum':list(payloads)},'operation_id':UUID,'payload':{}})
    request['oneOf']=[{'properties':{'operation':{'const':key},'payload':value}} for key,value in payloads.items()]
    reply={'type':'object','additionalProperties':False,'required':['version','execution_authorized'],'properties':{
        'version':{'const':f.VERSION},'execution_authorized':{'const':False},'replayed':{'type':'boolean'},
        'proposal':ref('TaskSnapshot'),'revision_task':ref('TaskSnapshot'),'workflow':ref('WorkflowMetadata'),'feedback_receipt':ref('WorkflowMetadata'),
        'execution_task':ref('TaskSnapshot'),'procedure':{'anyOf':[ref('Procedure'),{'type':'null'}]},
        'feedback':{'type':'array','maxItems':2,'items':obj({'task_id':UUID,'revision':{'type':'integer','minimum':1},
            'reason':TEXT,'parent_task_id':nullable_uuid,'candidate':ref('TaskInput')})}}}
    inputs=[obj({'operation':{'const':'bind_review'},'review_id':UUID,'expected_review_revision':{'type':'integer','minimum':1},
        'plan_digest':SHA,'candidate':ref('TaskInput')}),
        obj({'operation':{'const':'approve'},'task_id':UUID,'expected_revision':{'type':'integer','minimum':1}}),
        obj({'operation':{'const':'reject'},'task_id':UUID,'expected_revision':{'type':'integer','minimum':1},'reason':TEXT})]
    document=deepcopy(legacy());document['info']={'title':'QuestLog owner decision and revision workflow','version':'1.0.0'}
    procedure=obj({'id':UUID,'revision':{'type':'integer','minimum':1},'execution_id':UUID,'worker_id':UUID,
        'recipe_sha256':SHA,'step_count':{'type':'integer','minimum':1,'maximum':64},
        'verified_steps':{'type':'array','maxItems':64,'items':{'type':'integer','minimum':0,'maximum':63}},
        'step_index':{'type':['integer','null'],'minimum':0,'maximum':63},'step_phase':{'enum':[None,'intent','verified','failed']},
        'receipts':{'type':'array','maxItems':64,'items':obj({'index':{'type':'integer','minimum':0,'maximum':63},'phase':{'enum':['verified','failed']},'sha256':SHA})},
        'state':{'enum':['running','blocked','failed','completed']}})
    schemas=document['components']['schemas'];schemas.update(WorkflowMetadata=meta,WorkflowRequest=request,WorkflowReply=reply,Procedure=procedure)
    operation=document['paths'][w.WORKER_PATH]['post']
    operation['operationId']='workerWorkflowOperation'
    operation['description']='Same fixed path and per-worker signature as dispatcher v1, including exact body hash. Distinct envelope version; no operation grants execution. Proposals and replacements require explicit owner approval. Acknowledgement records receipt only.'
    operation['requestBody']['content']['application/json']['schema']=ref('WorkflowRequest')
    operation['responses']['200']['content']['application/json']['schema']=ref('WorkflowReply')
    document['paths'].pop('/api/admin/questlog-dispatcher/')
    document['paths']['/api/admin/questlog-dispatcher/workflow/']={'post':{
        'operationId':'ownerWorkflowDecision','description':'Existing dual-admin, live owner and CSRF boundary. Exact revisions required. Bound handoff approval queues atomically; no historical ACK import.',
        'requestBody':{'required':True,'content':{'application/json':{'schema':{'oneOf':inputs}}}},
        'responses':{'200':{'description':'Exact owner decision stored'},'403':{'description':'Owner or authority denied'},'409':{'description':'Revision, binding or recipe mismatch'}}}}
    return document
