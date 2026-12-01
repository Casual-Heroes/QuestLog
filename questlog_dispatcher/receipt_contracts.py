from copy import deepcopy
from .contracts import openapi as legacy,obj,ref,UUID,SHA
from . import receipts
from .receipts import VERSION
from .wire import WORKER_PATH

def openapi():
    doc=deepcopy(legacy());doc['info']={'title':'QuestLog own-task immutable native receipts','version':'1.0.0'}
    common={'task_id':UUID,'dispatch_id':UUID,'execution_id':UUID}
    artifact=obj({'name':{'type':'string','maxLength':200},'sha256':SHA})
    step=obj({'schema':{'const':'questlog.executor.step-receipt.v1'},**common,
        'index':{'type':'integer','minimum':0,'maximum':63},'exit_code':{'type':'integer','minimum':-(2**31),'maximum':2**31-1},
        'stdout_sha256':SHA,'stderr_sha256':SHA,
        'procedure_pins':{'type':'object','minProperties':1,'maxProperties':64,'propertyNames':{'maxLength':500},'additionalProperties':SHA}})
    result=obj({'schema':{'const':'questlog.executor.result.v1'},**common,
        'chat_id':{'type':'string','maxLength':500},'turn_id':{'type':['string','null'],'maxLength':200},
        'action':{'enum':['review','implement','test','package','install','activate','restart','rollback']},
        'checks':{'type':'object','minProperties':1,'maxProperties':12,'additionalProperties':{'const':'passed'}},
        'step_receipts':{'type':'array','maxItems':64,'items':artifact},'native_configuration_sha256':SHA,'artifact_sha256':SHA})
    # Optional additive result data: old receipts and reply schemas remain valid.
    result['properties']['findings']=obj({'text':{'type':'string','minLength':1,'maxLength':8192},
        'sha256':SHA,'original_characters':{'type':'integer','minimum':1,'maximum':65536},'truncated':{'type':'boolean'}})
    request=obj({'version':{'const':VERSION},'operation':{'const':'deliver'},'operation_id':UUID,
        'payload':obj({'task_id':UUID,'name':{'type':'string','maxLength':200},'sha256':SHA,
            'receipt':{'oneOf':[ref('NativeStepReceipt'),ref('NativeResultReceipt')]}})})
    reply=obj({'version':{'const':VERSION},'execution_authorized':{'const':False},'received':{'const':True},
        'name':{'type':'string','maxLength':200},'sha256':SHA,'task_id':UUID,'replayed':{'type':'boolean'}})
    # An existing process may lazily import this schema after files are staged.
    # Advertise the new transport only when its receipt handler is loaded.
    if hasattr(receipts,'read_review_document'):
        read_request=obj({'version':{'const':VERSION},'operation':{'const':'read_review_document'},'operation_id':UUID,
            'payload':obj({'task_id':UUID,'lease_id':UUID,'fence':{'type':'integer'},'dispatch_id':UUID,'artifact_sha256':SHA})})
        read_reply=obj({'version':{'const':VERSION},'execution_authorized':{'const':False},
            'task_id':UUID,'artifact_sha256':SHA,'document':{'type':'string','minLength':1,'maxLength':receipts.DOCUMENT_LIMIT}})
        request={'oneOf':[request,read_request]}
        reply={'oneOf':[reply,read_reply]}
    doc['components']['schemas'].update(ReceiptRequest=request,ReceiptReply=reply,NativeStepReceipt=step,NativeResultReceipt=result)
    post=doc['paths'][WORKER_PATH]['post'];post['operationId']='deliverOwnTaskReceipt'
    post['requestBody']['content']['application/json']['schema']=ref('ReceiptRequest')
    post['responses']['200']['content']['application/json']['schema']=ref('ReceiptReply')
    post['description']='Existing per-worker signed POST. Own task only, bounded canonical receipt and SHA256. Stores immutable evidence only; never authorizes, renews or completes work.'
    doc['paths'].pop('/api/admin/questlog-dispatcher/')
    return doc
