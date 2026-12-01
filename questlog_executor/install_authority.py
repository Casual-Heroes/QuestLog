"""Minimal root installer reader/validator over the existing signed protocol.

No dependency on a user-writable virtualenv. Only status and fresh validation
are exposed; this client cannot create, approve, claim, restart or report tasks.
"""
import base64,hashlib,time,urllib.request,uuid
from .state import Halt,canonical,digest
from .transport import ORIGIN,PATH,V1,FIELDS,Signer,NoRedirect,decode

class InstallerAuthority:
    def __init__(self,profile,signer,journal,opener=None):
        self.profile=profile;self.signer=Signer(signer,profile['public_key']);self.journal=journal
        self.opener=opener or urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect())
    def call(self,label,operation,payload):
        if operation not in ('status','validate'):raise Halt('installer_authority_operation_forbidden')
        saved=self.journal.operation('installer:'+label,lambda:{'version':V1,'operation':operation,
            'operation_id':str(uuid.uuid4()),'payload':payload})
        if saved['operation']!=operation or saved['payload']!=payload:raise Halt('installer_authority_operation_changed')
        body=canonical(saved);request_id=str(uuid.uuid4());stamp=str(int(time.time()))
        message=f'questlog.dispatcher.worker.v1\nPOST\n{PATH}\n{self.profile["worker_id"]}\n{request_id}\n{stamp}\n{hashlib.sha256(body).hexdigest()}'.encode()
        headers={'Content-Type':'application/json','Accept':'application/json','User-Agent':'QuestLogProtectedInstaller/1.0',
            'X-QuestLog-Worker-ID':self.profile['worker_id'],'X-QuestLog-Request-ID':request_id,
            'X-QuestLog-Timestamp':stamp,'X-QuestLog-Signature':base64.b64encode(self.signer.sign(message)).decode()}
        started=time.monotonic()
        with self.opener.open(urllib.request.Request(ORIGIN+PATH,data=body,headers=headers,method='POST'),timeout=10) as reply:
            raw=reply.read(65537)
            if len(raw)>65536:raise Halt('installer_authority_reply_limit')
            value=decode(raw)
            if not isinstance(value,dict) or value.get('version')!=V1 or value.get('replayed') or value.get('requires_live_revalidation'):
                raise Halt('installer_authority_reply_not_fresh')
            task=value.get('task')
            if not isinstance(task,dict):raise Halt('installer_authority_task_required')
            self.task(task)
            expiry=None
            if operation=='validate':
                budget=reply.headers.get('X-QuestLog-Validation-Remaining-Seconds','')
                cache={v.strip().lower() for v in reply.headers.get('Cache-Control','').split(',')}
                if value.get('execution_authorized') is not True or reply.headers.get('X-QuestLog-Validation-Clock')!='request-start-monotonic-v1' or not {'private','no-store'}<=cache:
                    raise Halt('installer_live_authority_required')
                if not budget.isascii() or not budget.isdecimal() or not 0<int(budget)<=15:raise Halt('installer_live_budget_invalid')
                expiry=started+int(budget)
                if time.monotonic()>=expiry:raise Halt('installer_live_authority_expired')
            return value,expiry
    def task(self,task):
        p=self.profile
        if any(task.get(k)!=p[k] for k in ('worker_id','device_id','team','repository','worktree','lock_id','chat_id')):
            raise Halt('installer_foreign_worker_task')
        if task.get('action')!='install' or 'install' not in p['allowed_actions'] or p['recipes'].get(task.get('recipe_id'))!=task.get('recipe_sha256') or task.get('binding_digest')!=digest({k:v for k,v in p.items() if k not in ('enabled','verification_sha256')}):
            raise Halt('installer_binding_or_action_mismatch')
        if any(k not in task for k in FIELDS) or task.get('instructions_digest')!=digest({k:task[k] for k in FIELDS}):raise Halt('installer_task_payload_changed')
        return task
    def live(self,task):
        payload={k:task[k] for k in ('lease_id','fence','artifact_sha256','instructions_digest','binding_digest')};payload['task_id']=task['id']
        value,expiry=self.call(str(uuid.uuid4()),'validate',payload);current=value['task']
        if expiry is None or any(current.get(k)!=task[k] for k in ('id','lease_id','fence','dispatch_id','instructions_digest','artifact_sha256')):
            raise Halt('installer_live_fence_changed')
        return expiry
