"""Calculation parity and privacy tests using public data or isolated SQLite."""
import json
import subprocess
from contextlib import contextmanager
from unittest.mock import patch,MagicMock

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings
from sqlalchemy import create_engine,text
from sqlalchemy.orm import Session

from . import game_services as s,game_utilities as utilities,owned_games
from .build_analysis import BuildAnalysisError


class OwnedGameTests(SimpleTestCase):
    def setUp(self):
        self.engine=create_engine('sqlite://')
        self.addCleanup(self.engine.dispose)
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE sl_wiki_builds (id INTEGER,user_id INTEGER,game_id TEXT,name TEXT,state_json TEXT,share_token TEXT)'))
            db.execute(text('INSERT INTO sl_wiki_builds VALUES (1,1,:game,:name,:state,:token),(2,2,:game,:name,:state,:token),(3,1,:other,:name,:state,:token)'),
                {'game':'enshrouded','other':'dragons_dogma_2','name':'Example build',
                 'state':json.dumps({'slots':{},'nested':{'token':'example_secret','safe':1}}),'token':'example_capability'})

    def test_owner_game_and_snapshot_preserved_without_credentials(self):
        with Session(self.engine) as db:
            value=owned_games.page(db,1,'enshrouded','builds')
            self.assertEqual([v['id'] for v in value['results']],[1])
            row=owned_games.page(db,1,'enshrouded','builds',identity=1)['results'][0]
            self.assertEqual(row['data']['state']['nested'],{'safe':1})
            self.assertNotIn('example_capability',json.dumps(value))
            for identity in (2,3,999):
                with self.subTest(identity=identity),self.assertRaises(BuildAnalysisError):
                    owned_games.page(db,1,'enshrouded','builds',identity=identity)
        with self.engine.connect() as db:
            self.assertEqual(db.execute(text('SELECT COUNT(*) FROM sl_wiki_builds')).scalar(),3)

    def test_optional_columns_do_not_turn_into_table_or_field_discovery(self):
        with Session(self.engine) as db:
            for game,kind in [('unknown','builds'),('enshrouded','sl_wiki_builds'),('enshrouded','delete')]:
                with self.subTest(game=game,kind=kind),self.assertRaises(BuildAnalysisError):
                    owned_games.page(db,1,game,kind)

    def test_saved_calculation_snapshot_is_loaded_only_from_owned_game_row(self):
        with Session(self.engine) as db:
            snapshot,reference=owned_games.calculation_snapshot(db,1,'enshrouded',1)
            self.assertEqual(snapshot,{'slots':{},'nested':{'safe':1}})
            self.assertEqual(reference['id'],1)
            self.assertEqual(len(reference['read_revision']),64)
            for identity in (2,3,999):
                with self.subTest(identity=identity),self.assertRaises(BuildAnalysisError):
                    owned_games.calculation_snapshot(db,1,'enshrouded',identity)

    def test_native_ids_are_owner_game_and_resource_bound(self):
        from app.alfador_tracker import schema
        schema.resources.create(self.engine)
        with Session(self.engine) as db:
            page=owned_games.native_page(db,1,'enshrouded','builds')
            opaque=page['results'][0]['id']
            self.assertIsInstance(opaque,str)
            self.assertEqual(owned_games.resolve_native(db,1,'enshrouded','build',opaque),1)
            for owner,game,kind in [(2,'enshrouded','build'),(1,'dragons_dogma_2','build'),(1,'enshrouded','journey')]:
                with self.subTest(owner=owner,game=game,kind=kind),self.assertRaises(BuildAnalysisError):
                    owned_games.resolve_native(db,owner,game,kind,opaque)

    def test_r2_v2_snapshot_uses_actual_site_storage_field(self):
        state={'schema':'questlog.r2.build.v2','game_build_id':'16320528','weapons':{}}
        row=owned_games._project({'id':1,'trait_points_json':json.dumps(state),'notes':'Not a build'},'remnant_2','builds')
        self.assertEqual(row['data']['state'],state)
        self.assertEqual(row['data']['notes'],'Not a build')

    def test_progress_checks_parent_owner_and_game_before_child_rows(self):
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE sl_collection_sessions (id INTEGER,user_id INTEGER,game TEXT,game_mode TEXT,is_archived INTEGER)'))
            db.execute(text("INSERT INTO sl_collection_sessions VALUES (1,1,'enshrouded','retail',0),(2,2,'enshrouded','retail',0),(3,1,'crimson_desert','retail',0)"))
            db.execute(text('CREATE TABLE sl_session_bosses (session_id INTEGER,boss_key TEXT,boss_name TEXT,is_defeated INTEGER)'))
            db.execute(text("INSERT INTO sl_session_bosses VALUES (1,'example','Example',1),(2,'private','Private',0)"))
        with Session(self.engine) as db:
            result=owned_games.progress(db,1,'enshrouded',1,'bosses')
            self.assertEqual([r['boss_name'] for r in result['results']],['Example'])
            for identity in (2,3,999):
                with self.subTest(identity=identity),self.assertRaises(BuildAnalysisError):
                    owned_games.progress(db,1,'enshrouded',identity,'bosses')

    def test_legacy_and_unified_remnant_journeys_never_share_mapping_kind(self):
        self.assertEqual(owned_games.source('remnant_2','journeys').table,'sl_collection_sessions')
        self.assertEqual(owned_games.source('remnant_2','legacy_journeys').table,'r2_runs')
        self.assertNotEqual(owned_games.resource_kind('journeys'),owned_games.resource_kind('legacy_journeys'))

    @patch('app.journeys.state.load_journey_state',return_value={'available':True,'current_goal':'Find the item','url':'/example_internal_capability/'})
    def test_objective_context_stays_owner_bound_and_hides_source_capability(self,load):
        with self.engine.begin() as db:
            db.execute(text('CREATE TABLE sl_collection_sessions (id INTEGER,user_id INTEGER,game TEXT,game_mode TEXT,is_archived INTEGER,session_token TEXT)'))
            db.execute(text("INSERT INTO sl_collection_sessions VALUES (1,1,'enshrouded','retail',0,'example_internal_capability')"))
        with Session(self.engine) as db:
            value=owned_games.progress(db,1,'enshrouded',1,'objectives')
        self.assertEqual(value['data']['current_goal'],'Find the item')
        self.assertNotIn('example_internal_capability',json.dumps(value))
        self.assertEqual(load.call_args.kwargs['owner_user_id'],1)
        self.assertTrue(load.call_args.kwargs['is_owner'])

    @patch('app.journeys.state.journey_state_table_available',return_value=True)
    @patch('app.journeys.state.journey_plan_columns_available',return_value=True)
    def test_objective_read_failure_does_not_log_sql_parameters(self,plan,table):
        from app.journeys.state import load_journey_state
        from sqlalchemy.exc import SQLAlchemyError
        db=MagicMock()
        db.execute.side_effect=SQLAlchemyError('example_private_parameter')
        with self.assertLogs('app.journeys.state',level='WARNING') as logs:
            result=load_journey_state(db,source_type='soulslike_run',source_id='example_private_parameter',owner_user_id=1,is_owner=True)
        self.assertFalse(result['available'])
        self.assertNotIn('example_private_parameter',' '.join(logs.output))


