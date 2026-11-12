"""Validate proposal schemas, synthetic examples and timing arithmetic only.

No API requests, database access, consent, grants, registration or runtime tests.
"""
from copy import deepcopy
import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).resolve().parent


def validate():
    api = json.loads((ROOT / 'activity.openapi.json').read_text())
    fixtures = json.loads((ROOT / 'fixtures.json').read_text())
    discovery = json.loads((ROOT / 'discovery-proposal.json').read_text())

    def checker(name):
        return Draft202012Validator({'$ref': '#/components/schemas/' + name,
            'components': api['components']}, format_checker=FormatChecker())

    for schema in api['components']['schemas'].values():
        Draft202012Validator.check_schema(schema)
    for case in fixtures['cases']:
        checker('Receipt' if 'activity' in case['response'] else 'Error').validate(case['response'])
    for name, value in fixtures['introspection_examples'].items():
        checker('IntrospectionActiveV1' if name.startswith('v1') else 'IntrospectionActiveV2').validate(value)
    for value in fixtures['core_receipt_examples'].values():
        checker('CoreConnectionReceiptV2').validate(value)
    resource = discovery['proposed_resource']
    assert discovery['contract_revision'] == api['info']['version'] == '1.0.1'
    assert discovery['published_runtime_discovery'] is False
    assert resource['minimum_poll_interval_seconds'] == 15
    assert resource['shared_refresh_after_age_seconds'] == 30
    assert resource['fresh_for_seconds'] == 60
    assert resource['minimum_upstream_refresh_interval_seconds'] == 30
    assert resource['maximum_upstream_requests_per_owner_per_rolling_minute'] == 2
    assert resource['v2_issuance_requires_verified_compatible_core_and_desktop'] is True

    vectors = {value['name']: value for value in fixtures['timing_vectors']}
    warm = vectors['original_55_second_warm_cache_no_artificial_gap']
    assert warm['old_evidence_deadline'] - warm['initial_response_at_epoch'] == 55
    assert warm['poll_at_epochs'] == [warm['initial_response_at_epoch'] + 15, warm['initial_response_at_epoch'] + 30]
    assert warm['refresh_response_at_epoch'] < warm['old_evidence_deadline']
    assert warm['new_evidence_deadline'] == warm['new_observed_at_epoch'] + 60
    cached = vectors['cached_poll_does_not_renew_evidence']
    assert cached['expected_evidence_deadlines'] == [cached['observed_at_epoch'] + 60] * 2
    # Fifteen phase offsets, in-budget transport and the agreed clock margin.
    for phase in range(15):
        refresh_start = 30 + phase
        assert refresh_start + 8 + 5 < 60
    # Time spent receiving the response must consume, not reset, the interval.
    request_started, response_arrived, interval = 10, 18, 15
    assert request_started + interval == 25
    assert response_arrived < request_started + interval
    assert response_arrived + interval != 25
    assert vectors['compatible_clients_are_required']['v2_grant_issuance_allowed'] is False

    base = fixtures['cases'][0]['response']
    invalid = []
    for patch in ({'owner_id': 2}, {'scopes': ['ai:conversation']},
                  {'aud': 'questlog.alfador-tracker.v1'}, {'consent_version': 'alfador-ai-connect-v1'},
                  {'issued_at': True}):
        invalid.append({**deepcopy(base), **patch})
    value = deepcopy(base)
    value['activity']['steam_id'] = 'synthetic_forbidden'
    invalid.append(value)
    value = deepcopy(base)
    value['activity']['freshness'] = 'stale'
    invalid.append(value)
    assert all(not checker('Receipt').is_valid(value) for value in invalid)
    return {'status': 'proposal_artifacts_validated_not_runtime_acceptance',
        'contract_revision': '1.0.1', 'schemas': len(api['components']['schemas']),
        'activity_error_examples': len(fixtures['cases']), 'introspection_core_examples': 5,
        'rejected_malformed_receipts': len(invalid), 'timing_phase_offsets': 15,
        'implementation_or_registration_performed': False}


if __name__ == '__main__':
    print(json.dumps(validate(), sort_keys=True))
