"""Existing device key, fixed signed origin, durable operations and live budgets."""
import base64,hashlib,json,time,urllib.request,urllib.error,uuid
from http.client import IncompleteRead
from pathlib import Path
from .state import Halt,canonical,digest,regular,file_sha

ORIGIN='https://questlog.casual-heroes.com'
PATH='/api/v1/questlog-dispatcher/worker/'
V1='questlog.dispatcher.v1';WF='questlog.dispatcher.workflow.v1';OP='questlog.dispatcher.operator.v1';RECEIPTS='questlog.dispatcher.receipts.v1'
FIELDS=('worker_id','action','artifact_sha256','instructions','checks','dependencies','timeout_seconds','recipe_id','recipe_sha256','deployment')

def model_schema(schema):
    """Generation format only; NEVER use this projection for authorization.

    Provider strict output supports a subset of JSON Schema. Keep the full
    TaskInput validator below and the independent server validator unchanged.
    """
    result={key:value for key,value in schema.items() if key in ('type','enum','$ref','additionalProperties','required')}
    if 'const' in schema:result['enum']=[schema['const']]
    if 'properties' in schema:result['properties']={key:model_schema(value) for key,value in schema['properties'].items()}
    if 'items' in schema:result['items']=model_schema(schema['items'])
    if 'anyOf' in schema:result['anyOf']=[model_schema(value) for value in schema['anyOf']]
    return result

def decode(raw):
    def pairs(items):
        value={}
        for key,item in items:
            if key in value:raise Halt('duplicate_json_field')
            value[key]=item
        return value
    return json.loads(raw,object_pairs_hook=pairs,parse_constant=lambda _:(_ for _ in ()).throw(Halt('nonfinite_json')))

class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):raise Halt('redirect_forbidden')

class Signer:
    def __init__(self,config,public):self.config=config;self.public=public
    def sign(self,message):
        from cryptography.hazmat.primitives.serialization import load_pem_private_key,load_der_private_key,Encoding,PublicFormat
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        path=regular(self.config['path'])
        if self.config['format']=='pem':
            import os
            if os.name=='nt' or path.stat().st_mode&0o077:raise Halt('owner_only_key_required')
            key=load_pem_private_key(path.read_bytes(),password=None)
        else:
            from .windows_key import unprotect
            raw=unprotect(path.read_bytes())
            key=load_der_private_key(raw,password=None) if self.config['format']=='dpapi_pkcs8' else Ed25519PrivateKey.from_private_bytes(raw)
        if not isinstance(key,Ed25519PrivateKey) or key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw).hex()!=self.public:
            raise Halt('signing_identity_mismatch')
        return key.sign(message)

class Client:
    def __init__(self,profile,signer,journal,contracts,opener=None):
        from jsonschema import Draft202012Validator,FormatChecker
        self.profile=profile;self.signer=signer;self.journal=journal
        self.validators={}
        for version,doc in contracts.items():
            schema='ReceiptReply' if version==RECEIPTS else 'OperatorReply' if version==OP else 'WorkflowReply' if version==WF else 'WorkerReply'
            self.validators[version]=Draft202012Validator({'$ref':'#/components/schemas/'+schema,'components':doc['components']},format_checker=FormatChecker())
        self.input_validator=Draft202012Validator({'$ref':'#/components/schemas/TaskInput','components':contracts[WF]['components']},format_checker=FormatChecker())
        def expand(value):
            if isinstance(value,dict):
                if '$ref' in value:return expand(contracts[WF]['components']['schemas'][value['$ref'].rsplit('/',1)[1]])
                return {k:expand(v) for k,v in value.items() if k!='allOf'}
            if isinstance(value,list):return [expand(v) for v in value]
            return value
        self.input_schema=expand(contracts[WF]['components']['schemas']['TaskInput'])
        self.opener=opener or urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    def call(self,label,operation,payload,version=V1):
        saved=self.journal.operation(version+':'+label,lambda:{'version':version,'operation':operation,'operation_id':str(uuid.uuid4()),'payload':payload})
        if saved['payload']!=payload or saved['operation']!=operation:raise Halt('logical_operation_changed')
        body=canonical(saved)
        if len(body)>16000:raise Halt('request_size')
        identity=str(uuid.uuid4());stamp=str(int(time.time()))
        message=f'questlog.dispatcher.worker.v1\nPOST\n{PATH}\n{self.profile["worker_id"]}\n{identity}\n{stamp}\n{hashlib.sha256(body).hexdigest()}'.encode()
        headers={'Content-Type':'application/json','Accept':'application/json','User-Agent':'QuestLogExecutionRunner/1.0',
            'X-QuestLog-Worker-ID':self.profile['worker_id'],'X-QuestLog-Request-ID':identity,
            'X-QuestLog-Timestamp':stamp,'X-QuestLog-Signature':base64.b64encode(self.signer.sign(message)).decode()}
        start=time.monotonic()
        try:
            response=self.opener.open(urllib.request.Request(ORIGIN+PATH,data=body,headers=headers,method='POST'),timeout=15)
        except urllib.error.HTTPError as error:
            code=error.code;error.close();raise Halt('dispatcher_http_'+str(code)) from None
        except (urllib.error.URLError,TimeoutError,ConnectionError):raise Halt('dispatcher_offline_reconcile') from None
        with response:
            try:raw=response.read(65537)
            except (IncompleteRead,TimeoutError,ConnectionError):raise Halt('dispatcher_offline_reconcile') from None
            if len(raw)>65536:raise Halt('reply_size')
            value=decode(raw);self.validators[version].validate(value)
            if value.get('version')!=version:raise Halt('reply_version_mismatch')
            budget=response.headers.get('X-QuestLog-Validation-Remaining-Seconds','')
            expiry=None
            if operation=='validate' and value.get('execution_authorized') is True and not value.get('replayed'):
                cache={p.strip().lower() for p in response.headers.get('Cache-Control','').split(',')}
                if response.headers.get('X-QuestLog-Validation-Clock')!='request-start-monotonic-v1' or not {'private','no-store'}<=cache:
                    raise Halt('live_clock_metadata_required')
                if not budget.isascii() or not budget.isdecimal() or not 0<int(budget)<=15:raise Halt('live_clock_budget_invalid')
                expiry=start+int(budget)
                if time.monotonic()>=expiry:raise Halt('live_validation_expired')
        return value,expiry
    def task(self,task):
        p=self.profile
        if any(task[k]!=p[k] for k in ('worker_id','device_id','team','repository','worktree','lock_id','chat_id')):raise Halt('foreign_task')
        if task['action'] not in p['allowed_actions']:raise Halt('unregistered_action')
        if task['binding_digest']!=digest({k:v for k,v in p.items() if k not in ('enabled','verification_sha256')}):raise Halt('binding_changed')
        if task['instructions_digest']!=digest({k:task[k] for k in FIELDS}):raise Halt('instructions_changed')
        return task
    def live(self,task):
        payload={k:task[k] for k in ('lease_id','fence','artifact_sha256','instructions_digest','binding_digest')};payload['task_id']=task['id']
        value,expiry=self.call(str(uuid.uuid4()),'validate',payload)
        if value.get('execution_authorized') is not True or value.get('replayed') or value.get('requires_live_revalidation') or expiry is None:raise Halt('fresh_authority_required')
        current=self.task(value['task'])
        if any(current[k]!=task[k] for k in ('id','lease_id','fence','dispatch_id','instructions_digest','artifact_sha256')):raise Halt('task_fence_changed')
        return expiry
