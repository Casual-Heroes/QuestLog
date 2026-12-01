"""Additive native game-data contract; activation is verified by discovery."""
from .protocol import GAME_READ_SCOPE, GAME_ANALYZE_SCOPE, SCOPES
from app.corvus_gateway.game_services import CALCULATIONS, MAX_BYTES


def document():
    paths = {}
    root = '/api/v1/alfador-tracker/games/{game}/'
    def operation(path, method, scope, *, parameters=(), body=None):
        parameters = [{'in': 'path', 'name': 'game', 'required': True,
                       'schema': {'enum': sorted(CALCULATIONS)}}] + list(parameters)
        value = {'security': [{'NativeAccess': []}], 'x-required-scope': scope,
                 'parameters': parameters,
                 'responses': {'200': {'description': 'Versioned native game-owned result; private/no-store.'},
                               '400': {'description': 'Invalid input.'},
                               '401': {'description': 'Wrong audience, expired or revoked grant.'},
                               '403': {'description': 'Missing explicit scope or hub access.'},
                               '404': {'description': 'Unavailable or unauthorized object; no enumeration.'},
                               '413': {'description': 'Request/result too large; narrow selection.'},
                               '422': {'description': 'Operation unsupported for this game.'},
                               '429': {'description': 'Rate limited.'},
                               '503': {'description': 'Adapter/data unavailable.'}}}
        if body:
            value['requestBody'] = {'required': True, 'content': {'application/json': {'schema': body}}}
            value['x-maximum-request-bytes'] = MAX_BYTES
        paths[root + path] = {method: value}
    page = [{'in': 'query', 'name': name, 'schema': schema} for name, schema in (
        ('q', {'type': 'string', 'maxLength': 100}), ('category', {'type': 'string', 'maxLength': 100}),
        ('limit', {'type': 'integer', 'minimum': 1, 'maximum': 50, 'default': 25}),
        ('offset', {'type': 'integer', 'minimum': 0, 'maximum': 1000000, 'default': 0}))]
    operation('manifest/', 'get', GAME_READ_SCOPE)
    operation('calculations/{operation}/contract/','get',GAME_READ_SCOPE,parameters=[
        {'in':'path','name':'operation','required':True,'schema':{'type':'string','enum':sorted({op for ops in CALCULATIONS.values() for op in ops})}}])
    from app.corvus_gateway.owned_games import SOURCES
    kind={'in':'path','name':'kind','required':True,'schema':{'type':'string','enum':sorted(SOURCES)}}
    for suffix in ('','{public_id}/','{public_id}/data/'):
        operation('owned/{kind}/'+suffix,'get',GAME_READ_SCOPE,parameters=[kind,
            *([{'in':'path','name':'public_id','required':True,'schema':{'type':'string','pattern':'^[A-Za-z0-9_-]{22,80}$'}}] if suffix else []),
            *([{'in':'query','name':'field','schema':{'type':'string','maxLength':300}}] if suffix.endswith('data/') else []),
            *[p for p in page if p['name'] in {'limit','offset'}]])
        paths[root+'owned/{kind}/'+suffix]['get']['x-additional-required-scopes-by-kind']={
            k:[SCOPES[1] if k=='builds' else SCOPES[2] if k in {'journeys','legacy_journeys'} else SCOPES[0]] for k in SOURCES}
    operation('owned/journeys/{public_id}/progress/{section}/','get',GAME_READ_SCOPE,parameters=[
        {'in':'path','name':'public_id','required':True,'schema':{'type':'string','pattern':'^[A-Za-z0-9_-]{22,80}$'}},
        {'in':'path','name':'section','required':True,'schema':{'enum':['bosses','items','deaths','objectives']}},
        {'in':'query','name':'field','schema':{'type':'string','maxLength':300}},
        *[p for p in page if p['name'] in {'limit','offset'}]])
    paths[root+'owned/journeys/{public_id}/progress/{section}/']['get']['x-additional-required-scope']=SCOPES[2]
    from app.corvus_gateway.game_utilities import OPERATIONS,INPUTS
    operation('utilities/{operation}/','get',GAME_READ_SCOPE,parameters=[
        {'in':'path','name':'operation','required':True,'schema':{'type':'string','enum':sorted({v for values in OPERATIONS.values() for v in values})}},
        *[{'in':'query','name':key,'schema':{'type':'string','maxLength':100}}
          for key in sorted({v for values in INPUTS.values() for v in values})],
        {'in':'query','name':'field','schema':{'type':'string','maxLength':300}},
        *[p for p in page if p['name'] in {'limit','offset'}]])
    for name in ('records/', 'search/'):
        operation(name, 'get', GAME_READ_SCOPE, parameters=page)
    operation('domains/{category}/', 'get', GAME_READ_SCOPE, parameters=[
        {'in': 'path', 'name': 'category', 'required': True, 'schema': {'type': 'string'}},
        *[p for p in page if p['name'] != 'category']])
    record_id = {'in': 'path', 'name': 'record_id', 'required': True, 'schema': {'type': 'string', 'maxLength': 1024}}
    operation('records/{record_id}/', 'get', GAME_READ_SCOPE, parameters=[record_id])
    operation('records/{record_id}/data/', 'get', GAME_READ_SCOPE, parameters=[record_id,
        {'in': 'query', 'name': 'field', 'schema': {'type': 'string', 'maxLength': 300}},
        *[p for p in page if p['name'] in {'limit', 'offset'}]])
    operation('calculations/{operation}/', 'post', GAME_ANALYZE_SCOPE, parameters=[
        {'in': 'path', 'name': 'operation', 'required': True,
         'schema': {'enum': sorted({op for ops in CALCULATIONS.values() for op in ops})}}], body={
            'oneOf': [
                {'type': 'object', 'additionalProperties': False, 'required': ['snapshot'],
                 'properties': {'snapshot': {'type': 'object', 'description': 'Native game-specific state, never a saved resource selector.'},
                                'options': {'type': 'object'}}},
                {'type': 'object', 'additionalProperties': False, 'required': ['snapshots'],
                 'properties': {'snapshots': {'type': 'array', 'minItems': 2, 'maxItems': 4, 'items': {'type': 'object'}},
                                'options': {'type': 'object'}}}]})
    operation('intelligence/{operation}/', 'post', GAME_ANALYZE_SCOPE, parameters=[
        {'in': 'path', 'name': 'operation', 'required': True,
         'schema': {'enum': ['boss-walls', 'run-compare', 'trends', 'play-sessions', 'session-compare']}}], body={
            'oneOf': [
                {'type': 'object', 'additionalProperties': False, 'required': ['journey_id'],
                 'properties': {'journey_id': {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{22,80}$'},
                                'limit': {'type': 'integer', 'minimum': 1, 'maximum': 50},
                                'offset': {'type': 'integer', 'minimum': 0, 'maximum': 1000000}}},
                {'type': 'object', 'additionalProperties': False, 'required': ['journey_id', 'left_session_id', 'right_session_id'],
                 'properties': {'journey_id': {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{22,80}$'},
                                'left_session_id': {'type': 'string', 'maxLength': 80},
                                'right_session_id': {'type': 'string', 'maxLength': 80}}},
                {'type': 'object', 'additionalProperties': False, 'required': ['left_journey_id', 'right_journey_id'],
                 'properties': {key: {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{22,80}$'} for key in ('left_journey_id', 'right_journey_id')}},
                {'type': 'object', 'additionalProperties': False,
                 'properties': {'window': {'type': 'integer', 'minimum': 2, 'maximum': 20}}}]})
    paths[root + 'intelligence/{operation}/']['post']['x-additional-required-scope'] = SCOPES[2]
    operation('owned/builds/{public_id}/calculations/{operation}/','post',GAME_ANALYZE_SCOPE,parameters=[
        {'in':'path','name':'public_id','required':True,'schema':{'type':'string','pattern':'^[A-Za-z0-9_-]{22,80}$'}},
        {'in':'path','name':'operation','required':True,'schema':{'type':'string'}}],body={
            'type':'object','additionalProperties':False,'properties':{'options':{'type':'object'},'projection':{'type':'object'}}})
    paths[root+'owned/builds/{public_id}/calculations/{operation}/']['post']['x-additional-required-scope']=SCOPES[1]
    projection={'type':'object','additionalProperties':False,'properties':{
        'field':{'type':'string','maxLength':300},'limit':{'type':'integer','minimum':1,'maximum':50},
        'offset':{'type':'integer','minimum':0,'maximum':1000000}}}
    for branch in paths[root+'calculations/{operation}/']['post']['requestBody']['content']['application/json']['schema']['oneOf']:
        branch['properties']['projection']=projection
    schemas={
        'GameRecord':{'type':'object','required':['schema','game','record'],'properties':{
            'schema':{'const':'questlog.game-record.v1'},'game':{'type':'string'},'record':{'type':'object'}}},
        'GameRecords':{'type':'object','required':['schema','game','results','has_more','next_offset'],'properties':{
            'schema':{'const':'questlog.game-records.v1'},'game':{'type':'string'},
            'results':{'type':'array','items':{'type':'object'}},'has_more':{'type':'boolean'},'next_offset':{'type':['integer','null']}}},
        'FieldPage':{'type':'object','required':['schema','data','field','shape','total','next_offset','truncated'],
            'properties':{'schema':{'type':'string'},'data':{},'field':{'type':'string'},
                'shape':{'enum':['object','array','scalar']},'total':{'type':'integer','minimum':0},
                'next_offset':{'type':['integer','null']},'truncated':{'const':False}}},
        'OwnedGameRecord':{'type':'object','required':['schema','game','kind','id','data','read_only','read_revision'],
            'properties':{'schema':{'const':'questlog.owned-game-record.v1'},'game':{'type':'string'},'kind':{'type':'string'},
                'id':{'type':'string','pattern':'^[A-Za-z0-9_-]{22,80}$'},'data':{'type':'object'},
                'read_only':{'const':True},'read_revision':{'type':'string','pattern':'^[a-f0-9]{64}$'}}},
        'OwnedGamePage':{'type':'object','required':['schema','game','kind','results','next_offset','projection'],
            'properties':{'schema':{'const':'questlog.owned-game-records.v1'},'game':{'type':'string'},'kind':{'type':'string'},
                'projection':{'enum':['detail','summary_use_detail_for_full_state']},
                'results':{'type':'array','items':{'$ref':'#/components/schemas/OwnedGameRecord'}},
                'next_offset':{'type':['integer','null']}}},
        'Calculation':{'type':'object','required':['schema','game','operation','persistent','result'],
            'properties':{'schema':{'const':'questlog.game-calculation.v1'},'game':{'type':'string'},
                'operation':{'type':'string'},'persistent':{'const':False},'result':{'type':'object'}}},
        'CalculationCompare':{'type':'object','required':['schema','game','operation','results','universal_winner'],
            'properties':{'schema':{'const':'questlog.game-calculation-compare.v1'},'game':{'type':'string'},
                'operation':{'type':'string'},'universal_winner':{'type':'null'},
                'results':{'type':'array','minItems':2,'maxItems':4,'items':{'$ref':'#/components/schemas/Calculation'}}}},
    }
    for path,methods in paths.items():
        for op in methods.values():
            op['parameters'].extend({'in': 'header', 'name': name, 'required': True, 'schema': schema}
                for name, schema in [('X-App-Version', {'type': 'string'}), ('X-QuestLog-Protocol', {'const': '1'})])
            response_schema=None
            if path.endswith(('data/','utilities/{operation}/')):response_schema={'$ref':'#/components/schemas/FieldPage'}
            elif '/owned/{kind}/' in path:response_schema={'$ref':'#/components/schemas/OwnedGamePage'}
            elif path.endswith(('records/','search/','domains/{category}/')):response_schema={'$ref':'#/components/schemas/GameRecords'}
            elif path.endswith('records/{record_id}/'):response_schema={'$ref':'#/components/schemas/GameRecord'}
            elif path.endswith('calculations/{operation}/'):response_schema={'oneOf':[{'$ref':'#/components/schemas/'+name} for name in ('Calculation','CalculationCompare','FieldPage')]}
            if response_schema:op['responses']['200']['content']={'application/json':{'schema':response_schema}}
    from app.corvus_gateway.openapi_discovery import paths as discovery_paths
    paths.update(discovery_paths('/api/v1/alfador-tracker/',GAME_READ_SCOPE,'NativeAccess',native=True))
    return {'openapi': '3.1.0', 'info': {'title': 'QuestLog native game-data extension', 'version': '1.0.0',
            'description': 'Implemented source contract; live availability and separately registered scopes must be verified. No Core credentials or writes. Existing independent editor contract is unchanged.'},
            'servers': [{'url': 'https://questlog.casual-heroes.com'}], 'paths': paths,
            'x-game-calculations':{game:list(ops) for game,ops in CALCULATIONS.items()},
            'x-game-utilities':{game:list(ops) for game,ops in OPERATIONS.items()},
            'x-game-owned-resources':{game:[kind for kind,sources in SOURCES.items() if game in sources] for game in CALCULATIONS},
            'components': {'securitySchemes': {'NativeAccess': {'type': 'http', 'scheme': 'bearer'}},'schemas':schemas}}
