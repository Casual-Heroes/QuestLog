"""Exact new enrollment-only contract. Does not advertise telemetry routes."""
from copy import deepcopy
import json
from pathlib import Path
import re
from .protocol import ENROLLMENT_SCOPE, SCOPES, ALLOWED_SCOPES, BUILD_WRITE_SCOPE, JOURNEY_LIFECYCLE_SCOPE, GAMEPLAY_SCOPES, PLAY_CONTROL_SCOPE, RECOVERY_SCOPE
from .openapi_status import obj
from .enrollment import ROOT


def scope_schema(empty=False):
    tokens='(?:'+'|'.join(re.escape(value) for value in ALLOWED_SCOPES)+')'
    rules=[]
    dependencies={BUILD_WRITE_SCOPE:[SCOPES[1]],JOURNEY_LIFECYCLE_SCOPE:[SCOPES[2]],
        ENROLLMENT_SCOPE:[SCOPES[2]],RECOVERY_SCOPE:[SCOPES[2]],**{value:[SCOPES[2],*([PLAY_CONTROL_SCOPE] if value!=PLAY_CONTROL_SCOPE else [])] for value in GAMEPLAY_SCOPES}}
    for value, required in dependencies.items():
        rules.append({'if':{'pattern':'(?:^| )'+re.escape(value)+'(?: |$)'},
            'then':{'allOf':[{'pattern':'(?:^| )'+re.escape(item)+'(?: |$)'} for item in required]}})
    result={'type':'string','maxLength':256,'pattern':'^'+tokens+'(?: '+tokens+')*$',
        'not':{'anyOf':[{'pattern':'(?:^| )'+re.escape(value)+'(?: [^ ]+)* '+re.escape(value)+'(?: |$)'} for value in ALLOWED_SCOPES]},
        'allOf':rules}
    return {'anyOf':[{'const':''},result]} if empty else result


