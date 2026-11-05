"""Additive explicit legacy repair API; no relaxed editor schema."""
from copy import deepcopy


def extend(spec):
    spec=deepcopy(spec);schemas=spec['components']['schemas']
    spec['info']['version']='1.3.0'
    spec['info']['description']+=' Missing legacy Curio selections require an explicit preview and human Save; no automatic effect defaults.'
    def obj(props,optional=()):
        return {'type':'object','additionalProperties':False,'properties':props,'required':[k for k in props if k not in optional]}
    ref=lambda name:{'$ref':'#/components/schemas/'+name}
    revision={'type':'string','pattern':'^[a-f0-9]{64}$'}
    schemas['RepairChoice']=obj({'index':{'type':'integer','minimum':0,'maximum':15},
        'name':{'type':'string','maxLength':200},'description':{'type':'string','maxLength':4000}})
    schemas['RepairIssue']=obj({'curio':{'type':'string','maxLength':200},'missing_field':{'const':'effectIndex'},
        'choices':{'type':'array','minItems':1,'maxItems':16,'items':ref('RepairChoice')}})
    schemas['BuildRepair']=obj({'schema':{'const':'questlog.alfador-tracker.build-repair.v1'},'id':ref('ResourceId'),
        'game':{'const':'err'},'game_data_version':{'type':'string'},'revision':revision,
        'status':{'enum':['repair_required','not_required']},'issues':{'type':'array','maxItems':50,'items':ref('RepairIssue')},
        'repair_url':{'type':'string','pattern':'^/alfador-tracker/build-repair/[A-Za-z0-9_-]{22,80}/$'},
        'automatic_changes':{'const':False}})
    selections={'type':'object','minProperties':1,'maxProperties':50,'additionalProperties':{'type':'integer','minimum':0,'maximum':15}}
    common={'game':{'const':'err'},'expected_revision':revision,'selections':selections}
    schemas['RepairPreviewRequest']=obj({'action':{'const':'preview'},**common})
    schemas['RepairSaveRequest']=obj({'action':{'const':'save'},**common,
        'preview_token':{'type':'string','maxLength':12000,'description':'Signed short-lived preview, not an authentication credential. Never log it or place it in a URL.'}})
    schemas['RepairChange']=obj({'curio':{'type':'string'},'field':{'const':'effectIndex'},
        'previously_present':{'const':False},'selected_index':{'type':'integer','minimum':0,'maximum':15},
        'description':{'type':'string','maxLength':4000}})
    changes={'type':'array','minItems':1,'maxItems':50,'items':ref('RepairChange')}
    schemas['RepairPreview']=obj({'schema':{'const':'questlog.alfador-tracker.build-repair-preview.v1'},'id':ref('ResourceId'),
        'game':{'const':'err'},'revision':revision,'changes':changes,'preview_token':{'type':'string','maxLength':12000},
        'expires_in':{'const':300},'saved':{'const':False}})
    schemas['RepairResult']=obj({'schema':{'const':'questlog.alfador-tracker.build-repair-result.v1'},'id':ref('ResourceId'),
        'game':{'const':'err'},'revision':revision,'history_version':{'type':'integer','minimum':1},'saved':{'const':True},
        'changed_fields':{'const':['curio_selections']},'changes':changes})
    schemas['RepairMetadata']=obj({'schema':{'const':'questlog.alfador-tracker.repair-manifest.v1'},'enabled':{'type':'boolean'},
        'read_scope':{'const':'tracker:builds:read'},'write_scope':{'const':'tracker:builds:write'},'write_scope_registered':{'type':'boolean'},
        'repair_url_template':{'const':'/api/v1/alfador-tracker/me/builds/{id}/repair/'},
        'browser_url_template':{'const':'/alfador-tracker/build-repair/{id}/'},
        'supported_repairs':{'const':['missing_curio_effect_index']},'preview_seconds':{'const':300},'automatic_changes':{'const':False}})
    base=spec['paths']['/api/v1/alfador-tracker/me/builds/{build_id}/editor/']['get']
    get=deepcopy(base);get['operationId']='trackerBuildRepair';get['description']='Read-only explicit repair descriptor. Missing selections are not defaulted. No complete malformed BuildEditor is returned.'
    get['responses']['200']['content']['application/json']['schema']=ref('BuildRepair')
    get['responses']['409']=deepcopy(get['responses']['400'])
    get['responses']['409']['description']='Unsupported legacy shape, unverified choices, or repair not applicable. No changes.'
    post=deepcopy(get);post['operationId']='trackerBuildRepairAction';post['x-required-scope']='tracker:builds:write'
    post['description']='Preview and separate human Save. Existing explicit build-write permission required. Save binds owner, exact resource, raw revision, release and displayed choices, records before/after history, and changes only curio_selections plus updated_at. Final authorization before commit; no guessed index zero.'
    post['x-maximum-body-bytes']=8192
    post['requestBody']={'required':True,'content':{'application/json':{'schema':{'oneOf':[ref('RepairPreviewRequest'),ref('RepairSaveRequest')]}}}}
    post['responses']['200']['content']['application/json']['schema']={'oneOf':[ref('RepairPreview'),ref('RepairResult')]}
    post['responses']['409']['description']='Stale revision, changed release/choices, invalid/expired preview, unsupported legacy shape or replay. No partial save.'
    spec['paths']['/api/v1/alfador-tracker/me/builds/{build_id}/repair/']={'get':get,'post':post}
    spec['paths']['/api/v1/alfador-tracker/repair-manifest/']={'get':{'operationId':'trackerRepairManifest','security':[],
        'responses':{'200':{'description':'Additive repair discovery; does not grant permission.',
            'content':{'application/json':{'schema':ref('RepairMetadata')}}}}}}
    spec['paths']['/alfador-tracker/build-repair/{build_id}/']={
        'get':{'operationId':'trackerBrowserBuildRepair','security':[{'BrowserSession':[]}],
            'description':'Owner-only, no-store HTML effect choice page. No selection prefilled. Does not mutate the build.',
            'parameters':[deepcopy(p) for p in get['parameters'] if p.get('in')=='path'],
            'responses':{'200':{'description':'HTML repair form or already repaired state.'},'302':{'description':'Sign in to QuestLog.'},'404':{'description':'Missing/foreign build.'}}},
        'post':{'operationId':'trackerBrowserBuildRepairAction','security':[{'BrowserSession':[]}],
            'description':'CSRF-protected human preview and separate Save. Build-write policy and verified email are required. Cannot authenticate with a Core or Desktop token.',
            'parameters':[deepcopy(p) for p in get['parameters'] if p.get('in')=='path'],
            'responses':{'200':{'description':'HTML preview or repair result.'},'403':{'description':'Invalid CSRF, unverified email, or build editing disabled.'},'409':{'description':'Stale/expired preview. Nothing saved.'}}}}
    return spec
