"""Closed OpenAPI 3.1 for implemented reference-only mTLS operations."""
from copy import deepcopy
from .contracts import contract,closed,KINDS,record_schema
from .mappings import LEVEL
from .quest_starts import reply_schema


def document():
    from . import broker as b
    integer={'type':'integer','minimum':0}
    stamp=integer
    opaque={'type':'string','pattern':'^[A-Za-z0-9_-]{43}$'}
    digest={'type':'string','pattern':'^[a-f0-9]{64}$'}
    request_key={'type':'string','format':'uuid','pattern':'^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$'}
    device={'type':'string','pattern':'^[A-Za-z0-9._:-]{1,128}$'}
    auth=closed({'token':{'type':'string','pattern':'^[A-Za-z0-9_-]{43,512}$'},'device_id':device,
        'audience':{'const':'alfador.core.ai.v1'}})
    query=list(deepcopy(contract()['request_schemas']).values())
    query[1]['properties']['limit']['maximum']=25
    record=closed({'schema':{'const':'questlog.ffxiv-world-record.v1'},'release':{'type':'string','maxLength':80},
        'game_version':{'type':'string','maxLength':80},'language':{'type':'string','maxLength':24},
        'availability':{'enum':['available','missing']},'kind':{'enum':list(KINDS)},
        'record':{'oneOf':[{'type':'null'},*(record_schema(kind) for kind in KINDS)]},
        'evidence_kind':{'const':'static_reference'},'spoiler_boundary':{'const':'metadata_only_no_personal_story_frontier'},
        'personal_progress':{'type':'null'},'observed_live':{'const':False}})
    search=closed({'release':{'type':'string','maxLength':80},'kind':{'enum':list(KINDS)},'count':integer,
        'limit':{'type':'integer','minimum':1,'maximum':25},'offset':integer,
        'results':{'type':'array','maxItems':25,'items':closed({'row_id':{'type':'integer','minimum':1},
            'name':{'type':['string','null'],'maxLength':512}})},'evidence_kind':{'const':'static_reference'}})
    mapping=closed({'schema':{'const':'questlog.ffxiv-world-mapping.v1'},
        'status':{'enum':['static_candidate','ambiguous','unavailable','unsupported']},'evidence_level':{'const':LEVEL},
        'native_live_mapping_verified':{'const':False},'candidate_count':integer,
        'candidates':{'type':'array','maxItems':25,'items':record},'truncated':{'type':'boolean'},
        'personal_progress':{'type':'null'},'limitation':{'type':'string','maxLength':200}})
    schedule=closed({'availability':{'enum':['unknown','scheduled_start_only']},
        'next_start_utc_milliseconds':{'type':['integer','null'],'minimum':0},
        'currently_spawned':{'type':'null'},'personal_access':{'type':'null'}})
    session=closed({'schema':{'const':'questlog.ffxiv-world-session.v1'},'session_id':opaque,'game':{'const':'ffxiv'},
        'purpose':{'const':'public_world_reference'},'grant_id':opaque,'subject_id':opaque,'device_id':device,
        'release_digest':digest,'status':{'enum':['active','ended','expired']},'expires_at':stamp,
        'calls_remaining':integer,'bytes_remaining':integer})
    reply=closed({'schema':{'const':'questlog.ffxiv-world-reply.v1'},'session_id':opaque,'request_key':request_key,
        'subject_id':opaque,'grant_id':opaque,'device_id':device,'release_digest':digest,'computed_at':stamp,
        'expires_at':stamp,'evidence_kind':{'const':'static_reference'},'native_live_mapping_verified':{'const':False},
        'data':{'oneOf':[record,search,mapping,schedule,reply_schema()]}})
    schemas={'Authorization':auth,'Query':{'oneOf':query},'Session':session,'Reply':reply,
        'Error':closed({'error':{'type':'string','pattern':'^[a-z0-9_]{1,80}$'},'request_id':opaque}),
        'Start':closed({'request_key':request_key,'expected_release':digest}),
        'SessionRequest':closed({'session_id':opaque}),
        'Execute':closed({'session_id':opaque,'request_key':request_key,'release_digest':digest,'query':{'oneOf':query}})}
    release_info=closed({'game':{'const':'ffxiv'},'game_version':{'type':'string','maxLength':80},
        'language':{'type':'string','maxLength':24},'release_digest':digest,'catalog_sha256':digest,'mappings_sha256':digest,
        'source_export_sha256':digest,'mapping_evidence_level':{'const':LEVEL},'native_live_mapping_verified':{'const':False}})
    limits=closed({key:{'const':value} for key,value in {'input_bytes':8192,'reply_bytes':b.MAX_RESULT,
        'session_calls':b.MAX_CALLS,'session_bytes':b.MAX_BYTES,'idle_seconds':b.IDLE,'absolute_seconds':b.ABSOLUTE,
        'execution_seconds':b.WORK_SECONDS,'search_results':25,'concurrent_calls_per_session':1,
        'owner_reads_per_minute':60,'grant_reads_per_minute':60,'reply_ttl_seconds':60}.items()})
    schemas['Manifest']=closed({'schema':{'const':'questlog.ffxiv-world-broker-manifest.v1'},'version':{'const':'1.0.0'},
        'implemented':{'const':True},'schema_installed':{'type':'boolean'},'enabled':{'type':'boolean'},
        'root':{'const':b.ROOT},'openapi_url':{'const':b.ROOT+'openapi/'},
        'authentication':{'const':'existing_dedicated_mtls_and_independent_ai_v3'},'required_scope':{'const':'ai:research'},
        'release':{'oneOf':[{'type':'null'},release_info]},'limits':limits,
        'public_browser_review_required':{'const':False},'private_journal_ingestion':{'const':False},
        'private_resources':{'const':False},'provider_network_calls':{'const':False},
        'enables_other_ffxiv_research':{'const':False},'native_live_mapping_verified':{'const':False},
        'operations':{'type':'array','items':{'enum':list(b.OPERATIONS)},'minItems':len(b.OPERATIONS),'maxItems':len(b.OPERATIONS),'uniqueItems':True}})
    schemas['Envelope']=closed({'authorization':auth,'request':{'type':'object'}})
    paths={}
    for suffix,request,response in (('start','Start','Session'),('status','SessionRequest','Session'),
                                    ('end','SessionRequest','Session'),('execute','Execute','Reply')):
        envelope=closed({'authorization':auth,'request':{'$ref':'#/components/schemas/'+request}})
        responses={'200':{'description':response,'content':{'application/json':{'schema':{'$ref':'#/components/schemas/'+response}}}}}
        for code,label in ((400,'Invalid request'),(401,'Invalid grant'),(403,'Denied'),(404,'Not found'),
                (409,'Conflict or expired reply'),(413,'Bounds exceeded'),(415,'Content type'),(429,'Rate or capacity'),(503,'Unavailable')):
            responses[str(code)]={'description':label,'content':{'application/json':{'schema':{'$ref':'#/components/schemas/Error'}}}}
        paths[b.ROOT+suffix+'/']={'post':{'operationId':'ffxiv_world_'+suffix,'security':[{'mtls':[]}],
            'x-required-scope':'ai:research','requestBody':{'required':True,'content':{'application/json':{'schema':envelope}}},
            'responses':responses}}
    manifest_response={'description':'Capability discovery','content':{'application/json':{'schema':{'$ref':'#/components/schemas/Manifest'}}}}
    paths[b.ROOT+'manifest/']={'get':{'security':[{'mtls':[]}],'responses':{'200':manifest_response}}}
    paths[b.ROOT+'openapi/']={'get':{'security':[{'mtls':[]}],'responses':{'200':{'description':'This OpenAPI contract'}}}}
    return {'openapi':'3.1.0','info':{'title':'QuestLog FFXIV world-reference broker','version':'1.0.0'},
        'servers':[{'url':'https://questlog.casual-heroes.com'}],'paths':paths,
        'components':{'securitySchemes':{'mtls':{'type':'mutualTLS'}},'schemas':schemas}}


def validate(schema,value):
    from jsonschema import Draft202012Validator
    from app.alfador_ai.protocol import Denied
    doc=document()
    if not Draft202012Validator({**doc,'$ref':'#/components/schemas/'+schema}).is_valid(value):raise Denied('invalid_request')
