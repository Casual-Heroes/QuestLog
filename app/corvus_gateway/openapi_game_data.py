"""Same data/calculation shapes, independently authenticated Core transport."""
from copy import deepcopy
from .auth import CORVUS_READ_SCOPE,CORVUS_CALCULATE_SCOPE


def document():
    from app.alfador_tracker.openapi_game_data import document as native_document
    from app.alfador_tracker.protocol import GAME_READ_SCOPE,GAME_ANALYZE_SCOPE
    spec=deepcopy(native_document())
    spec['info']={'title':'QuestLog Core all-game read and calculation API','version':'1.0.0',
        'description':'Owner-bound Corvus transport. Non-persistent POST calculations; no Desktop/legacy credentials or writes.'}
    paths={}
    for path,methods in spec['paths'].items():
        if '/discovery/' in path:continue
        path=path.replace('/api/v1/alfador-tracker/','/api/v1/corvus/').replace('{public_id}','{identity}')
        for value in methods.values():
            # Legacy pagination edits must not mutate shared native parameters.
            value['parameters'] = deepcopy(value.get('parameters', []))
            value['security']=[{'CorvusBearer':[]}]
            value['x-required-scope']=CORVUS_CALCULATE_SCOPE if value['x-required-scope']==GAME_ANALYZE_SCOPE else CORVUS_READ_SCOPE
            value.pop('x-additional-required-scope',None)
            value.pop('x-additional-required-scopes-by-kind',None)
            if '/owned/builds/' in path and '/calculations/' in path:value['x-additional-required-scope']=CORVUS_READ_SCOPE
            value['parameters']=[p for p in value['parameters'] if p['in']!='header']
            for p in value['parameters']:
                if p['name']=='public_id':p.update(name='identity',schema={'type':'integer','minimum':1})
            body=value.get('requestBody',{}).get('content',{}).get('application/json',{}).get('schema',{})
            if '/intelligence/' in path:
                for branch in body.get('oneOf',[]):
                    for key in ('journey_id','left_journey_id','right_journey_id'):
                        if key in branch.get('properties',{}):branch['properties'][key]={'type':'integer','minimum':1}
        paths[path]=methods
    spec['paths']=paths
    from .openapi_discovery import paths as discovery_paths
    paths.update(discovery_paths('/api/v1/corvus/',CORVUS_READ_SCOPE,'CorvusBearer',steam=True))
    spec['components']['securitySchemes']={'CorvusBearer':{'type':'http','scheme':'bearer'}}
    spec['components']['schemas']['OwnedGameRecord']['properties']['id']={'type':'integer','minimum':1}
    # Existing Core catalog URLs keep their original envelopes and pagination.
    # Do not publish native schemas for these backward-compatible routes.
    spec['components']['schemas']['LegacyGameRecords']={'type':'object',
        'required':['schema_version','game','results'],'properties':{
            'schema_version':{'const':'questlog.corvus.v1'},'game':{'type':'string'},
            'results':{'type':'array','items':{'type':'object'}},'page':{'type':'object'}}}
    spec['components']['schemas']['LegacyGameRecord']={'type':'object',
        'required':['schema_version','game','record'],'properties':{
            'schema_version':{'const':'questlog.corvus.v1'},'game':{'type':'string'},'record':{'type':'object'}}}
    for path,methods in paths.items():
        if path.endswith(('records/','search/','records/{record_id}/')):
            name='LegacyGameRecord' if path.endswith('records/{record_id}/') else 'LegacyGameRecords'
            op=methods['get']
            op['responses']['200']['content']={'application/json':{'schema':{'$ref':'#/components/schemas/'+name}}}
            for parameter in op['parameters']:
                if parameter['name']=='limit':parameter['schema'].update(maximum=200 if path.endswith('search/') else 250,default=100)
            if path.endswith('search/'):op['parameters']=[p for p in op['parameters'] if p['name']!='offset']
    return spec
