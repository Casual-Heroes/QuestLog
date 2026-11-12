"""Closed v3 authorization shapes; never advertises an unimplemented tool broker."""
from copy import deepcopy
from itertools import product

from .protocol import CONSENT_V3, SCOPES_V3, RESEARCH_SCOPE
from .wire import PREFIX, object_schema


def definitions(schemas):
    variants = [' '.join([SCOPES_V3[0]]+[scope for scope, selected in zip(SCOPES_V3[1:], flags) if selected])
        for flags in product((False, True), repeat=3)]
    request = deepcopy(schemas['AuthorizeRequestV2'])
    request['properties']['scope'] = {'type': 'string', 'enum': variants}
    request['properties']['consent_version'] = {'const': CONSENT_V3}
    token = deepcopy(schemas['TokenResponseV2'])
    token['properties']['scope'] = {'type': 'string', 'enum': variants}
    token['properties']['consent_version'] = {'const': CONSENT_V3}
    receipt = deepcopy(schemas['IntrospectionActiveV2'])
    receipt['properties']['schema'] = {'const': 'questlog.alfador-ai.introspection.v3'}
    receipt['properties']['consent_version'] = {'const': CONSENT_V3}
    receipt['properties']['scopes'].update(maxItems=4, items={'enum': list(SCOPES_V3)})
    receipt['properties']['capabilities'] = object_schema({
        'conversation': {'const': True}, 'local_observations': {'type': 'boolean'},
        'steam_activity_read': {'type': 'boolean'}, 'game_research': {'type': 'boolean'},
        'private_context': {'const': False}})
    receipt['required'].append('capabilities')
    # Scope/capability consistency is validated by Core as well as schema.
    capability_rules = []
    for scope, capability in ((SCOPES_V3[1], 'local_observations'),
            (SCOPES_V3[2], 'steam_activity_read'), (RESEARCH_SCOPE, 'game_research')):
        capability_rules.append({'if': {'properties': {'scopes': {'contains': {'const': scope}}}},
            'then': {'properties': {'capabilities': {'properties': {capability: {'const': True}}}}},
            'else': {'properties': {'capabilities': {'properties': {capability: {'const': False}}}}}})
    receipt['allOf'] = [*receipt.get('allOf', []), *deepcopy(capability_rules)]
    activity = deepcopy(schemas['Receipt'])
    activity['properties']['schema'] = {'const': 'questlog.alfador-ai.steam-activity.v2'}
    activity['properties']['consent_version'] = {'const': CONSENT_V3}
    activity['properties']['scopes'].update(maxItems=4, items={'enum': list(SCOPES_V3)})
    activity['properties']['capabilities'] = deepcopy(receipt['properties']['capabilities'])
    activity['required'].append('capabilities')
    activity['allOf'] = [*activity.get('allOf', []), *deepcopy(capability_rules)]
    core_receipt = deepcopy(schemas['CoreConnectionReceiptV2'])
    core_receipt['properties']['schema'] = {'const': 'alfador.ai-connection-receipt.v3'}
    core_receipt['properties']['capabilities']['properties']['game_research'] = {'type': 'boolean'}
    core_receipt['properties']['capabilities']['required'].append('game_research')
    core_receipt['description'] = ('Core-generated connection receipt contract, not generated or signed by Server A. '
        'game_research reflects actual verified scope; selected_questlog_research remains false until a separate '
        'implemented exact-resource session contract is agreed. Never use this receipt as a transferable capability.')
    return {'AuthorizeRequestV3': request, 'TokenResponseV3': token,
        'IntrospectionActiveV3': receipt, 'ActivityReceiptV3': activity, 'CoreConnectionReceiptV3': core_receipt}


def extend(paths, schemas):
    schemas.update(definitions(schemas))
    for path, side, name in (
            ('authorize-request/', 'request', 'AuthorizeRequestV3'),
            ('token/', 'response', 'TokenResponseV3'),
            ('introspect/', 'response', 'IntrospectionActiveV3')):
        op = paths[PREFIX+path]['post']
        schema = (op['requestBody']['content']['application/json']['schema'] if side == 'request'
            else op['responses']['200']['content']['application/json']['schema'])
        schema['oneOf'].append({'$ref': '#/components/schemas/'+name})
    paths[PREFIX+'steam-activity/']['post']['responses']['200']['content']['application/json']['schema'] = {
        'oneOf': [{'$ref': '#/components/schemas/Receipt'}, {'$ref': '#/components/schemas/ActivityReceiptV3'}]}


def document():
    from .wire import document as full_document
    result = full_document()
    result['info'] = {'title': 'Independent AI v3 research authorization', 'version': '1.0.0'}
    result['x-status'] = 'source_candidate_registration_disabled_live_acceptance_pending'
    result['x-required-research-scope'] = RESEARCH_SCOPE
    return result
