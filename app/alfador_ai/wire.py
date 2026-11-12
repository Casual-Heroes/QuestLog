"""Exact Server A AI wire contract, independent from Tracker OpenAPI."""
from .protocol import CLIENT, AUDIENCE, ISSUER, CONSENT, SCOPES

PREFIX = '/api/v1/alfador-ai/'


def descriptor(enabled=False, activity_enabled=False, research_enabled=False):
    result = {
        'schema': 'questlog.alfador-ai.manifest.v1', 'version': '1.0.0',
        'enabled': bool(enabled), 'issuer': ISSUER, 'client_id': CLIENT,
        'audience': AUDIENCE, 'consent_version': CONSENT,
        'authorization_request_endpoint': ISSUER + PREFIX + 'authorize-request/',
        'token_endpoint': ISSUER + PREFIX + 'token/',
        'revocation_endpoint': ISSUER + PREFIX + 'revoke/',
        'introspection_endpoint': ISSUER + PREFIX + 'introspect/',
        'openapi_endpoint': ISSUER + PREFIX + 'openapi/',
        'connections_url': ISSUER + '/alfador-ai/connections/',
        'scopes_supported': list(SCOPES) + (['ai:activity:read'] if activity_enabled else []), 'pkce_methods_supported': ['S256'],
        'introspection_authentication': 'mutual_tls_private_terminator',
        'access_token_lifetime_seconds': 600,
        'refresh_idle_lifetime_seconds': 2592000, 'refresh_absolute_lifetime_seconds': 7776000,
        'authorization_lifetime_seconds': 300, 'code_lifetime_seconds': 60,
        'request_maximum_bytes': 4096, 'introspection_response_maximum_bytes': 16384,
        'native_requests_per_minute_per_ip': 30, 'introspection_requests_per_minute_per_workload': 3600,
        'ambiguous_exchange_policy': 'No credential recovery/replay; restart browser authorization. Refresh replay revokes its AI family.',
        'tracker_credentials_accepted': False, 'private_research_supported': False,
        'mutation_supported': False, 'observations_default_enabled': False,
        'enabled_is_not_live_owner_acceptance': True,
        'activity_manifest_endpoint': ISSUER + PREFIX + 'activity-manifest/',
        'consent_versions_supported': [CONSENT] + (['alfador-ai-connect-v2'] if activity_enabled else []),
    }
    if research_enabled:
        result['consent_versions_supported'].append('alfador-ai-connect-v3')
        result['scopes_supported'].append('ai:research')
        result['research_authorization_manifest_endpoint'] = ISSUER + PREFIX + 'research-authorization-manifest/'
    return result


def object_schema(properties, required=None):
    return {'type': 'object', 'additionalProperties': False, 'properties': properties,
            'required': list(properties) if required is None else required}


