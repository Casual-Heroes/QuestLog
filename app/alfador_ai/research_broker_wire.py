"""Closed broker transport; native calculation payloads use their fixed contracts."""
from .wire import object_schema as obj
from .research_broker import ROOT, OPERATIONS


def document():
    from .research_wire import document as authorization_document
    doc = authorization_document()
    schemas = doc['components']['schemas']
    identifier = {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{43}$'}
    digest = {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}
    uuid = {'type': 'string', 'format': 'uuid'}
    integer = {'type': 'integer', 'minimum': 0}
    release = obj({'game': {'type': 'string'}, 'version': {'type': 'string'},
        'data_digest': digest, 'calculator_digest': digest, 'binding_digest': digest})
    resource = obj({'handle': identifier, 'kind': {'type': 'string'}, 'read_revision': digest})
    def ref(name):
        return {'$ref': '#/components/schemas/'+name}
    from app.corvus_gateway.game_services import field_selector_schema
    args = {
        'search': obj({'query': {'type': 'string', 'minLength': 2, 'maxLength': 100},
            'category': {'type': 'string'}, 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 25}, 'offset': integer}, ['query']),
        'record': obj({'record_id': {'type': 'string', 'maxLength': 191}}),
        'record-data': obj({'record_id': {'type': 'string', 'maxLength': 191}, 'field': field_selector_schema(),
            'limit': {'type': 'integer', 'minimum': 1, 'maximum': 25}, 'offset': integer}, ['record_id']),
        'contract': obj({'calculation': {'type': 'string'}}),
        'calculate': obj({'calculation': {'type': 'string'}, 'payload': {'type': 'object',
            'description': 'Exact native schema returned by contract. Native validator remains authoritative; no saved IDs, owner or credential selectors.'}}),
        'selected-record': obj({'handle': identifier, 'field': field_selector_schema(),
            'limit': {'type': 'integer', 'minimum': 1, 'maximum': 25}, 'offset': integer}, ['handle']),
        'selected-progress': obj({'handle': identifier, 'section': {'enum': ['bosses', 'items', 'deaths', 'objectives']},
            'field': field_selector_schema(), 'limit': {'type': 'integer', 'minimum': 1, 'maximum': 25}, 'offset': integer}, ['handle', 'section']),
        'selected-calculate': obj({'handle': identifier, 'calculation': {'type': 'string'},
            'options': {'type': 'object'}, 'projection': {'type': 'object'}}, ['handle', 'calculation']),
        'selected-compare': obj({'handles': {'type': 'array', 'minItems': 2, 'maxItems': 4,
            'uniqueItems': True, 'items': identifier}, 'calculation': {'enum': ['compare', 'boss-compare', 'audit-compare']},
            'options': {'type': 'object'}, 'projection': {'type': 'object'}}, ['handles', 'calculation']),
        }
    args['selected-compare'] = {'oneOf': [obj({'handles': {'type': 'array', 'minItems': 2,
        'maxItems': 2 if calculation == 'audit-compare' else 4, 'uniqueItems': True, 'items': identifier},
        'calculation': {'const': calculation}, 'options': {'type': 'object'}, 'projection': {'type': 'object'}},
        ['handles', 'calculation']) for calculation in ('compare', 'boss-compare', 'audit-compare')]}
    from .ffxiv_research import argument_schemas
    args.update(argument_schemas())
    schemas['ResearchSessionRequest'] = obj({'game': {'type': 'string'}, 'mode': {'enum': ['public', 'selected']}, 'request_key': uuid})
    schemas['ResearchSessionIdentity'] = obj({'session_id': identifier})
    schemas['ResearchExecute'] = {'oneOf': [obj({'session_id': identifier, 'call_key': uuid,
        'operation': {'const': op}, 'arguments': args[op]}) for op in OPERATIONS]}
    schemas['ResearchSession'] = obj({'schema': {'const': 'questlog.ai-research-session.v1'},
        'session_id': identifier, 'grant_id': identifier, 'subject_id': identifier, 'device_id': {'type': 'string'},
        'game': {'type': 'string'}, 'release': release, 'status': {'enum': ['pending', 'active', 'ended', 'denied', 'expired']},
        'mode': {'enum': ['public', 'selected']}, 'review_url': {'type': 'string', 'pattern': '^/alfador-ai/research/[A-Za-z0-9_-]+/$'},
        'absolute_expires_at': integer, 'idle_expires_at': integer, 'resources': {'type': 'array', 'maxItems': 4, 'items': resource},
        'calls_remaining': integer, 'bytes_remaining': integer})
    schemas['ResearchResult'] = obj({'schema': {'const': 'questlog.ai-research-result.v1'}, 'session_id': identifier,
        'grant_id': identifier, 'subject_id': identifier, 'device_id': {'type': 'string'}, 'game': {'type': 'string'},
        'release': release, 'call_key': uuid, 'operation': {'enum': list(OPERATIONS)},
        'resources': {'type': 'array', 'maxItems': 4, 'items': resource}, 'result_digest': digest,
        'data': {}, 'untrusted_data': {'const': True}})
    paths = {}
    for suffix, body, response in (('session-request', 'ResearchSessionRequest', 'ResearchSession'),
            ('session-status', 'ResearchSessionIdentity', 'ResearchSession'),
            ('execute', 'ResearchExecute', 'ResearchResult'), ('end', 'ResearchSessionIdentity', 'ResearchSession')):
        paths[ROOT+suffix+'/'] = {'post': {'operationId': 'aiResearch'+suffix.title().replace('-', ''),
            'security': [{'CoreMutualTLS': []}], 'x-required-scopes': ['ai:conversation', 'ai:research'],
            'requestBody': {'required': True, 'content': {'application/json': {'schema': obj({
                'authorization': ref('IntrospectionRequest'), 'request': ref(body)})}}},
            'responses': {'200': {'description': 'Private no-store, typed untrusted game data',
                'content': {'application/json': {'schema': ref(response)}}},
                **{str(code): {'description': 'Safe denial; no private data on failure',
                    'content': {'application/json': {'schema': ref('Error')}}}
                    for code in (400, 401, 403, 404, 409, 413, 415, 429, 503)}}}}
    doc['paths'] = paths
    doc['info'] = {'title': 'Delegated AI selected-resource research broker', 'version': '1.0.0'}
    doc['x-status'] = 'source_candidate_registration_disabled_live_acceptance_pending'
    return doc
