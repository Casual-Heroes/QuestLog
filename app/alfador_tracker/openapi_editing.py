"""Deterministic additive OpenAPI contract for the manual build editor."""
from copy import deepcopy
from .protocol import SCOPES, BUILD_WRITE_SCOPE, JOURNEY_LIFECYCLE_SCOPE, GAME_READ_SCOPE, GAME_ANALYZE_SCOPE
# This historical 1.1 -> 1.3 generator must not silently acquire newer contract
# scopes. Enrollment/gameplay publish their own additive consent schemas.
ALLOWED_SCOPES=(*SCOPES,BUILD_WRITE_SCOPE,JOURNEY_LIFECYCLE_SCOPE,GAME_READ_SCOPE,GAME_ANALYZE_SCOPE)
from .reads import STATS,SLOTS


def extend(original):
    spec=deepcopy(original);schemas=spec['components']['schemas']
    spec['info']['version']='1.1.0'
    spec['info']['description']='Independent native Tracker PKCE/device API. Existing read-only grants remain read-only. Manual existing-build editing requires separately registered, freshly consented tracker:builds:write. No Core/AI credential, create/delete/publish or Journey writes. Operator activation and live verification are separate.'
    schemas['Scope']['enum']=list(ALLOWED_SCOPES)
    schemas['Item']['properties'].pop('icon_url',None)
    schemas['Metadata']['properties'].pop('build_editor',None)
    icon_schema={'type':['string','null'],'maxLength':512,'description':'Allowlisted same-origin staged asset path, or null; never fetch arbitrary remote URLs.'}
    # Preserve existing v1 read/manifest shapes, even for strict old clients.
    from itertools import combinations
    scope_values=[' '.join(group) for size in range(1,len(ALLOWED_SCOPES)+1) for group in combinations(ALLOWED_SCOPES,size)
                  if (BUILD_WRITE_SCOPE not in group or 'tracker:builds:read' in group)
                  and (JOURNEY_LIFECYCLE_SCOPE not in group or 'tracker:journeys:read' in group)]
    def upgrade_scope_enums(node):
        if isinstance(node,dict):
            if node.get('name')=='scope' and 'enum' in node.get('schema',{}):node['schema']['enum']=scope_values
            field=node.get('properties',{}).get('scope')
            if isinstance(field,dict) and 'enum' in field:field['enum']=([''] if '' in field['enum'] else [])+scope_values
            for value in node.values():upgrade_scope_enums(value)
        elif isinstance(node,list):
            for value in node:upgrade_scope_enums(value)
    upgrade_scope_enums(spec)
    optional_int={'type':['integer','null'],'minimum':1}
    optional_name={'type':['string','null'],'maxLength':200}
    properties={
        'name':{'type':'string','minLength':1,'maxLength':200},'description':{'type':'string','maxLength':1000},
        'class_id':optional_int,'total_level':{'type':'integer','minimum':1,'maximum':713},
        'level_override_enabled':{'type':'boolean'},'playstyle_tag':{'enum':['pve','pvp','boss_rush','challenge','beginner']},
        'spells':{'type':'array','maxItems':20,'uniqueItems':True,'items':{'type':'integer','minimum':1}},
        'spirit_ash_name':optional_name,'spirit_ash_upgrade':{'type':'integer','minimum':0,'maximum':10},
        'tear_1_name':optional_name,'tear_2_name':optional_name,'scadutree_level':{'type':'integer','minimum':0,'maximum':20},
        'weapon_upgrade_levels':{'type':'object','additionalProperties':False,'properties':{
            slot:{'type':'integer','minimum':0,'maximum':25} for slot in SLOTS}},
        **{key:{'type':'integer','minimum':1,'maximum':99} for key in STATS},
        **{slot+'_weapon_id':optional_int for slot in SLOTS},
        **{slot+suffix:optional_name for slot in SLOTS for suffix in ('_aow_name','_affinity')},
        **{field:optional_int for field in ('helm_id','chest_id','gauntlet_id','leg_id',*(f'talisman_{i}_id' for i in range(1,5)))},
    }
    def obj(props):return {'type':'object','additionalProperties':False,'properties':props,'required':list(props)}
    schemas['EditorER']=obj(deepcopy(properties))
    err=deepcopy(properties);err['total_level']['maximum']=200
    err.update({'fortune_name':optional_name,'minor_fortune_name':optional_name,
        'curio_selections':{'type':'object','maxProperties':50,'additionalProperties':{
            'type':'object','additionalProperties':False,'required':['effectIndex','active'],
            'properties':{'effectIndex':{'type':'integer','minimum':0,'maximum':15},'active':{'type':'boolean'},'collapsed':{'type':'boolean'}}}},
        'rune_inventory':{'type':'array','maxItems':100,'items':{
            'type':'object','additionalProperties':False,'required':['name','copies'],
            'properties':{'name':{'type':'string','maxLength':200},'copies':{'type':'integer','minimum':0,'maximum':100},
                          'category':{'type':'string'},'effect':{'type':'string'},'max_copies':{'type':'integer'}}}},
        **{slot+'_enkindle_affix':optional_name for slot in SLOTS},
        **{slot+'_enkindle_rarity':{'enum':[None,'common','rare','legendary']} for slot in SLOTS}})
    schemas['EditorERR']=obj(err)
    schemas['CatalogItem']=obj({'id':{'type':'string'},'selection_value':{'type':['integer','string']},
        'name':{'type':'string'},'category':{'type':'string'},'slot':{'type':['string','null']},
        'icon_url':icon_schema,'details':{'type':'object'}})
    schemas['HydratedEditorItem']=obj({'field':{'type':'string'},'resolution':{'enum':['resolved','unresolved','named']},
        'item':{'anyOf':[{'$ref':'#/components/schemas/CatalogItem'},{'type':'null'},
            obj({'name':{'type':'string'},'icon_url':icon_schema})]}})
    schemas['BuildEditor']=obj({'schema':{'const':'questlog.alfador-tracker.build-editor.v1'},
        'id':{'$ref':'#/components/schemas/ResourceId'},'game':{'enum':['elden_ring','err']},
        'game_data_version':{'type':'string'},'revision':{'$ref':'#/components/schemas/Revision'},
        'build':{'oneOf':[{'$ref':'#/components/schemas/EditorER'},{'$ref':'#/components/schemas/EditorERR'}]},
        'items':{'type':'array','items':{'$ref':'#/components/schemas/HydratedEditorItem'}},
        'warnings':{'type':'array','items':{'type':'string'}},'read_only':obj({'is_public':{'type':'boolean'}}),
        'updated_at':{'type':['string','null'],'format':'date-time'}})
    # Response adds history_version without violating the strict base object.
    schemas['BuildSaveResult']=deepcopy(schemas['BuildEditor'])
    schemas['BuildSaveResult']['properties']['history_version']={'type':'integer','minimum':1}
    schemas['BuildSaveResult']['required'].append('history_version')
    schemas['BuildSaveRequest']=obj({'game':{'enum':['elden_ring','err']},'expected_revision':{'$ref':'#/components/schemas/Revision'},
        'build':{'oneOf':[{'$ref':'#/components/schemas/EditorER'},{'$ref':'#/components/schemas/EditorERR'}]}})
    schemas['TrackerCatalog']=obj({'schema':{'const':'questlog.alfador-tracker.catalog.v1'},'game':{'enum':['elden_ring','err']},
        'category':{'type':'string'},'game_data_version':{'type':'string'},'items':{'type':'array','maxItems':50,'items':{'$ref':'#/components/schemas/CatalogItem'}},
        'limit':{'type':'integer'},'offset':{'type':'integer'},'total':{'type':'integer'},'next_offset':{'type':['integer','null']}})
    schemas['EditorMetadata']={'type':'object','additionalProperties':False,'properties':{
        'schema':{'const':'questlog.alfador-tracker.editor-manifest.v1'},'enabled':{'type':'boolean'},
        'read_scope':{'const':'tracker:builds:read'},'write_scope':{'const':BUILD_WRITE_SCOPE},
        'write_scope_registered':{'type':'boolean'},'editor_url_template':{'type':'string'},'save_url_template':{'type':'string'},
        'catalog_url':{'type':'string'},'maximum_save_bytes':{'const':65536},'requires_new_explicit_consent':{'const':True},
        'create_delete_publish_journey_writes':{'const':False}}}
    schemas['EditorMetadata']['required']=list(schemas['EditorMetadata']['properties'])
    schemas['Consent']['properties']['approve_build_write']={'enum':['yes'],'description':'Unchecked by default. Omitting it strips write from the human-approved scope subset.'}
    def operation(name,scope,response):
        return {'operationId':name,'security':[{'TrackerBearer':[]}],'x-required-scope':scope,
            'parameters':[{'in':'header','name':'X-App-Version','required':True,'schema':{'type':'string'}},
                          {'in':'header','name':'X-QuestLog-Protocol','required':True,'schema':{'const':'1'}}],
            'responses':{'200':{'description':'Owner-bound, no-store response.','content':{'application/json':{'schema':{'$ref':'#/components/schemas/'+response}}}},
                **{str(code):{'description':desc,'content':{'application/json':{'schema':{'$ref':'#/components/schemas/Error'}}}} for code,desc in (
                    (400,'Invalid/unknown/duplicate request fields.'),(401,'Invalid, expired, revoked, wrong-client or Core credential.'),
                    (403,'Scope not approved or policy disabled.'),(404,'Missing and foreign resource are indistinguishable.'),
                    (409,'Revision/game/name conflict; no newer edits overwritten.'),(413,'Body size exceeded.'),
                    (415,'Unsupported content type.'),(422,'Invalid build or item/slot/affinity compatibility.'),
                    (426,'Unsupported application or protocol version.'),(429,'Rate limit.'),(503,'Unavailable; transaction rolled back.'))}}}
    path={'in':'path','name':'build_id','required':True,'schema':{'$ref':'#/components/schemas/ResourceId'}}
    read=operation('trackerBuildEditor','tracker:builds:read','BuildEditor');read['parameters'].append(path)
    save=operation('trackerBuildSave',BUILD_WRITE_SCOPE,'BuildSaveResult');save['parameters'].append(path)
    save['requestBody']={'required':True,'content':{'application/json':{'schema':{'$ref':'#/components/schemas/BuildSaveRequest'}}}}
    save['x-maximum-body-bytes']=65536
    save['description']='Manual existing-build replacement. Require exact revision; ownership and game checked under row lock. Preserve visibility and record history atomically. No create/delete/publish or Journey mutation; final credential recheck before commit.'
    catalog=operation('trackerBuildCatalog','tracker:builds:read','TrackerCatalog')
    from .editing import CATEGORIES
    catalog['parameters'] += [{'in':'query','name':name,'required':name in ('game','category'),'schema':schema}
        for name,schema in {'game':{'enum':['elden_ring','err']},'category':{'enum':list(CATEGORIES)},
            'q':{'type':'string','maxLength':100},'slot':{'enum':['helm','chest','gauntlet','leg',*SLOTS]},
            'limit':{'type':'integer','minimum':1,'maximum':50,'default':25},'offset':{'type':'integer','minimum':0,'maximum':10000,'default':0}}.items()]
    spec['paths']['/api/v1/alfador-tracker/me/builds/{build_id}/editor/']={'get':read}
    spec['paths']['/api/v1/alfador-tracker/me/builds/{build_id}/save/']={'put':save}
    spec['paths']['/api/v1/alfador-tracker/catalog/']={'get':catalog}
    spec['paths']['/api/v1/alfador-tracker/editor-manifest/']={'get':{
        'operationId':'trackerEditorManifest','security':[],'responses':{'200':{'description':'Additive public editor discovery; original manifest shape remains unchanged.',
            'content':{'application/json':{'schema':{'$ref':'#/components/schemas/EditorMetadata'}}}}}}}
    spec['x-authorization-scopes']=list(ALLOWED_SCOPES)
    spec['x-editor-maximum-body-bytes']=65536
    spec['x-privacy-notes']=[note for note in spec['x-privacy-notes'] if note!='No game database writes are exposed.']
    note='Only explicitly consented manual updates to existing owned ER/ERR builds are exposed; no AI/Core, publishing, deletion or Journey writes.'
    if note not in spec['x-privacy-notes']:spec['x-privacy-notes'].append(note)
    from .openapi_journeys import extend as extend_journeys
    return extend_journeys(spec)
