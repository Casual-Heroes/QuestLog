"""Public fixtures and isolated SQLite; never production account writes."""
from contextlib import contextmanager
import json
from types import SimpleNamespace
from unittest.mock import patch, MagicMock

from django.test import SimpleTestCase, RequestFactory
from sqlalchemy import create_engine, text

from app.lfg.lfg_api_auth import APIPrincipal, APIAuthError
from .auth import CORVUS_READ_SCOPE, CORVUS_CALCULATE_SCOPE
from .build_analysis import BuildAnalysisError
from . import game_api, game_services as services, game_intelligence
from .views import _encode_record_id


class GameAPIContractTests(SimpleTestCase):
    def setUp(self):
        self.factory = RequestFactory()
        self.user = SimpleNamespace(id=1, is_admin=False, is_mod=False, is_vip=False)
        self.principal = APIPrincipal('example', self.user,
            frozenset({CORVUS_READ_SCOPE, CORVUS_CALCULATE_SCOPE}), 'example-client', True)

    def test_all_catalog_games_have_explicit_calculation_declarations(self):
        from .views import CATALOG_GAMES
        self.assertEqual(set(services.CALCULATIONS), set(CATALOG_GAMES))
        self.assertNotIn('boss-matchup', services.CALCULATIONS['erv'])
        self.assertIn('snapshot', services.CALCULATIONS['remnant_2'])

    @patch('app.corvus_gateway.views._catalog_categories', return_value=[{'key':'weapons','count':2}])
    def test_manifest_uses_the_requested_transport_and_preserves_support_limits(self, categories):
        value = services.manifest('mortal_shell_2', '/native/games/mortal_shell_2/')
        self.assertEqual(value['domains'][0]['url'], '/native/games/mortal_shell_2/domains/weapons/')
        self.assertIn('boss-matchup', [row['operation'] for row in value['calculations']])
        self.assertTrue(value['intelligence']['owner_only'])
        self.assertTrue(value['record_summary_may_be_truncated'])

    def test_unknown_game_never_falls_back_to_elden_ring(self):
        with self.assertRaises(BuildAnalysisError): services.canonical_game('not-a-game')
        self.assertEqual(services.canonical_game('elden_ring_reforged'), 'err')
        self.assertEqual(services.canonical_game('ms2'), 'mortal_shell_2')

    def test_core_openapi_pagination_isolated_from_legacy_routes(self):
        from .openapi_game_data import document as core_document
        from app.alfador_tracker.openapi_game_data import document as desktop_document
        for _ in range(2):
            core = core_document()
            def maximum(document, path):
                return next(p['schema']['maximum'] for p in document['paths'][path]['get']['parameters'] if p['name'] == 'limit')
            root = '/api/v1/corvus/games/{game}/'
            for suffix in ('domains/{category}/', 'utilities/{operation}/', 'records/{record_id}/data/',
                    'owned/{kind}/', 'owned/journeys/{identity}/progress/{section}/'):
                self.assertEqual(maximum(core, root+suffix), 50)
            self.assertEqual(maximum(core, root+'records/'), 250)
            self.assertEqual(maximum(core, root+'search/'), 200)
            self.assertNotIn('offset', [p['name'] for p in core['paths'][root+'search/']['get']['parameters']])
            self.assertEqual(maximum(desktop_document(), '/api/v1/alfador-tracker/games/{game}/domains/{category}/'), 50)

    @patch('app.corvus_gateway.game_services.authorize_game')
    @patch('app.corvus_gateway.views._catalog_categories', return_value=[])
    def test_ms2_alias_still_checks_canonical_game_access(self, categories, access):
        access.side_effect = BuildAnalysisError('game_access_denied', 'Denied', status=403)
        with self.assertRaises(BuildAnalysisError):
            game_api.dispatch(self.factory.get('/'), 'ms2', 'manifest', user=self.user, owner=1,
                base='/api/v1/corvus/games/mortal_shell_2/')
        access.assert_called_once_with('mortal_shell_2', self.user)

    @patch('app.corvus_gateway.game_services.authorize_game')
    @patch('app.corvus_gateway.auth.resolve_api_principal')
    @patch('app.corvus_gateway.views._catalog_categories', return_value=[])
    def test_core_manifest_requires_real_scope_and_no_actor_override(self, categories, resolve, access):
        resolve.return_value = self.principal
        response = game_api.manifest(self.factory.get('/'), 'err')
        self.assertEqual(response.status_code, 200)
        self.assertIn('no-store', response['Cache-Control'])
        response = game_api.manifest(self.factory.get('/', HTTP_X_QUESTLOG_ACTOR_USER='2'), 'err')
        self.assertEqual(response.status_code, 403)
        resolve.side_effect = APIAuthError('invalid_token', 'Invalid', 401)
        self.assertEqual(game_api.manifest(self.factory.get('/'), 'err').status_code, 401)

    @patch('app.corvus_gateway.auth.resolve_api_principal')
    def test_delete_never_reaches_adapter(self, resolve):
        response = game_api.calculate(self.factory.delete('/'), 'err', 'snapshot')
        self.assertEqual(response.status_code, 405)
        resolve.assert_not_called()

    @patch('app.corvus_gateway.game_services.authorize_game')
    @patch('app.corvus_gateway.views._catalog_categories',return_value=[])
    @patch('app.corvus_gateway.auth.resolve_api_principal')
    def test_revoke_during_core_work_blocks_response(self,resolve,categories,access):
        resolve.side_effect=[self.principal,APIAuthError('invalid_token','Invalid',401)]
        response=game_api.manifest(self.factory.get('/'),'err')
        self.assertEqual(response.status_code,401)
        self.assertNotIn('domains',json.loads(response.content))

    @patch('app.questlog_web.hub_access.effective_access_mode', return_value='vip_staff')
    def test_game_hub_restrictions_are_enforced_after_token_auth(self, policy):
        with self.assertRaises(BuildAnalysisError) as failure:
            services.authorize_game('erv', self.user)
        self.assertEqual(failure.exception.status, 403)

    @patch('app.questlog_web.hub_access.effective_access_mode',return_value='vip_staff')
    @patch('app.corvus_gateway.auth.resolve_api_principal')
    @patch('app.corvus_gateway.views._custom_catalog_rows')
    def test_legacy_catalog_cannot_bypass_game_policy(self,catalog,resolve,policy):
        from .views import game_records,game_categories,game_search,game_record
        resolve.return_value=self.principal
        for view,args in ((game_records,('erv',)),(game_categories,('erv',)),
            (game_search,('erv',)),(game_record,('erv','example'))):
            with self.subTest(view=view.__name__):
                self.assertEqual(view(self.factory.get('/?q=example'),*args).status_code,403)
        catalog.assert_not_called()

    @patch('app.corvus_gateway.game_services.authorize_game')
    @patch('app.questlog_web.hub_access.effective_access_mode', return_value='vip_staff')
    def test_intelligence_page_restriction_is_not_bypassed_by_game_access(self, policy, game_access):
        request=self.factory.post('/',data='{}',content_type='application/json')
        with self.assertRaises(BuildAnalysisError) as failure:
            game_api.dispatch(request,'err','intelligence:trends',user=self.user,owner=1,base='/example/')
        self.assertEqual(failure.exception.status,403)

    def test_body_rejects_duplicate_nonfinite_and_nested_owner_fields(self):
        for body in ('{"snapshot":{},"snapshot":{}}', '{"snapshot":{"owner_user_id":2}}',
                     '{"snapshot":{"value":NaN}}', '[]'):
            with self.subTest(body=body), self.assertRaises(BuildAnalysisError):
                services.parse_body(self.factory.post('/', data=body, content_type='application/json'))

    def test_budget_and_mutating_selector_boundaries(self):
        for value in (True, 3.5, '25', -1):
            with self.subTest(value=value), self.assertRaises(BuildAnalysisError):
                services.integer(value, 1, 50)
        with self.assertRaises(BuildAnalysisError):
            services.calculate('ffxiv', 'delete', {}, 1)
        with self.assertRaises(BuildAnalysisError):
            services.calculate('err', 'compare', {'snapshots':[{}]*5}, 1)
        with self.assertRaises(BuildAnalysisError):
            services.calculate('err', 'snapshot', {'snapshot':{'saved_build_id':2}}, 1)

    @patch('app.corvus_gateway.views._custom_catalog_rows')
    def test_lossless_record_paging_includes_entries_after_legacy_100_limit(self, catalog):
        catalog.return_value = [{'type':'weapons','key':'sample','name':'Sample',
                                'levels':list(range(150))}]
        record_id = _encode_record_id('weapons', 'sample')
        value = services.record_data('mortal_shell_2', record_id, field='levels', offset=100, limit=25)
        self.assertEqual(value['data'], list(range(100,125)))
        self.assertEqual(value['total'], 150)
        self.assertEqual(value['next_offset'], 125)
        self.assertFalse(value['truncated'])
        scalar = services.record_data('mortal_shell_2', record_id, field='levels.149')
        self.assertEqual(scalar['data'],149)
        with self.assertRaises(BuildAnalysisError):
            services.record_data('mortal_shell_2', record_id, field='../../etc/passwd')

    @patch('app.corvus_gateway.game_services.authorize_game')
    @patch('app.corvus_gateway.game_services.records')
    def test_unknown_query_fields_and_duplicate_parameters_rejected(self, records, access):
        for query in ('?owner=2', '?limit=1&limit=2', '?limit=0', '?offset=-1'):
            with self.subTest(query=query), self.assertRaises(BuildAnalysisError):
                game_api.dispatch(self.factory.get('/'+query), 'err', 'records',
                                  user=self.user, owner=1, base='/example/')
        records.assert_not_called()

    def test_oversized_response_is_explicit_not_silent_truncation(self):
        with self.assertRaises(BuildAnalysisError) as failure:
            game_api.response({'value':'x'*services.MAX_RESPONSE_BYTES})
        self.assertEqual(failure.exception.status, 413)

    def test_vins_native_weapon_matches_existing_calculator(self):
        from app.elden_ring_vins.calculator import analyze_weapon
        actual = services.calculate('erv','weapon',{'snapshot':{'weapon_id':1000000,'upgrade_level':0}},1)
        expected = analyze_weapon(1000000,0,{})
        self.assertEqual(actual['result']['total_sheet_ar'], expected['total_sheet_ar'])

    def test_ms2_native_loadout_matches_existing_site_engine(self):
        from app.mortal_shell_2.mortal_shell_2_builds import normalize_snapshot, present_snapshot
        from app.mortal_shell_2.mortal_shell_2_releases import active_release
        release = active_release()
        if not release: self.skipTest('MS2 reference release not installed')
        state = {'primary_weapon_id':'axatana','primary_weapon_level':20,'character_level':10}
        actual = services.calculate('mortal_shell_2','snapshot',{'snapshot':state},1)
        expected = present_snapshot(normalize_snapshot(state,release),release)
        self.assertEqual(actual['result']['primary'],expected['primary'])

    def test_enshrouded_item_roll_matches_existing_site_engine(self):
        from app.enshrouded.catalog import catalog, select_weapon_roll
        item = next(row for row in catalog()['items'] if row.get('weapon_profile') and row.get('is_player_facing'))
        actual = services.calculate('enshrouded','item',{'snapshot':{'item_id':item['stable_id']}},1)
        self.assertEqual(actual['result']['roll'],select_weapon_roll(item))

    def test_ffxiv_schedule_uses_existing_bounded_engine(self):
        value = services.calculate('ffxiv','ocean-fishing',{'snapshot':{'count':3}},1)
        self.assertEqual(len(value['result']['windows']),3)

    def test_source_collections_are_serialized_without_summary_loss(self):
        value = game_api.response({'values':frozenset({'a','b'}), 'nested':list(range(150))})
        payload = json.loads(value.content)
        self.assertEqual(payload['values'],['a','b'])
        self.assertEqual(len(payload['nested']),150)