def document():
    string = {'type': 'string', 'maxLength': 1024}
    token = {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{43,512}$'}
    device = {'type': 'string', 'pattern': '^[A-Za-z0-9._:-]{1,128}$'}
    client = {'type': 'string', 'const': CLIENT}
    scopes = {'type': 'string', 'enum': ['ai:conversation', 'ai:conversation ai:observations']}
    epoch = {'type': 'integer', 'minimum': 0}
    schemas = {
        'AuthorizationRequest': object_schema({
            'client_id': client, 'response_type': {'const': 'code'},
            'redirect_uri': {'type': 'string', 'pattern': '^http://127\\.0\\.0\\.1:[0-9]{4,5}/alfador-ai/callback$', 'maxLength': 200,
                             'description': 'Canonical decimal port 1024..65535 only. Identical URI required at exchange.'},
            'scope': scopes, 'state': {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{43,128}$'},
            'code_challenge': {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{43}$'},
            'code_challenge_method': {'const': 'S256'}, 'device_id': device}),
        'AuthorizationPending': object_schema({'authorization_url': {'type': 'string', 'format': 'uri'}, 'expires_in': {'const': 300}}),
        'CodeExchange': object_schema({'grant_type': {'const': 'authorization_code'}, 'client_id': client,
            'code': token, 'code_verifier': {'type': 'string', 'pattern': '^[A-Za-z0-9._~-]{43,128}$'},
            'state': {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{43,128}$'}, 'redirect_uri': string, 'device_id': device}),
        'Renewal': object_schema({'grant_type': {'const': 'refresh_token'}, 'client_id': client, 'refresh_token': token, 'device_id': device}),
        'Revoke': object_schema({'client_id': client, 'token': token, 'token_type_hint': {'const': 'refresh_token'}, 'device_id': device}),
        'TokenResponse': object_schema({'access_token': token, 'refresh_token': token, 'token_type': {'const': 'Bearer'},
            'expires_in': {'type': 'integer', 'minimum': 1, 'maximum': 600}, 'issued_at': epoch, 'expires_at': epoch, 'scope': scopes,
            'refresh_idle_expires_at': epoch, 'refresh_absolute_expires_at': epoch}),
        'IntrospectionRequest': object_schema({'token': token, 'device_id': device, 'audience': {'const': AUDIENCE}}),
        'IntrospectionActive': object_schema({
            'schema': {'const': 'questlog.alfador-ai.introspection.v1'}, 'active': {'const': True},
            'iss': {'const': ISSUER}, 'aud': {'const': AUDIENCE}, 'client_id': client,
            'subject_id': {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{22,128}$'},
            'grant_id': {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{22,128}$'},
            'device_id': device, 'consent_version': {'const': CONSENT}, 'issued_at': epoch, 'expires_at': epoch,
            'scopes': {'type': 'array', 'uniqueItems': True, 'minItems': 1, 'maxItems': 2,
                       'items': {'enum': list(SCOPES)}, 'contains': {'const': SCOPES[0]}},
            'resources': {'type': 'array', 'maxItems': 0}}),
        'IntrospectionInactive': object_schema({'active': {'const': False}}),
        'Error': object_schema({'error': {'type': 'string', 'maxLength': 64}, 'request_id': token}),
        'Empty': object_schema({}),
    }
    paths = {}
    original_required = list(schemas['AuthorizationRequest']['required'])
    schemas['AuthorizationRequest']['properties']['consent_version'] = {'const': CONSENT}
    schemas['AuthorizationRequest']['required'] = original_required
    for operation, request_schema, response_schema in (
        ('authorize-request', 'AuthorizationRequest', 'AuthorizationPending'),
        ('token', None, 'TokenResponse'), ('revoke', 'Revoke', 'Empty'),
        ('introspect', 'IntrospectionRequest', None),
    ):
        request = {'$ref': '#/components/schemas/' + request_schema} if request_schema else {
            'oneOf': [{'$ref': '#/components/schemas/CodeExchange'}, {'$ref': '#/components/schemas/Renewal'}]}
        response = {'$ref': '#/components/schemas/' + response_schema} if response_schema else {
            'oneOf': [{'$ref': '#/components/schemas/IntrospectionActive'}, {'$ref': '#/components/schemas/IntrospectionInactive'}]}
        paths[PREFIX + operation + '/'] = {'post': {
            'operationId': 'alfador_ai_' + operation.replace('-', '_'),
            'security': [{'CoreMutualTLS': []}] if operation == 'introspect' else [],
            'description': 'No query parameters, cookies, browser Origin or Tracker/Core bearer credentials. JSON only. Private responses are no-store.',
            'requestBody': {'required': True, 'content': {'application/json': {'schema': request}}},
            'responses': {'200': {'description': 'Success', 'content': {'application/json': {'schema': response}}},
                          **{str(code): {'description': description, 'content': {'application/json': {'schema': {'$ref': '#/components/schemas/Error'}}}}
                             for code, description in ((400, 'Malformed request'), (401, 'Invalid or expired grant'), (403, 'Disabled or unauthorized workload'), (405, 'Method not allowed'),
                                 (413, 'Body too large'), (415, 'JSON required'), (429, 'Rate limited'), (503, 'Authority unavailable'))}}}}
    for operation in ('manifest', 'openapi'):
        paths[PREFIX + operation + '/'] = {'get': {'security': [], 'responses': {'200': {'description': 'Credential-free discovery; not activation proof'}}}}
    from .activity_contract import document as activity_document
    extension = activity_document()
    for name, value in extension['components']['schemas'].items():
        if name not in schemas:
            schemas[name] = value
    # Keep v1 definitions unchanged; v2 is an explicit alternate wire shape.
    paths[PREFIX + 'steam-activity/'] = extension['paths'][PREFIX + 'steam-activity/']
    for suffix, schema_names in (('authorize-request/', ['AuthorizationRequest', 'AuthorizeRequestV2']),
                                 ('token/', ['TokenResponse', 'TokenResponseV2'])):
        operation = paths[PREFIX + suffix]['post']
        destination = operation['requestBody']['content']['application/json'] if suffix.startswith('authorize') else operation['responses']['200']['content']['application/json']
        destination['schema'] = {'oneOf': [{'$ref': '#/components/schemas/' + name} for name in schema_names]}
    paths[PREFIX + 'introspect/']['post']['responses']['200']['content']['application/json']['schema']['oneOf'].append(
        {'$ref': '#/components/schemas/IntrospectionActiveV2'})
    paths[PREFIX + 'activity-manifest/'] = {'get': {'security': [], 'responses': {'200': {'description': 'Effective activity issuance gate, not owner acceptance'}}}}
    from .research_wire import extend
    extend(paths, schemas)
    return {'openapi': '3.1.0', 'info': {'title': 'Independent Alfador AI authorization', 'version': '1.2.0'},
            'servers': [{'url': ISSUER}], 'paths': paths,
            'components': {'schemas': schemas, 'securitySchemes': {'CoreMutualTLS': {'type': 'mutualTLS'}}}}


def fixtures():
    """Schema examples only. These IDs are not real owners or grants."""
    return {'schema': 'questlog.alfador-ai.synthetic-fixtures.v1',
        'not_live_evidence': True, 'active': {
            'schema': 'questlog.alfador-ai.introspection.v1', 'active': True, 'iss': ISSUER,
            'aud': AUDIENCE, 'client_id': CLIENT, 'subject_id': 'synthetic_subject_' + 'x' * 16,
            'grant_id': 'synthetic_grant_' + 'y' * 16, 'device_id': 'synthetic-device',
            'consent_version': CONSENT, 'issued_at': 1800000000, 'expires_at': 1800000600,
            'scopes': ['ai:conversation'], 'resources': []}, 'inactive': {'active': False}}
