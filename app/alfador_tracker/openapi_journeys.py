"""Additive lifecycle contract; original read response shapes remain unchanged."""
from copy import deepcopy
from .protocol import JOURNEY_LIFECYCLE_SCOPE


def extend(spec):
    spec=deepcopy(spec)
    spec['info']['version']='1.2.0'
    spec['info']['description']='Independent Tracker PKCE/device API. Existing read-only grants remain read-only. Separate explicit scopes for manual build saves and existing ER/ERR Journey end/reopen. No Core/AI, create/delete/publish/progress/binding writes. Production registration and client integration are separate.'
    schemas=spec['components']['schemas']
    def obj(props):
        return {'type':'object','additionalProperties':False,'properties':props,'required':list(props)}
    schemas['JourneyLifecycle']=obj({
        'schema':{'const':'questlog.alfador-tracker.journey-lifecycle.v1'},
        'id':{'$ref':'#/components/schemas/ResourceId'},'game':{'enum':['elden_ring','err']},
        'status':{'enum':['active','completed']},'revision':{'type':'string','pattern':'^[0-9a-f]{64}$'},
        'ended_at':{'type':['string','null'],'format':'date-time'},
        'allowed_actions':{'type':'array','uniqueItems':True,'maxItems':1,'items':{'enum':['end','reopen']},
            'description':'State-based eligibility, not a grant of authority. Actual granted scope is also required.'},
        'reopen_blocked_reason':{'enum':[None,'finalized_hardcore','leaderboard_submission','tournament_submission']}})
    schemas['JourneyTransition']=obj({
        'action':{'enum':['end','reopen']},'game':{'enum':['elden_ring','err']},
        'expected_revision':{'type':'string','pattern':'^[0-9a-f]{64}$',
            'description':'Revision from GET lifecycle, not from the legacy Journey summary. No blind retries.'}})
    schemas['JourneyMetadata']=obj({
        'schema':{'const':'questlog.alfador-tracker.journey-manifest.v1'},'enabled':{'type':'boolean'},
        'supported_games':{'type':'array','items':{'enum':['elden_ring','err']}},
        'read_scope':{'const':'tracker:journeys:read'},'lifecycle_scope':{'const':JOURNEY_LIFECYCLE_SCOPE},
        'lifecycle_scope_registered':{'type':'boolean'},'lifecycle_url_template':{'type':'string'},
        'actions':{'const':['end','reopen']},'requires_new_explicit_consent':{'const':True},
        'create_delete_progress_or_binding_writes':{'const':False}})
    schemas['Consent']['properties']['approve_journey_lifecycle']={
        'enum':['yes'],'description':'Unchecked by default. Omitting it strips lifecycle scope from consent.'}
    base=spec['paths']['/api/v1/alfador-tracker/me/journeys/{journey_id}/']['get']
    def operation(name,scope):
        value=deepcopy(base);value['operationId']=name;value['x-required-scope']=scope
        value['responses']['200']['content']['application/json']['schema']={'$ref':'#/components/schemas/JourneyLifecycle'}
        value['responses']['409']=deepcopy(value['responses']['400'])
        value['responses']['409']['description']='Stale lifecycle revision, game mismatch or finalized/invalid transition. No changes applied.'
        return value
    get=operation('trackerJourneyLifecycle','tracker:journeys:read')
    get['description']='Owner-bound eligibility and lifecycle revision. Completed and active Journeys are available; deleted ones return 404. Does not change state.'
    post=operation('trackerJourneyTransition',JOURNEY_LIFECYCLE_SCOPE)
    post['description']='Explicit human-confirmed end/reopen only. Lock owned row; reject stale revision; preserve progress and save/build bindings. Final authorization and audit before atomic commit. No create/delete, boss/progress editing or AI/Core access.'
    post['x-maximum-body-bytes']=1024
    post['requestBody']={'required':True,'content':{'application/json':{'schema':{'$ref':'#/components/schemas/JourneyTransition'}}}}
    spec['paths']['/api/v1/alfador-tracker/me/journeys/{journey_id}/lifecycle/']={'get':get,'post':post}
    spec['paths']['/api/v1/alfador-tracker/journey-manifest/']={'get':{
        'operationId':'trackerJourneyManifest','security':[],'responses':{'200':{
            'description':'Public, additive lifecycle discovery; does not authorize actions.',
            'content':{'application/json':{'schema':{'$ref':'#/components/schemas/JourneyMetadata'}}}}}}}
    old='Only explicitly consented manual updates to existing owned ER/ERR builds are exposed; no AI/Core, publishing, deletion or Journey writes.'
    note='Journey lifecycle scope permits only explicitly confirmed End/Reopen on owned ER/ERR Journeys. No AI/Core, create/delete/publish/progress or save/build-binding changes.'
    spec['x-privacy-notes']=[v for v in spec['x-privacy-notes'] if v!=old and v!=note]+[note]
    from .openapi_repair import extend as extend_repair
    return extend_repair(spec)
