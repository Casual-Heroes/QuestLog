"""OpenAPI 3.1 generated from the actual closed v1 operation envelopes."""
from . import wire as w

def obj(properties):return {'type':'object','additionalProperties':False,'required':list(properties),'properties':properties}
def ref(name):return {'$ref':'#/components/schemas/'+name}
UUID={'type':'string','format':'uuid'}
SHA={'type':'string','pattern':'^[a-f0-9]{64}$'}
TEXT={'type':'string','minLength':1,'maxLength':1200}

def openapi():
    evidence=obj({'checks':{'type':'object','minProperties':1,'additionalProperties':{'const':'passed'}},
        'artifacts':{'type':'array','minItems':1,'maxItems':8,'items':obj({'name':{'type':'string','pattern':'^[A-Za-z0-9][A-Za-z0-9._-]{0,199}$'},'sha256':SHA})},'summary':TEXT})
    deployment=obj({'package_version':{'type':'string','minLength':1,'maxLength':1500},
        'prerequisites':{'type':'array','minItems':1,'maxItems':12,'items':{'type':'string','minLength':1,'maxLength':200}},
        **{key:{'type':'string','minLength':1,'maxLength':1500} for key in ('install_steps','verify_steps','rollback_steps','restart_impact')}})
    task=obj({'worker_id':UUID,'action':{'enum':list(w.DEVELOPMENT+w.PRIVILEGED)},'artifact_sha256':SHA,
        'instructions':{'type':'string','minLength':1,'maxLength':4000},'checks':{'type':'array','uniqueItems':True,'minItems':1,'maxItems':12,'items':{'type':'string','minLength':1,'maxLength':200}},
        'dependencies':{'type':'array','maxItems':12,'items':UUID},'timeout_seconds':{'type':'integer','minimum':60,'maximum':3600},
        'recipe_id':{'type':['string','null'],'maxLength':100},'recipe_sha256':{'anyOf':[SHA,{'type':'null'}]},
        'deployment':{'anyOf':[ref('Deployment'),{'type':'null'}]}})
    task['allOf']=[{'if':{'properties':{'action':{'enum':list(w.PRIVILEGED)}}},'then':{'properties':{'recipe_id':{'type':'string','minLength':1},'recipe_sha256':SHA,'deployment':ref('Deployment')}},
        'else':{'properties':{key:{'type':'null'} for key in ('recipe_id','recipe_sha256','deployment')}}}]
    common={'task_id':UUID,'lease_id':UUID,'fence':{'type':'integer','minimum':1}}
    payloads={'poll':obj({}),'status':obj({'task_id':UUID}),'claim':obj({}),
        'validate':obj({**common,'artifact_sha256':SHA,'instructions_digest':SHA,'binding_digest':SHA}),
        'reserve_dispatch':obj({**common,'artifact_sha256':SHA,'instructions_digest':SHA,'binding_digest':SHA}),
        'heartbeat':obj(common),'started':obj({**common,'dispatch_id':UUID,'chat_id':{'type':'string','minLength':1,'maxLength':500},'turn_id':{'type':'string','minLength':1,'maxLength':200}}),
        'report':obj({**common,'status':{'enum':['blocked','failed','completed']},'summary':TEXT,'evidence':{'anyOf':[ref('Evidence'),{'type':'null'}]}}),
        'reconcile':obj({**common,'dispatch_id':UUID,'chat_id':{'type':'string','maxLength':500},'turn_id':{'type':['string','null'],'maxLength':200},
            'resolution':{'enum':['running','completed','failed','cancelled','unknown']},'evidence':{'anyOf':[ref('Evidence'),{'type':'null'}]}}),
        'follow_on':obj({'task_id':UUID,'candidate':ref('TaskInput')})}
    worker_request=obj({'version':{'const':w.VERSION},'operation':{'enum':list(payloads)},'operation_id':UUID,'payload':{}})
    worker_request['oneOf']=[{'properties':{'operation':{'const':key},'payload':value}} for key,value in payloads.items()]
    registration=obj({'worker_id':UUID,'device_id':UUID,'team':{'enum':list(w.TEAMS)},'repository':{'type':'string','minLength':1,'maxLength':500},
        'worktree':{'type':'string','minLength':1,'maxLength':500},'lock_id':UUID,'chat_id':{'type':'string','pattern':'^[A-Za-z0-9][A-Za-z0-9._:-]{0,199}$'},
        'public_key':SHA,'allowed_actions':{'type':'array','minItems':1,'uniqueItems':True,'items':{'enum':list(w.DEVELOPMENT+w.PRIVILEGED)}},
        'recipes':{'type':'object','maxProperties':8,'additionalProperties':SHA},'enabled':{'type':'boolean'},'verification_sha256':{'anyOf':[SHA,{'type':'null'}]}})
    admin_inputs=[obj({'operation':{'const':'register'},'registration':ref('WorkerRegistration'),'expected_revision':{'type':'integer','minimum':0}}),
        obj({'operation':{'const':'assign'},'task':ref('TaskInput')}),
        obj({'operation':{'enum':['approve','cancel']},'task_id':UUID,'expected_revision':{'type':'integer','minimum':1}}),
        obj({'operation':{'const':'set_worker_enabled'},'worker_id':UUID,'expected_revision':{'type':'integer','minimum':1},'enabled':{'type':'boolean'}})]
    nullable_uuid={'anyOf':[UUID,{'type':'null'}]};nullable_time={'type':['integer','null'],'minimum':0}
    task_properties={**task['properties'],**{key:UUID for key in ('id','device_id','lock_id')},
        **{key:{'type':'integer','minimum':1} for key in ('owner_id','revision','queue_order')},
        **{key:{'type':'integer','minimum':0} for key in ('created_at','lease_expires_at','fence')},
        **{key:SHA for key in ('binding_digest','instructions_digest')},
        **{key:{'type':'string','maxLength':500} for key in ('repository','worktree','chat_id')},
        'team':{'enum':list(w.TEAMS)},'state':{'enum':['pending_approval','queued','claimed','dispatched_to_chat','running','blocked','failed','completed','cancelled','reconcile_required']},
        **{key:nullable_time for key in ('approval_revision','approval_expires_at','authorized_until','started_at')},
        **{key:nullable_uuid for key in ('lease_id','dispatch_id','parent_task_id','follow_on_id')},
        'turn_id':{'type':['string','null'],'maxLength':200},'last_report':{'type':'string','maxLength':1600},
        'evidence':{'anyOf':[ref('Evidence'),{'type':'null'}]}}
    snapshot=obj(task_properties);snapshot['allOf']=task['allOf']
    public_properties={key:value for key,value in registration['properties'].items() if key!='public_key'}
    public_properties.update(id=UUID,revision={'type':'integer','minimum':1},binding_digest=SHA,last_seen_at={'type':'integer','minimum':0})
    summary_keys=('id','revision','queue_order','action','state','artifact_sha256','chat_id','dispatch_id','turn_id')
    reply={'type':'object','additionalProperties':False,'required':['version'],'properties':{'version':{'const':w.VERSION},'execution_authorized':{'type':'boolean'},
        'task':{'anyOf':[ref('TaskSnapshot'),{'type':'null'}]},'task_id':UUID,'worker':ref('WorkerPublic'),
        'tasks':{'type':'array','maxItems':50,'items':obj({key:task_properties[key] for key in summary_keys})},'follow_on':ref('TaskSnapshot'),
        'valid_until':{'type':'integer'},'replayed':{'type':'boolean'},'requires_live_revalidation':{'type':'boolean'},
        'next_operation':{'type':'string'},'instruction':{'type':'string'},'completion_accepted':{'type':'boolean'}}}
    error=obj({'error':{'type':'string'}})
    return {'openapi':'3.1.0','info':{'title':'QuestLog central approved-work dispatcher','version':'1.0.0'},
        'servers':[{'url':'https://questlog.casual-heroes.com'}],
        'paths':{w.WORKER_PATH:{'post':{'operationId':'workerOperation','description':'Ed25519 signed POST. No cookies, Origin, query parameters or legacy credentials. Operation IDs are replay-safe; replays never renew execution authority.',
            'parameters':[{'name':key,'in':'header','required':True,'schema':{'type':'string'}} for key in ('X-QuestLog-Worker-ID','X-QuestLog-Request-ID','X-QuestLog-Timestamp','X-QuestLog-Signature')],
            'requestBody':{'required':True,'content':{'application/json':{'schema':ref('WorkerRequest')}}},
            'responses':{'200':{'description':'Current operation receipt, not blanket execution authority','content':{'application/json':{'schema':ref('WorkerReply')}}},
                **{str(code):{'description':meaning,'content':{'application/json':{'schema':ref('Error')}}} for code,meaning in ((400,'Invalid closed schema'),(401,'Invalid signature or timestamp'),(403,'Wrong worker, revoked or expired authority'),(409,'Conflict, stale fence, replay or unresolved turn'),(413,'Size bound'),(429,'Rate limit'),(503,'Disabled or unavailable'))}}}},
            '/api/admin/questlog-dispatcher/':{'get':{'operationId':'adminQueue','description':'Existing live dual-admin plus explicit owner allowlist. Private/no-store.',
                'responses':{'200':{'description':'Policy, registrations and bounded task queue'}}},
                'post':{'operationId':'adminDecision','description':'Same human boundary plus CSRF. Worker signatures never grant Admin access.',
                    'requestBody':{'required':True,'content':{'application/json':{'schema':{'oneOf':admin_inputs}}}},
                    'responses':{'200':{'description':'Owner mutation recorded'},'403':{'description':'Owner/admin/CSRF denied'},'409':{'description':'Revision/state conflict'}}}}},
        'components':{'schemas':{'WorkerRequest':worker_request,'WorkerReply':reply,'WorkerRegistration':registration,
            'WorkerPublic':obj(public_properties),'TaskInput':task,'TaskSnapshot':snapshot,'Evidence':evidence,'Deployment':deployment,'Error':error}}}
