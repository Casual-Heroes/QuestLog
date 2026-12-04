"""Separate versioned public-start contract; the legacy broker stays 1.0.0."""
from copy import deepcopy
from app.alfador_ai.research_broker_wire import document as legacy_document
from .admission import ROOT,VERSION,MAX_PUBLIC_SESSIONS,MAX_START_REQUESTS,MAX_WORKLOAD_REQUESTS,broker


# Dispatch still accepts these aliases, which were added after Core pinned v1.
_FFXIV_QUEST_ALIASES = frozenset({'ffxiv-quest-search', 'ffxiv-quest-record'})


def document():
    legacy=legacy_document();schemas=deepcopy(legacy['components']['schemas'])
    operations = [op for op in broker.OPERATIONS if op not in _FFXIV_QUEST_ALIASES]
    execute = schemas['ResearchExecute']
    execute['oneOf'] = [
        branch for branch in execute['oneOf']
        if branch['properties']['operation']['const'] not in _FFXIV_QUEST_ALIASES
    ]
    schemas['ResearchResult']['properties']['operation']['enum'] = operations
    schemas['PublicStartRequest']={'type':'object','additionalProperties':False,'required':['game','request_key'],
        'properties':{'game':{'type':'string','minLength':1,'maxLength':40},
            'request_key':{'type':'string','format':'uuid'}}}
    schemas['PublicResearchSession']={'allOf':[{'$ref':'#/components/schemas/ResearchSession'},
        {'properties':{'mode':{'const':'public'},'status':{'const':'active'},
            'resources':{'type':'array','maxItems':0}}}]}
    schemas['PublicStartError']={'type':'object','additionalProperties':False,'required':['error','request_id'],
        'properties':{'error':{'type':'string','pattern':'^[a-z0-9_]{1,64}$'},
            'request_id':{'type':'string','pattern':'^[A-Za-z0-9_-]{43}$'}}}
    constants={'schema':'questlog.ai-public-start-manifest.v1','version':VERSION,'implemented':True,
        'required_scope':'ai:research','consent_version':'alfador-ai-connect-v3',
        'public_start_url':ROOT+'public-start/','manifest_url':ROOT+'public-manifest/',
        'openapi_url':ROOT+'public-openapi/','session_status_url':ROOT+'session-status/',
        'execute_url':ROOT+'execute/','end_url':ROOT+'end/','session_schema':'questlog.ai-research-session.v1',
        'initial_status':'active','mode':'public','resources_always_empty':True,'browser_review_required':False,
        'selected_resources_browser_review_required':True,'legacy_session_request_unchanged':True,
        'writes':False,'private_enumeration':False,'existing_grants_elevated':False}
    props={key:{'const':value} for key,value in constants.items()}
    props.update({'enabled':{'type':'boolean'},'schema_installed':{'type':'boolean'},
        'games':{'type':'array','uniqueItems':True,'items':{'type':'string','maxLength':40}},
        'operations':{'type':'array','uniqueItems':True,'items':{'enum':[op for op in operations if op not in broker.PRIVATE]}},
        'public_operation_matrix':{'type':'object','additionalProperties':{'type':'object','additionalProperties':False,
            'required':['operations','calculations'],'properties':{
                'operations':{'type':'array','items':{'type':'string'}},'calculations':{'type':'array','items':{'type':'string'}}}}},
        'limits':{'type':'object','additionalProperties':False,
            'properties':{key:{'const':value} for key,value in {
                'starts_per_owner_per_minute':6,'starts_per_grant_per_minute':6,
                'requests_per_owner_per_minute':MAX_START_REQUESTS,'requests_per_grant_per_minute':MAX_START_REQUESTS,
                'requests_per_workload_per_minute':MAX_WORKLOAD_REQUESTS,
                'active_public_sessions_per_owner':MAX_PUBLIC_SESSIONS,'active_public_sessions_per_grant':1,
                'absolute_seconds':broker.ABSOLUTE,'idle_seconds':broker.IDLE,'tool_calls':broker.MAX_CALLS,
                'session_response_bytes':broker.MAX_BYTES,'maximum_input_bytes':4096,'maximum_output_bytes':broker.MAX_RESULT}.items()},
            'required':['starts_per_owner_per_minute','starts_per_grant_per_minute','active_public_sessions_per_owner',
                'requests_per_owner_per_minute','requests_per_grant_per_minute','requests_per_workload_per_minute',
                'active_public_sessions_per_grant','absolute_seconds','idle_seconds','tool_calls','session_response_bytes',
                'maximum_input_bytes','maximum_output_bytes']}})
    schemas['PublicStartManifest']={'type':'object','additionalProperties':False,'properties':props,'required':list(props)}
    request={'type':'object','additionalProperties':False,'required':['authorization','request'],
        'properties':{'authorization':{'type':'object','additionalProperties':False,
            'required':['token','device_id','audience'],'properties':{
                'token':{'type':'string','minLength':43,'maxLength':200},
                'device_id':{'type':'string','minLength':1,'maxLength':128},
                'audience':{'const':'alfador.core.ai.v1'}}},
            'request':{'$ref':'#/components/schemas/PublicStartRequest'}}}
    responses={'200':{'description':'Active public session; mode=public, resources=[]; never a browser-pending session.',
        'content':{'application/json':{'schema':{'$ref':'#/components/schemas/PublicResearchSession'}}}}}
    responses.update({str(code):{'description':text,'content':{'application/json':{'schema':{'$ref':'#/components/schemas/PublicStartError'}}}} for code,text in ((400,'Invalid request'),(401,'Invalid grant'),
        (403,'Consent/game/gate denied'),(409,'Request/context conflict'),(413,'Size limit'),
        (429,'Bounded admission exhausted'),(503,'Not ready or dependency changed'))})
    post={'description':'Existing independent AI research grant and workload mTLS required. No selected/private authority.',
        'security':[{'coreMTLS':[]}],
        'requestBody':{'required':True,'content':{'application/json':{'schema':request}}},'responses':responses}
    return {'openapi':'3.1.0','info':{'title':'QuestLog public-only research admission','version':VERSION},
        'servers':[{'url':'https://questlog.casual-heroes.com'}],
        'paths':{ROOT+'public-start/':{'post':post},ROOT+'public-manifest/':{'get':{'security':[{'coreMTLS':[]}],
            'responses':{'200':{'description':'Capability discovery, including enabled=false before compatible rollout.',
                'content':{'application/json':{'schema':{'$ref':'#/components/schemas/PublicStartManifest'}}}}}}},
            ROOT+'public-openapi/':{'get':{'security':[{'coreMTLS':[]}],
                'responses':{'200':{'description':'This versioned OpenAPI document.'}}}}},
        'components':{'schemas':schemas,'securitySchemes':{'coreMTLS':{'type':'mutualTLS'}}},
        'x-public-only':{'initial_status':'active','mode':'public','resources':[],
            'approval_basis':'existing_ai_research_consent_and_requested_public_lookup',
            'legacy_session_request_unchanged':True,'private_browser_review_required':True}}