class RecordedIntelligenceTests(SimpleTestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        self.addCleanup(self.engine.dispose)
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE sl_collection_sessions (id INTEGER, user_id INTEGER, game TEXT, game_mode TEXT, session_token TEXT, is_archived INTEGER)'))
            db.execute(text("INSERT INTO sl_collection_sessions VALUES (1,1,'elden_ring','err','example_internal_one',0),(2,2,'elden_ring','err','example_internal_two',0),(3,1,'nrftw','early_access','example_internal_three',0)"))
        @contextmanager
        def session():
            with self.engine.connect() as db: yield db
        self.patch = patch('app.corvus_gateway.game_intelligence.get_db_session',session)
        self.patch.start(); self.addCleanup(self.patch.stop)

    @patch('app.corvus_gateway.game_intelligence.engine.load_owned_boss_wall_analysis')
    def test_owner_and_game_checked_before_analysis_and_tokens_never_return(self, analyze):
        analyze.return_value={'run_token':'example_internal_one','matchup_url':'/run/example_internal_one/',
                              'walls':[{'name':'Example','deaths':5}]}
        result = game_intelligence.analyze('err','boss-walls',{'journey_id':1},1)
        self.assertNotIn('example_internal_one',json.dumps(result))
        self.assertEqual(result['result']['walls'][0]['deaths'],5)
        for identity in (2,3,999):
            with self.subTest(identity=identity),self.assertRaises(BuildAnalysisError):
                game_intelligence.analyze('err','boss-walls',{'journey_id':identity},1)
        self.assertEqual(analyze.call_count,1)

    @patch('app.corvus_gateway.game_intelligence.engine.owned_run_trends')
    def test_trends_forward_canonical_game_and_strip_nested_tokens(self, trends):
        trends.return_value={'runs':[{'token':'example_trend','url':'/example_trend/'}]}
        value=game_intelligence.analyze('crimson_desert','trends',{'window':4},1)
        self.assertNotIn('example_trend',json.dumps(value))
        self.assertEqual(trends.call_args.kwargs['game'],'crimson_desert')

    def test_unsupported_intelligence_does_not_fall_back(self):
        with self.assertRaises(BuildAnalysisError):
            game_intelligence.analyze('enshrouded','trends',{},1)

    @patch('app.questlog_web.soulslike_play_sessions.load_owned_play_sessions',return_value=[{'id':'s1'},{'id':'s2'}])
    @patch('app.questlog_web.soulslike_play_sessions.compare_owned_play_sessions',return_value=({'delta':1},None))
    def test_sitting_comparison_stays_inside_selected_owned_journey(self, compare, load):
        result=game_intelligence.analyze('err','session-compare',
            {'journey_id':1,'left_session_id':'s1','right_session_id':'s2'},1)
        self.assertEqual(result['result']['delta'],1)
        with self.assertRaises(BuildAnalysisError):
            game_intelligence.analyze('err','session-compare',
                {'journey_id':1,'left_session_id':'s1','right_session_id':'foreign'},1)
        self.assertEqual(compare.call_count,1)

    def test_crimson_desert_engine_query_does_not_select_elden_ring_runs(self):
        db=MagicMock()
        db.execute.return_value.scalars.return_value.all.return_value=[]
        from app.questlog_web.soulslike_intelligence import owned_run_trends
        owned_run_trends(db,1,game='crimson_desert',game_mode='retail',window=4)
        self.assertEqual(db.execute.call_args_list[0].args[1]['game'],'crimson_desert')
