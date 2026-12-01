"""Standalone exact binding-correction contract; no change to ordinary recovery."""
from copy import deepcopy

from . import correction
from .protocol import RECOVERY_SCOPE, SCOPES
from .recovery_views import document as recovery_document
from .openapi_enrollment import document as enrollment_document


def document():
    recovery = recovery_document()
    def obj(properties):
        return {'type': 'object', 'additionalProperties': False, 'required': list(properties), 'properties': properties}
    def ref(name):
        return {'$ref': '#/components/schemas/'+name}
    hex64 = {'type': 'string', 'pattern': '^[a-f0-9]{64}$'}
    identity = {'type': 'string', 'pattern': '^[A-Za-z0-9_-]{22,80}$'}
    nullable = lambda schema: {'anyOf': [schema, {'type': 'null'}]}
    # Reuse the exact enrollment claim schema, not a lossy new identity format.
    claim = deepcopy(enrollment_document()['paths']['/api/v1/alfador-tracker/enrollments/']['post']
        ['requestBody']['content']['application/json']['schema'])
    receipt = obj({'schema': {'const': 'questlog.tracker-binding-correction-receipt.v1'},
        'request_id': identity, 'journey_id': identity, 'binding_id': identity,
        'binding_revision': hex64, 'previous_binding_revision': hex64,
        'game': claim['properties']['game'], 'release': claim['properties']['release'], 'claim': claim,
        'previous_claim_digest': hex64, 'corrected_at': {'type': 'string', 'format': 'date-time'},
        'state': {'const': 'disarmed'}, 'tracking_activated': {'const': False},
        'proof': {'const': 'client_reported_owner_confirmed'}, 'save_content_attested': {'const': False},
        'existing_locks_must_be_preserved': {'const': True}, 'legacy_migration_verified': {'const': False}})
    schemas = {'CorrectionClaim': claim, 'CorrectionReceipt': receipt,
        'CorrectionBegin': obj({'journey_id': identity, 'binding_id': identity, 'expected_binding_revision': hex64}),
        'CorrectionEvidence': obj({'challenge': identity, 'observed_at': {'type': 'integer'},
            'previous_lock_commitment': hex64, 'claim': ref('CorrectionClaim')}),
        'CorrectionConsume': obj({'approval_permit': hex64, 'preserved_existing_locks': {'const': True}}),
        'CorrectionState': obj({'schema': {'const': 'questlog.tracker-binding-correction-request.v1'},
            'id': identity, 'journey_id': identity, 'binding_id': identity,
            'status': {'enum': ['challenged', 'pending', 'approved', 'denied', 'expired', 'consumed']},
            'expires_at': {'type': 'string', 'format': 'date-time'}, 'challenge': nullable(identity),
            'review_url': {'type': 'string', 'pattern': '^/alfador-tracker/binding-corrections/[A-Za-z0-9_-]+/$'},
            'approval_permit': nullable(hex64), 'receipt': nullable(ref('CorrectionReceipt'))}),
        'CorrectionError': deepcopy(recovery['components']['schemas']['RecoveryError'])}
    paths = {}
    for suffix, method, request, result, idem in (
            ('', 'post', 'CorrectionBegin', 'CorrectionState', True),
            ('{request_id}/', 'get', None, 'CorrectionState', False),
            ('{request_id}/evidence/', 'post', 'CorrectionEvidence', 'CorrectionState', False),
            ('{request_id}/consume/', 'post', 'CorrectionConsume', 'CorrectionReceipt', True)):
        params = [{'name': name, 'in': 'header', 'required': True, 'schema': schema} for name, schema in (
            ('X-App-Version', {'type': 'string', 'pattern': '^[0-9]+\\.[0-9]+\\.[0-9]+$'}),
            ('X-QuestLog-Protocol', {'const': '1'}))]
        if suffix:
            params.append({'name': 'request_id', 'in': 'path', 'required': True, 'schema': identity})
        if idem:
            params.append({'name': 'Idempotency-Key', 'in': 'header', 'required': True,
                'schema': {'type': 'string', 'format': 'uuid'}})
        op = {'operationId': 'bindingCorrection'+(request or 'State'), 'security': [{'TrackerBearer': []}],
            'x-required-scopes': [SCOPES[2], RECOVERY_SCOPE], 'parameters': params,
            'responses': {'200': {'description': 'Private no-store; past receipt is not current authority.',
                'content': {'application/json': {'schema': ref(result)}}}}}
        for code in ('400', '401', '403', '404', '409', '413', '415', '429', '503'):
            op['responses'][code] = {'description': 'Safe rejection; unchanged binding.',
                'content': {'application/json': {'schema': ref('CorrectionError')}}}
        if request:
            op['requestBody'] = {'required': True, 'content': {'application/json': {'schema': ref(request)}}}
        paths[correction.ROOT+suffix] = {method: op}
    return {'openapi': '3.1.0', 'info': {'title': 'Owner-confirmed Tracker binding correction', 'version': '1.0.0'},
        'paths': paths, 'components': {'schemas': schemas,
            'securitySchemes': {'TrackerBearer': {'type': 'http', 'scheme': 'bearer'}}}}
