"""Design artifact checks: proposed contracts must never advertise activation."""
import json
import hashlib
from pathlib import Path

from django.test import SimpleTestCase
from jsonschema import Draft202012Validator,FormatChecker
from jsonschema.exceptions import ValidationError
from .protocol import ALLOWED_SCOPES


ROOT=Path(__file__).resolve().parents[2]
CONTRACT=ROOT/'deploy/alfador-tracker/contracts/remaining-independent-tracker.openapi.json'


class ProposedExpansionContractTests(SimpleTestCase):
    def setUp(self):
        self.spec=json.loads(CONTRACT.read_text())
        self.fixtures=json.loads(CONTRACT.with_name('remaining-independent-tracker-fixtures.json').read_text())

    def validate(self,name,value):
        Draft202012Validator({'$ref':'#/components/schemas/'+name,'components':self.spec['components']},
            format_checker=FormatChecker()).validate(value)

    def test_artifact_is_self_contained_and_json_schema_valid(self):
        schemas=self.spec['components']['schemas']
        for schema in schemas.values():Draft202012Validator.check_schema(schema)
        def walk(node):
            if isinstance(node,dict):
                if '$ref' in node:
                    self.assertTrue(node['$ref'].startswith('#/components/schemas/'))
                    self.assertIn(node['$ref'].rsplit('/',1)[1],schemas)
                for value in node.values():walk(value)
            elif isinstance(node,list):
                for value in node:walk(value)
        walk(self.spec)

    def test_future_routes_are_explicitly_unimplemented_and_scopes_not_registered(self):
        self.assertEqual(self.spec['x-status'],'proposed_not_implemented')
        self.assertFalse(self.spec['x-legacy-credential-fallback'])
        self.assertFalse(set(ALLOWED_SCOPES)&set(self.spec['x-new-scopes-proposed']))
        self.assertEqual(sum(len(verbs) for verbs in self.spec['paths'].values()),27)
        for path,verbs in self.spec['paths'].items():
            for method,operation in verbs.items():
                self.assertEqual(operation['x-implementation-status'],'not_implemented')
                self.assertFalse(operation['x-current-enabled'])
                if path.startswith('/api/') and method!='get':
                    self.assertTrue(any(p['name']=='Idempotency-Key' and p['required'] for p in operation['parameters']))

    def test_scope_capacity_and_existing_editor_schema_are_not_silently_changed(self):
        combined=' '.join((*ALLOWED_SCOPES,*self.spec['x-new-scopes-proposed']))
        self.assertGreater(len(combined),160)
        self.assertLessEqual(len(combined),self.spec['x-scope-storage-bound-proposed'])
        current=json.loads((ROOT/'app/alfador_tracker/openapi.json').read_text())
        for key in ('EditorER','EditorERR'):
            self.assertEqual(self.spec['components']['schemas'][key],current['components']['schemas'][key])

    def test_journey_create_rejects_owner_and_legacy_capability_fields(self):
        value=self.fixtures['journey_create_request']
        self.validate('JourneyCreate',value)
        for field in ('owner_id','session_token','listener_key','death_count','save_path'):
            with self.subTest(field=field),self.assertRaises(ValidationError):
                self.validate('JourneyCreate',{**value,field:'not-accepted'})

    def test_event_sync_requires_game_binding_and_revisions_and_no_absolute_totals(self):
        value={'game':'err','binding_id':'example_binding_id_000001','binding_revision':'a'*64,
            'expected_progress_revision':'b'*64,'release':self.fixtures['release'],'events':[{'event_id':'00000000-0000-4000-8000-000000000001',
                'observed_at':'2026-11-04T00:00:00Z','encounter_id':None}]}
        self.validate('DeathBatch',value)
        for field in ('binding_id','binding_revision','expected_progress_revision'):
            missing=dict(value);missing.pop(field)
            with self.assertRaises(ValidationError):self.validate('DeathBatch',missing)
        with self.assertRaises(ValidationError):self.validate('DeathBatch',{**value,'total_deaths':500})

    def test_theme_asset_does_not_accept_remote_urls_queries_or_traversal(self):
        value={'path':'/static/questlog_web/encounter.css','sha256':'a'*64,'bytes':100,'media_type':'text/css'}
        self.validate('ThemeAsset',value)
        for path in ('https://evil.invalid/theme.css','//evil.invalid/theme.css','/static/../private.css','/static/x.css?key=not-accepted'):
            with self.subTest(path=path),self.assertRaises(ValidationError):self.validate('ThemeAsset',{**value,'path':path})

    def test_initial_and_legacy_migration_are_not_an_automatic_override(self):
        operation=self.spec['paths']['/api/v1/alfador-tracker/binding-manifest/']['get']
        self.assertEqual(operation['security'],[])
        self.assertIn('canonicalization',operation['x-readiness-blocker'])
        request=self.spec['components']['schemas']['BindingRequest']
        self.assertIn('expected_binding_revision',request['required'])
        self.assertIn('local_lock',request['required'])
        for field in ('legacy_identity_digest','legacy_algorithm'):self.assertIn(field,request['required'])

    def test_legacy_migration_requires_non_null_evidence_even_in_proposed_schema(self):
        value={'game':'err','kind':'initial','expected_binding_revision':None,
            'local_lock':self.fixtures['future_local_lock_claim'],
            'legacy_algorithm':None,'legacy_identity_digest':None}
        self.validate('BindingRequest',value)
        with self.assertRaises(ValidationError):self.validate('BindingRequest',{**value,'kind':'legacy_migration'})
        # This validates shape only, not acceptance of an unregistered algorithm.
        self.validate('BindingRequest',{**value,'kind':'legacy_migration',
            'legacy_algorithm':'synthetic-unregistered-algorithm','legacy_identity_digest':'d'*64})

    def test_operation_ids_are_unique_for_generated_clients(self):
        ids=[op['operationId'] for verbs in self.spec['paths'].values() for op in verbs.values()]
        self.assertEqual(len(ids),len(set(ids)))

    def test_journey_create_fixture_requires_follow_up_read_not_invented_snapshot(self):
        self.validate('MutationResult',self.fixtures['journey_create_response'])
        self.assertNotIn('deaths',self.fixtures['journey_create_response'])
        self.assertNotIn('progress',self.fixtures['journey_create_response'])
        self.validate('SyncState',self.fixtures['follow_up_sync_state'])
        self.assertIn('/sync-state/',self.fixtures['mandatory_follow_up']['path'])

    def test_both_binding_algorithm_registries_remain_empty_and_disabled(self):
        schema=self.spec['components']['schemas']['BindingManifest']['properties']
        for field in ('initial_binding_enabled','legacy_migration_enabled'):self.assertFalse(schema[field]['const'])
        for field in ('accepted_lock_algorithms','accepted_legacy_algorithms'):self.assertEqual(schema[field]['const'],[])
        self.assertFalse(self.fixtures['claim_is_registered'])
        self.assertFalse(self.fixtures['claim_proves_historical_association'])
        self.assertFalse(self.fixtures['claim_proves_active_save'])

    def test_reserved_claim_has_exact_canonical_bytes_but_is_not_legacy_proof(self):
        value=self.fixtures['future_local_lock_claim']
        self.validate('LockCommitment',value)
        fields=('algorithm','owner_subject_id','journey_id','game','platform','local_game_id',
                'local_identity_algorithm','save_identity_digest','local_character_id','slot')
        canonical=json.dumps([value[key] for key in fields],ensure_ascii=True,separators=(',',':'))
        self.assertEqual(canonical,self.fixtures['canonical_claim_ascii'])
        digest=hashlib.sha256(canonical.encode('ascii')).hexdigest()
        self.assertEqual(digest,value['existing_local_lock_digest'])
        self.assertEqual(digest,self.fixtures['binding_consume_example']['local_lock_digest'])
        with self.assertRaises(ValidationError):self.validate('LockCommitment',{**value,'save_identity_digest':'a'*16})

    def test_reconciliation_covers_known_expired_unknown_and_never_authorizes_retry(self):
        for value in self.fixtures['reconciliation_examples']:
            self.validate('Reconciliation',value)
            self.assertFalse(value['safe_to_retry'])
        operation=self.spec['paths']['/api/v1/alfador-tracker/me/operations/by-key/{operation_key}/']['get']
        self.assertIn('original operation permissions',operation['x-authorization-rule'])
        self.assertTrue(any(p['name']=='X-Operation-Digest' and p['required'] for p in operation['parameters']))
        vector=self.fixtures['operation_digest_vector']
        before='questlog.operation.v1\n'+vector['method']+'\n'+vector['path']+'\n'+vector['body_utf8']
        self.assertEqual(hashlib.sha256(before.encode()).hexdigest(),vector['sha256'])
        self.assertNotEqual(hashlib.sha256((before+' ').encode()).hexdigest(),vector['sha256'])

    def test_catalog_dependent_mutations_have_explicit_release_pin(self):
        for name in ('JourneyCreate','BuildCreate','ProgressBatch','DeathBatch','CollectionBatch',
                     'DeathCorrection','DeathCorrectionPreview','BuildRestore','BuildRestorePreview','BuildDelete','BuildDeletePreview'):
            self.assertIn('release',self.spec['components']['schemas'][name]['required'],name)
        for name in ('MutationResult','Preview','SyncState','CollectionPage'):
            self.assertIn('release',self.spec['components']['schemas'][name]['required'],name)

    def test_css_values_are_typed_not_arbitrary_resource_loading_strings(self):
        self.validate('CssColor',self.fixtures['typed_color'])
        for value in ('url(https://evil.invalid/x)','var(--anything)',{'space':'srgb','red':256,'green':0,'blue':0,'alpha':1}):
            with self.assertRaises(ValidationError):self.validate('CssColor',value)
        theme=self.spec['components']['schemas']['OverlayTheme']
        config=theme['properties']['config']['properties']['css_variables']
        self.assertEqual(config['properties']['--ql-scale']['type'],'number')
        self.assertEqual(config['properties']['--ql-accent'],{'$ref':'#/components/schemas/CssColor'})
