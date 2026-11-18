"""Step 1 design-artifact validation only; not runtime authorization tests."""
import copy
import json
from pathlib import Path
import unittest

from jsonschema import Draft202012Validator


class AlfadorServiceDesignContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.schema = json.loads((Path(__file__).parent / 'docs' /
                                 'alfador_service_step1.schema.json').read_text())
        Draft202012Validator.check_schema(cls.schema)
        cls.validator = Draft202012Validator(cls.schema)

    def setUp(self):
        # Synthetic references, never production accounts, grants or credentials.
        self.request = {
            'schema': 'questlog.alfador.access-request.v1', 'game': 'err',
            'workflow': 'build-analysis', 'mode': 'analyze-and-propose',
            'resources': {'build_id': 'example_build'}, 'question': 'Compare my loadout.'}
        self.grant = {
            'schema': 'questlog.alfador.internal-grant.v1',
            'service_id': 'example_service', 'owner_user_id': 1,
            'authentication_ref': 'example_authentication',
            'consent_ref': 'example_consent', 'session_id': 'example_session',
            'agent_id': 'err-build-advisor', 'agent_definition_digest': 'a' * 64,
            'policy_version': 1, 'game': 'err', 'data_release_digest': 'b' * 64,
            'capabilities': ['selected_build.read', 'build.propose'],
            'resources': [{'kind': 'build', 'id': 'example_build',
                           'expected_revision': 'example_revision'}],
            'issued_at': 1, 'idle_expires_at': 901, 'absolute_expires_at': 1801,
            'limits': {'idle_seconds': 900, 'absolute_seconds': 1800,
                       'maximum_tool_calls': 50, 'maximum_candidates_per_search': 25}}
        self.tool = {
            'schema': 'questlog.alfador.tool-request.v1',
            'session_id': 'example_session', 'capability': 'selected_build.read',
            'adapter_id': 'example_adapter', 'arguments': {}}
        self.permit = {
            'schema': 'questlog.alfador.execution-permit.v1',
            'permit_id': 'example_permit', 'service_id': 'example_service',
            'owner_user_id': 1, 'session_id': 'example_session',
            'consent_ref': 'example_consent', 'approval_ref': 'example_approval',
            'agent_definition_digest': 'a' * 64, 'policy_version': 1,
            'game': 'err', 'data_release_digest': 'b' * 64,
            'action': 'build.revision.apply', 'resource': self.grant['resources'][0],
            'proposal_digest': 'c' * 64, 'changes_digest': 'd' * 64,
            'issued_at': 10, 'expires_at': 70, 'single_use': True}

    def assertRejected(self, value):
        self.assertFalse(self.validator.is_valid(value))

    def test_all_four_synthetic_shapes_validate(self):
        for value in (self.request, self.grant, self.tool, self.permit):
            with self.subTest(schema=value['schema']):
                self.validator.validate(value)

    def test_public_only_analysis_has_no_private_selection(self):
        self.request.update(mode='analyze', resources={}, workflow='lookup')
        self.validator.validate(self.request)
        self.request['mode'] = 'analyze-and-propose'
        self.assertRejected(self.request)

    def test_owner_authority_fields_cannot_be_in_client_request(self):
        for field in ('owner_user_id', 'service_id', 'consent_ref', 'scopes',
                      'approved', 'expires_at', 'policy_version', 'allowed_tools',
                      'data_release_digest', 'authentication_ref'):
            with self.subTest(field=field):
                value = {**self.request, field: 'untrusted'}
                self.assertRejected(value)
        self.request['resources']['owner_user_id'] = 2
        self.assertRejected(self.request)

    def test_private_selections_are_not_lists_wildcards_or_urls(self):
        for selection in ({'build_ids': ['one', 'two']}, {'build_id': '*'},
                          {'journey_id': 'https://example.invalid/record'},
                          {'build_id': '../other'}, {'build_id': 1}):
            with self.subTest(selection=selection):
                self.assertRejected({**self.request, 'resources': selection})

    def test_unregistered_game_and_freeform_workflow_rejected(self):
        self.assertRejected({**self.request, 'game': 'all'})
        self.assertRejected({**self.request, 'workflow': 'arbitrary-database-query'})

    def test_delete_admin_and_executor_tools_are_not_model_capabilities(self):
        for capability in ('*', 'corvus:*', 'build.delete', 'journey.delete',
                           'build.soft_delete', 'history.purge', 'admin.read',
                           'moderation.write', 'creator.read', 'xp.award',
                           'legacy_points.remove', 'post.create', 'schedule.create',
                           'lfg.create', 'filesystem.read', 'network.fetch',
                           'build.revision.apply', 'journey.change.apply'):
            with self.subTest(capability=capability):
                self.assertRejected({**self.tool, 'capability': capability})
                self.assertRejected({**self.grant, 'capabilities': [capability]})

    def test_adapter_arguments_default_closed_until_reviewed(self):
        for arguments in ({'owner_user_id': 2}, {'url': 'https://example.invalid'},
                          {'action': 'delete'}, {'query': 'untrusted'}):
            with self.subTest(arguments=arguments):
                self.assertRejected({**self.tool, 'arguments': arguments})

    def test_grant_requires_authentication_consent_and_version_bindings(self):
        for field in ('authentication_ref', 'consent_ref', 'owner_user_id',
                      'agent_definition_digest', 'data_release_digest',
                      'policy_version', 'limits', 'session_id'):
            with self.subTest(field=field):
                value = dict(self.grant)
                value.pop(field)
                self.assertRejected(value)

    def test_accepted_session_bounds_cannot_be_increased(self):
        for key, maximum in self.grant['limits'].items():
            for invalid in (0, maximum + 1, str(maximum), True):
                with self.subTest(key=key, invalid=invalid):
                    value = copy.deepcopy(self.grant)
                    value['limits'][key] = invalid
                    self.assertRejected(value)

    def test_permit_cannot_delete_or_omit_approval_and_revision(self):
        for action in ('delete', 'build.delete', 'journey.archive', 'history.restore'):
            with self.subTest(action=action):
                self.assertRejected({**self.permit, 'action': action})
        for field in ('approval_ref', 'consent_ref', 'changes_digest',
                      'proposal_digest', 'expires_at'):
            with self.subTest(field=field):
                value = dict(self.permit)
                value.pop(field)
                self.assertRejected(value)
        value = copy.deepcopy(self.permit)
        value['resource'].pop('expected_revision')
        self.assertRejected(value)
        self.assertRejected({**self.permit, 'single_use': False})

    def test_schema_does_not_claim_to_prove_ownership_or_valid_times(self):
        # Relationship checks require server-side auth/DB/clock, not JSON shape.
        value = copy.deepcopy(self.grant)
        value['owner_user_id'] = 2
        value['absolute_expires_at'] = value['issued_at']
        self.validator.validate(value)


if __name__ == '__main__':
    unittest.main()