def document():
    identity = {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{22,80}$'}
    hex64 = {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}
    game = {'enum': ['elden_ring', 'err']}
    release = obj({'game': game, 'version': {'type': 'string'}, 'sha256': hex64})
    request_body = obj({'journey_id': identity, 'game': game, 'release': release,
        'save_identity': hex64, 'character_identity': {'type': 'string', 'pattern': '^[a-f0-9]{32}$'},
        'save_slot': {'type': 'integer', 'minimum': 0, 'maximum': 9},
        'existing_lock_commitment': hex64, 'character_label': {'type': 'string', 'minLength': 1, 'maxLength': 80},
        'preserve_existing_locks': {'const': True}})
    request_response = obj({'schema': {'const': 'questlog.tracker-enrollment-request.v1'},
        'id': identity, 'journey_id': identity, 'game': game,
        'status': {'enum': ['pending', 'approved', 'denied', 'expired', 'consumed']},
        'kind': {'const': 'owner_confirmed_new_enrollment'}, 'release': release,
        'expires_at': {'type': 'string', 'format': 'date-time'}, 'review_url': {'type': 'string'},
        'approval_permit': {'anyOf': [hex64, {'type': 'null'}]},
        'binding_id': {'anyOf': [identity, {'type': 'null'}]},
        'telemetry_authority': {'const': False}, 'legacy_migration_verified': {'const': False}})
    receipt = obj({'schema': {'const': 'questlog.tracker-enrollment.v1'}, 'id': identity,
        'journey_id': identity, 'game': game, 'revision': hex64, 'release': release,
        'kind': {'const': 'owner_confirmed_new_enrollment'}, 'state': {'const': 'enrolled_no_tracking_authority'},
        'created_at': {'type': 'string', 'format': 'date-time'}, 'legacy_migration_verified': {'const': False},
        'telemetry_authority': {'const': False}, 'existing_locks_must_be_preserved': {'const': True}})
    consume = obj({'approval_permit': hex64, 'existing_lock_commitment': hex64,
        'preserved_existing_locks': {'const': True}})
    paths = {}
    for path, method, body, result in (
        ('enrollments/', 'post', request_body, request_response),
        ('enrollments/{request_id}/', 'get', None, request_response),
        ('enrollments/{request_id}/consume/', 'post', consume, receipt)):
        parameters = ([{'in': 'path', 'name': 'request_id', 'required': True, 'schema': identity}]
            if '{request_id}' in path else [])
        if method=='post':
            parameters.append({'in': 'header', 'name': 'Idempotency-Key', 'required': True,
                'schema': {'type': 'string', 'format': 'uuid'}})
        operation = {'security': [{'IndependentBearer': []}],
            'x-required-scopes': [SCOPES[2], ENROLLMENT_SCOPE], 'parameters': parameters,
            'responses': {'200': {'description': 'Private, no-store; does not activate tracking.',
                'content': {'application/json': {'schema': result}}},
                **{str(code): {'description': message} for code, message in (
                    (400, 'Invalid payload, missing explicit lock preservation or idempotency key.'),
                    (401, 'Expired/revoked/wrong device credential.'),
                    (403, 'Registration, scope, verified email or approval check failed.'),
                    (404, 'Unknown/foreign request or Journey; no enumeration.'),
                    (409, 'Stale context/release, expired approval, consumed request, binding or idempotency conflict.'),
                    (413, 'Request too large.'), (415, 'JSON required.'), (429, 'Rate limited.'),
                    (503, 'Enrollment schema, release or service unavailable.'))}}}
        if body:
            operation['requestBody'] = {'required': True, 'content': {'application/json': {'schema': body}}}
        paths[ROOT+path] = {method: operation}
    # Publish the existing authorization GET with exact extended scope choices;
    # preserve the original editor/read document and schemas on disk.
    base = json.loads(Path(__file__).with_name('openapi.json').read_text())
    authorize = deepcopy(base['paths']['/alfador-tracker/authorize/']['get'])
    authorize['parameters'].append({'in':'query','name':'authorization_purpose','required':False,
        'schema':{'enum':['connect','recover_tracking'],'default':'connect'},
        'description':'Only use recover_tracking after the owner explicitly starts reconnection. Server binds purpose to the original authorization; it cannot be supplied or changed in the consent POST. Requires Journey read, timing and recovery requested together; new-enrollment scope is forbidden. Exact granted choices still control authority.'})
    for parameter in authorize['parameters']:
        if parameter['name']=='scope':
            parameter['schema']=scope_schema()
    paths['/alfador-tracker/authorize/']={'get':authorize,
        'post':deepcopy(base['paths']['/alfador-tracker/authorize/']['post'])}
    components = deepcopy(base['components'])
    def scope_extensions(value):
        if isinstance(value, dict):
            properties = value.get('properties', {})
            if 'scope' in properties and 'enum' in properties['scope']:
                properties['scope']=scope_schema(empty='' in properties['scope']['enum'])
            if 'scopes' in properties and 'enum' in properties['scopes'].get('items', {}):
                properties['scopes']['items']['enum'] = list(ALLOWED_SCOPES)
            for child in value.values():
                scope_extensions(child)
        elif isinstance(value, list):
            for child in value:
                scope_extensions(child)
    scope_extensions(components)
    components['schemas']['Scope']['enum']=list(ALLOWED_SCOPES)
    components['schemas']['Consent']['properties']['approve_enrollment']={'const':'yes'}
    components['schemas']['Consent']['properties']['consent_version']={'const':'tracker-connect-v3',
        'description':'Base reads via Connect; optional groups require unchecked choices. Normal sign-in does not include recovery; read-plus-recovery requests or server-bound recover_tracking purpose provide contextual recovery. v2 forms must restart sign-in. Old grants are not elevated.'}
    components['schemas']['Consent']['properties']['approve_journey_tracking']={'const':'yes',
        'description':'Approves only requested timing/deaths/progress/collections/new-enrollment scopes whose read/timing dependencies are satisfied. Does not grant recovery or AI.'}
    for field in ('approve_gameplay_control','approve_gameplay_deaths','approve_gameplay_progress','approve_gameplay_items','approve_recovery'):
        components['schemas']['Consent']['properties'][field]={'const':'yes'}
    components['securitySchemes']['IndependentBearer']={'type':'http','scheme':'bearer'}
    components['schemas'].update(EnrollmentRequest=request_body, EnrollmentRequestState=request_response,
        EnrollmentConsume=consume, EnrollmentReceipt=receipt)
    manifest = obj({'schema': {'const':'questlog.tracker-enrollment-manifest.v1'},
        'contract_version': {'const':'1.0.0'}, 'implemented': {'const':True},
        **{name:{'type':'boolean'} for name in ('enabled','schema_installed','scope_registered')},
        'required_scopes': {'const':[SCOPES[2],ENROLLMENT_SCOPE]},
        'new_explicit_consent_required': {'const':True}, 'kind': {'const':'owner_confirmed_new_enrollment'},
        **{name:{'const':False} for name in ('legacy_migration_enabled','telemetry_writes_enabled',
            'journey_activation_enabled','existing_lock_replacement_allowed')},
        'supported_games': {'type':'array','items':game},
        **{name:{'type':'string'} for name in ('request_url','request_url_template','consume_url_template','openapi_url')},
        'request_lifetime_seconds': {'const':300}, 'approval_lifetime_seconds': {'const':300},
        'maximum_request_bytes': {'const':8192}, 'maximum_requests_per_minute': {'const':5},
        'request_status_minimum_poll_seconds': {'const':2},
        'receipt_retention': {'const':'durable_until_separately_reviewed_retention_job'},
        'releases': {'type':'object','additionalProperties':release}})
    components['schemas']['EnrollmentManifest']=manifest
    paths[ROOT+'enrollment-manifest/']={'get':{'security':[], 'responses':{
        '200':{'description':'Runtime policy/readiness only, not an acceptance receipt.',
            'content':{'application/json':{'schema':manifest}}},
        '503':{'description':'Policy, schema or release metadata unavailable.'}}}}
    recovery_auth_manifest=obj({'schema':{'const':'questlog.tracker-recovery-authorization-manifest.v1'},
        'contract_version':{'const':'1.0.0'},'implemented':{'const':True},'enabled':{'type':'boolean'},
        'authorization_endpoint':{'const':'/alfador-tracker/authorize/'},
        'purpose_parameter':{'const':'authorization_purpose'},'purpose_value':{'const':'recover_tracking'},
        'required_requested_scopes':{'const':[SCOPES[2],'tracker:recover','tracker:timing']},
        'forbidden_requested_scopes':{'const':['tracker:enroll:write']},
        'consent_version':{'const':'tracker-connect-v3'},
        **{key:{'const':True} for key in ('same_grant_recovery_and_tracking',)},
        **{key:{'const':False} for key in ('normal_sign_in_grants_recovery','tracking_activated_by_recovery','scope_elevation','second_sign_in_required')},
        'required_browser_choices':{'const':['approve_recovery','approve_journey_tracking']},
        'partial_consent':{'const':'without_timing_no_recovery_permission_for_this_purpose'},
        'post_recovery_action':{'const':'read_gameplay_state_then_explicit_resume_and_heartbeat'},
        'openapi_url':{'const':'/api/v1/alfador-tracker/enrollment-openapi/'}})
    components['schemas']['RecoveryAuthorizationManifest']=recovery_auth_manifest
    paths['/api/v1/alfador-tracker/gameplay/recovery-authorization-manifest/']={'get':{
        'security':[],'responses':{'200':{'description':'Runtime readiness; no grant issuance or tracking activation.',
            'content':{'application/json':{'schema':recovery_auth_manifest}}},'503':{'description':'Policy/schema unavailable.'}}}}
    return {'openapi': '3.1.0', 'info': {'title': 'Independent Tracker new enrollment', 'version': '1.0.0',
        'description': 'Owner-confirmed NEW link. Not historical migration, device/save attestation, tracking activation or telemetry authority. Operator installation and registration are separate.'},
        'paths': paths, 'components': components,
        'x-recovery-authorization-discovery':'/api/v1/alfador-tracker/gameplay/recovery-authorization-manifest/'}