@override_settings(CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class UtilityTests(SimpleTestCase):
    def setUp(self):cache.clear()

    def test_server_side_sources_reject_urls_owners_and_unknown_games(self):
        for game,operation,query in [('ffxiv','market-prices',{'world':'http://localhost','item_id':'1'}),
            ('ffxiv','news',{'url':'http://localhost'}),('ffxiv','news',{'owner':'2'}),
            ('err','planets',{}),('ffxiv','market-prices',{'world':'Aether','item_id':'²'})]:
            with self.subTest(operation=operation),self.assertRaises(BuildAnalysisError):utilities.read(game,operation,query)

    @patch('app.helldivers_2.service.planetary_database_status',return_value=([{'name':'Example'}]*60,True))
    def test_live_feed_staleness_and_paging_preserved(self,load):
        result=utilities.read('helldivers_2','planets',{'offset':'50','limit':'10'})
        self.assertTrue(result['stale'])
        self.assertEqual(len(result['data']),10)
        self.assertIsNone(result['next_offset'])
        self.assertFalse(result['truncated'])

    def test_upstream_failures_never_become_confirmed_empty_records(self):
        with self.assertRaises(BuildAnalysisError) as failure:
            utilities._cached('failure',lambda:(_ for _ in ()).throw(OSError()))
        self.assertEqual(failure.exception.status,503)

    @patch('app.corvus_gateway.game_utilities.time.time')
    def test_stale_cache_fallback_is_explicit(self,now):
        now.return_value=100
        value=utilities._cached('stale',lambda:[1])
        self.assertFalse(value['stale'])
        now.return_value=200
        value=utilities._cached('stale',lambda:(_ for _ in ()).throw(OSError()))
        self.assertTrue(value['stale'])
        self.assertEqual(value['observed_at'],100)

    @patch('app.corvus_gateway.game_utilities.requests.get')
    def test_bounded_upstream_fetch_disables_redirects_and_caps_body(self,get):
        response=get.return_value.__enter__.return_value
        response.status_code=302
        with self.assertRaises(BuildAnalysisError):utilities._fetch('https://xivapi.com/TripleTriadCard')
        self.assertFalse(get.call_args.kwargs['allow_redirects'])
        self.assertTrue(get.call_args.kwargs['stream'])
        response.status_code=200
        response.iter_content.return_value=[b'x'*(2*1024*1024+1)]
        with self.assertRaises(BuildAnalysisError):utilities._fetch('https://xivapi.com/TripleTriadCard')

    def test_reference_data_uses_site_definitions(self):
        from app.ffxiv.views_ffxiv_deepdungeon import DUNGEONS
        value=utilities.read('ffxiv','reference',{'field':'deep_dungeons','limit':'50'})
        self.assertEqual(value['data'],DUNGEONS)

    def test_community_guides_exclude_hidden_private_and_banned_author_content(self):
        engine=create_engine('sqlite://')
        self.addCleanup(engine.dispose)
        with engine.begin() as db:
            db.execute(text('CREATE TABLE web_users (id INTEGER,is_banned INTEGER,is_disabled INTEGER)'))
            db.execute(text('INSERT INTO web_users VALUES (1,0,0),(2,1,0)'))
            db.execute(text('CREATE TABLE web_ffxiv_guides (id INTEGER,author_id INTEGER,job_key TEXT,title TEXT,slug TEXT,summary TEXT,tags TEXT,patch_version TEXT,updated_at INTEGER,blocks TEXT,is_published INTEGER,is_hidden INTEGER)'))
            for identity,published,hidden,owner in [(1,1,0,1),(2,0,0,1),(3,1,1,1),(4,1,0,2)]:
                db.execute(text('INSERT INTO web_ffxiv_guides VALUES (:id,:owner,\'drk\',\'Example\',\'example\',\'Summary\',\'[]\',\'test\',1,\'[]\',:pub,:hidden)'),
                    {'id':identity,'owner':owner,'pub':published,'hidden':hidden})
        @contextmanager
        def session():
            with Session(engine) as db:yield db
        with patch('app.db.get_db_session',session):
            result=utilities.read('ffxiv','job-guides',{'field':'results'})
            self.assertEqual([row['id'] for row in result['data']],[1])
            self.assertEqual(result['status'],'community_guide_not_regulation')
            for identity in ('2','3','4','999'):
                with self.subTest(identity=identity),self.assertRaises(BuildAnalysisError):
                    utilities.read('ffxiv','guide',{'guide_id':identity})

    @patch('app.questlog_web.soulslike_database_release._vanilla_builder_regulation',return_value={'weapons':{'Example':{'ar':1}}})
    @patch('app.questlog_web.soulslike_database_release._err_builder_regulation',return_value={'weapons':{'Example':{'ar':2}}})
    def test_regulation_isolated_by_game_and_lossless(self,err,er):
        for game,expected in [('err',2),('elden_ring',1)]:
            value=utilities.read(game,'regulation',{'domain':'weapons','field':'Example'})
            self.assertEqual(value['data']['ar'],expected)
            self.assertEqual(value['evidence_kind'],'decoded_regulation')


class SharedCalculationTests(SimpleTestCase):
    def test_remnant_real_weapon_and_boss_use_actual_shared_engine(self):
        from app.remnant_2.catalog import catalog
        from app.remnant_2.calculator import analyze
        weapon=catalog('weapons')[0]
        boss=catalog('bosses')[0]
        result=analyze({'weapons':{'melee':{'weapon':weapon['source_id'],'level':0}}},
            {'boss_id':boss['source_id']},matchup=True)
        row=result['calculated']['weapons'][2]
        self.assertEqual(row['weapon']['name'],weapon['name'])
        self.assertGreater(row['estimate']['hit'],0)
        self.assertGreater(result['calculated']['encounter']['scaledHealth'],0)
        self.assertEqual(len(result['calculator_sha256']),64)

    @patch('app.remnant_2.calculator.subprocess.run')
    def test_remnant_worker_timeout_and_environment_are_bounded(self,run):
        from app.remnant_2.calculator import analyze
        run.side_effect=subprocess.TimeoutExpired('fixed',4)
        with self.assertRaises(BuildAnalysisError):analyze({})
        self.assertEqual(run.call_args.kwargs['env'],{'PATH':'/usr/bin:/bin','LANG':'C.UTF-8'})
        self.assertNotIn('shell',run.call_args.kwargs)
        self.assertEqual(run.call_args.args[0][0],'/usr/bin/node')

    @patch('app.corvus_gateway.views._boss_matchup_inputs',return_value=({}, {}, None))
    @patch('app.corvus_gateway.views.analyze_build',return_value={'game_key':'err'})
    @patch('app.corvus_gateway.views.weapon_rankings',return_value={'results':[{'name':'Example'}]})
    def test_native_deep_rankings_reuse_math_without_forged_core_principal(self,rank,analyze,hydrate):
        result=s.calculate('err','weapon-rankings',{'snapshot':{},'options':{'affinity':'Frenzied','limit':10}},1)
        self.assertEqual(result['result']['results'][0]['name'],'Example')
        self.assertEqual(hydrate.call_args.args,(1,'err',{'build_snapshot':{}}))
        self.assertEqual(rank.call_args.kwargs['limit'],10)
        with self.assertRaises(BuildAnalysisError):
            s.calculate('err','weapon-rankings',{'snapshot':{},'options':{'saved_build_id':2}},1)

    def test_enshrouded_selected_ranks_and_points_match_site(self):
        from app.enshrouded.builder import builder_catalog
        node=builder_catalog()['skill_nodes'][0]
        result=s.calculate('enshrouded','snapshot',{'snapshot':{'skills':{node['id']:1}}},1)['result']
        self.assertEqual(result['skill_points']['used'],max(0,int(node.get('cost') or 0)))
        self.assertEqual(result['skills'][0]['rank'],1)

    def test_both_openapi_documents_keep_credentials_and_ids_separate(self):
        from app.alfador_tracker.openapi_game_data import document as native
        from .openapi_game_data import document as core
        n,c=native(),core()
        self.assertEqual(set(n['x-game-calculations']),set(s.CALCULATIONS))
        self.assertTrue(all('/corvus/' in path for path in c['paths']))
        self.assertTrue(all('/alfador-tracker/' in path for path in n['paths']))
        path='/api/v1/corvus/games/{game}/owned/{kind}/{identity}/'
        self.assertTrue(any(p['name']=='identity' and p['schema']['type']=='integer' for p in c['paths'][path]['get']['parameters']))

    def test_every_advertised_calculation_has_a_machine_contract(self):
        from jsonschema import Draft202012Validator
        from .game_contracts import contract
        for game,operations in s.CALCULATIONS.items():
            for operation in operations:
                with self.subTest(game=game,operation=operation):
                    value=contract(game,operation)
                    Draft202012Validator.check_schema(value['request_schema'])
                    self.assertTrue(value['native_validator'])
                    self.assertFalse(value['persistent'])

    def test_calculation_field_projection_preserves_complete_arrays(self):
        value=s.calculate('ffxiv','ocean-fishing',{'snapshot':{'count':20},
            'projection':{'field':'result.windows','offset':15,'limit':5}},1)
        self.assertEqual(value['total'],20)
        self.assertEqual(len(value['data']),5)
        self.assertFalse(value['truncated'])
        with patch('app.corvus_gateway.game_services._public_calculator') as call:
            with self.assertRaises(BuildAnalysisError):
                s.calculate('nrftw','snapshot',{'snapshot':{},'projection':{'field':'../invalid'}},1)
            call.assert_not_called()

    def test_json_pointer_supports_player_names_and_integer_regulation_keys(self):
        source={'Duelist Greataxe':{'Standard':{100:[1,2,3]}},'a/b~c':{'name':'Example'}}
        self.assertEqual(s.slice_data(source,field='/Duelist Greataxe/Standard/100')['data'],[1,2,3])
        self.assertEqual(s.slice_data(source,field='/a~1b~0c/name')['data'],'Example')
        with self.assertRaises(BuildAnalysisError):s.slice_data(source,field='/bad~3escape')

    @patch('app.corvus_gateway.game_deep.calculate',return_value={'score':1})
    def test_boss_comparison_evaluates_each_snapshot_with_same_options(self,deep):
        options={'boss':{'name':'Example'}}
        result=s.calculate('err','boss-compare',{'snapshots':[{},{}],'options':options},1)
        self.assertEqual(deep.call_count,2)
        self.assertEqual(len(result['results']),2)
        self.assertIsNone(result['universal_winner'])
        self.assertEqual(deep.call_args.args[1],'boss-matchup')

    def test_cross_game_schema_does_not_advertise_err_optimizers_elsewhere(self):
        for game,operations in s.CALCULATIONS.items():
            if game!='err':self.assertNotIn('build-audit',operations)

    @patch('app.corvus_gateway.game_utilities.requests.get')
    def test_upstream_destination_allowlist_is_enforced_before_network(self,get):
        for url in ('http://xivapi.com/TripleTriadCard','https://127.0.0.1/a',
                    'https://xivapi.com.evil.invalid/a','https://xivapi.com:444/a'):
            with self.subTest(url=url),self.assertRaises(BuildAnalysisError):utilities._fetch(url)
        get.assert_not_called()
